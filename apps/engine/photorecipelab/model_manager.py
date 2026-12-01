"""Optional pinned local segmentation models. Downloads require explicit API action."""
from __future__ import annotations
from concurrent.futures import ThreadPoolExecutor
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import platform
import shutil
import threading
import time

import psutil
from fastapi import HTTPException
from .isolated_worker import IsolatedWorker, WorkerUnavailable


def contract_path():
    import sys
    base=Path(getattr(sys,'_MEIPASS',Path(__file__).resolve().parents[3]))
    return base/'packages'/'contracts'/'models.json'


def manifest():
    return json.loads(contract_path().read_text(encoding='utf8'))


def device_report(root):
    memory=psutil.virtual_memory();disk=shutil.disk_usage(root)
    runtime=all(importlib.util.find_spec(n) is not None for n in ['torch','torchvision','transformers','safetensors'])
    backends=['cpu'];versions={}
    if runtime:
        import torch,transformers
        versions={'torch':torch.__version__,'transformers':transformers.__version__}
        if torch.backends.mps.is_available():backends.append('mps')
        if torch.cuda.is_available():backends.append('cuda')
    needed=sum(f['bytes'] for m in manifest()['models'] for f in m['files'])
    return {'system':platform.system(),'architecture':platform.machine(),'memory_bytes':memory.total,
        'available_memory_bytes':memory.available,'disk_free_bytes':disk.free,'download_bytes':needed,
        'required_disk_bytes':needed*2,'runtime_installed':runtime,'backends':backends,'default_backend':'cpu',
        'supported':memory.total>=8*1024**3 and disk.free>=needed*2,
        'recommended_memory_bytes':16*1024**3,'versions':versions,
        'status':'就绪' if runtime else '未安装识别运行时，请安装 models 可选依赖',
        'accelerator_note':'MPS / CUDA 探测仅代表后端可用；自检通过后可选用。'}


def sha256(path):
    digest=hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda:stream.read(1024*1024),b''):digest.update(chunk)
    return digest.hexdigest()


class DownloadCancelled(Exception):pass


def fetch_file(url,target,size,checksum,cancel,progress):
    """Resume only at verified byte offsets; publish only after a complete SHA256."""
    import httpx
    if target.is_file() and target.stat().st_size==size and sha256(target)==checksum:
        progress(size);return
    part=target.with_name(target.name+'.part')
    offset=part.stat().st_size if part.exists() else 0
    if offset>size:part.unlink();offset=0
    with httpx.Client(follow_redirects=True,timeout=35,trust_env=True) as client:
        while offset<size:
            if cancel.is_set():raise DownloadCancelled()
            end=min(size,offset+8*1024*1024)-1
            for attempt in range(4):
                try:
                    response=client.get(url,headers={'Range':f'bytes={offset}-{end}'})
                    response.raise_for_status()
                    if response.url.scheme!='https':raise ValueError('下载地址需要 HTTPS')
                    data=response.content
                    if response.status_code==200:
                        if offset!=0 or len(data)!=size:raise ValueError('服务器未返回所需续传范围')
                        end=size-1
                    elif response.status_code!=206 or response.headers.get('content-range')!=f'bytes {offset}-{end}/{size}':
                        raise ValueError('续传范围不匹配')
                    if len(data)!=end-offset+1:raise ValueError('下载长度不匹配')
                    break
                except (httpx.HTTPError,ValueError):
                    if cancel.is_set():raise DownloadCancelled()
                    if attempt==3:raise
                    cancel.wait(attempt+1)
            if cancel.is_set():raise DownloadCancelled()
            with part.open('ab') as out:out.write(data)
            offset=end+1;progress(offset)
    if sha256(part)!=checksum:
        part.unlink(missing_ok=True);raise ValueError('SHA256 校验失败，请重试下载')
    part.replace(target)


class ModelManager:
    def __init__(self,root):
        self.root=Path(root);self.root.mkdir(parents=True,exist_ok=True)
        self.lock=threading.RLock();self.executor=ThreadPoolExecutor(max_workers=1)
        self.worker=IsolatedWorker('PhotoStudio selection');self.slots=threading.BoundedSemaphore(1)
        self.jobs={};self.events={};self.self_tests={}

    def folder(self,item):return self.root/item['id']/item['revision']
    def entry(self,model_id):
        item=next((m for m in manifest()['models'] if m['id']==model_id),None)
        if not item:raise HTTPException(404,'识别模型不存在')
        return item
    def installed(self,item):
        folder=self.folder(item);receipt=folder/'verified.json'
        try:
            data=json.loads(receipt.read_text(encoding='utf8'))
            return data==item and all((folder/f['name']).stat().st_size==f['bytes'] for f in item['files'])
        except (OSError,ValueError):return False
    def status(self):
        with self.lock:
            return {'device':device_report(self.root),'items':[{**m,'installed':self.installed(m),
                'download':dict(self.jobs.get(m['id'],{}))} for m in manifest()['models']], 'self_tests':dict(self.self_tests)}
    def install(self,model_id):
        item=self.entry(model_id);device=device_report(self.root)
        if not device['supported']:raise HTTPException(400,'内存或磁盘不足，请查看设备检查')
        with self.lock:
            if self.jobs.get(model_id,{}).get('status') in {'queued','downloading'}:return dict(self.jobs[model_id])
            self.jobs[model_id]={'status':'queued','received':0,'total':sum(f['bytes'] for f in item['files'])}
            cancel=threading.Event();self.events[model_id]=cancel
            self.executor.submit(self._download,item,cancel)
            return dict(self.jobs[model_id])
    def _download(self,item,cancel):
        model_id=item['id'];folder=self.folder(item);folder.mkdir(parents=True,exist_ok=True);finished=0
        try:
            for file in item['files']:
                def update(offset):
                    with self.lock:self.jobs[model_id].update(status='downloading',received=finished+offset)
                fetch_file(f"https://huggingface.co/{item['repository']}/resolve/{item['revision']}/{file['name']}",
                    folder/file['name'],file['bytes'],file['sha256'],cancel,update)
                finished+=file['bytes']
            (folder/'verified.json').write_text(json.dumps(item), encoding='utf8')
            with self.lock:self.jobs[model_id].update(status='installed',received=finished)
        except DownloadCancelled:
            with self.lock:self.jobs[model_id]['status']='cancelled'
        except Exception as exc:
            with self.lock:self.jobs[model_id].update(status='failed',error=str(exc))
    def cancel(self,model_id):
        self.entry(model_id)
        with self.lock:
            if model_id in self.events:self.events[model_id].set()
        return {'cancel_requested':True}
    def uninstall(self,model_id):
        self.entry(model_id)
        with self.lock:
            if self.jobs.get(model_id,{}).get('status') in {'queued','downloading'}:raise HTTPException(409,'请先取消下载')
            if not self.slots.acquire(blocking=False):raise HTTPException(409,'识别进行中，请稍后卸载')
            try:
                self.worker.reset()
                shutil.rmtree(self.root/model_id,ignore_errors=True);self.jobs.pop(model_id,None)
                self.self_tests.clear()
            finally:self.slots.release()
        return {'uninstalled':model_id}
    def infer(self,path,prompt,points,backend='cpu',self_test=False):
        device=device_report(self.root)
        if not device['runtime_installed']:raise HTTPException(409,device['status'])
        if backend not in device['backends']:raise HTTPException(400,'当前设备不支持所选后端')
        if not self_test and backend!='cpu' and not self.self_tests.get(backend,{}).get('passed'):raise HTTPException(409,'请先完成所选后端的识别自检')
        if not self.slots.acquire(blocking=False):raise HTTPException(429,'识别进行中，请稍后重试',headers={'Retry-After':'1'})
        try:
            entries=manifest()['models']
            if not all(self.installed(m) for m in entries):raise HTTPException(409,'请先安装并校验两个识别模型')
            return self.worker.call(segment,str(path) if path else '',prompt,points,backend,{m['id']:str(self.folder(m)) for m in entries},timeout=180)
        except (TimeoutError,WorkerUnavailable) as exc:
            raise HTTPException(503,'识别进程已停止，请选择更小的照片后重试') from exc
        finally:self.slots.release()
    def self_test(self,backend):
        started=time.perf_counter()
        result=self.infer(None,'sky',[],backend,True)
        report={'passed':bool(result.get('width')),'seconds':round(time.perf_counter()-started,3),'preview_edge':640,'backend':backend}
        with self.lock:self.self_tests[backend]=report
        return report
    def close(self):
        for event in self.events.values():event.set()
        self.executor.shutdown(wait=False,cancel_futures=True)
        self.worker.close()


_MODELS={}
def segment(path,prompt,points,backend,folders):
    import torch
    from transformers import AutoProcessor,AutoModelForZeroShotObjectDetection,Sam2Model,Sam2Processor
    from PIL import Image
    import numpy as np
    from .editing import read_working,linear_to_srgb
    key=backend
    if key not in _MODELS:
        _MODELS.clear()
        dino=AutoModelForZeroShotObjectDetection.from_pretrained(folders['grounding-dino'],local_files_only=True,trust_remote_code=False).to(backend).eval()
        dp=AutoProcessor.from_pretrained(folders['grounding-dino'],local_files_only=True,trust_remote_code=False)
        sam=Sam2Model.from_pretrained(folders['sam2'],local_files_only=True,trust_remote_code=False).to(backend).eval()
        sp=Sam2Processor.from_pretrained(folders['sam2'],local_files_only=True,trust_remote_code=False)
        _MODELS[key]=(dino,dp,sam,sp)
    dino,dp,sam,sp=_MODELS[key]
    if path:
        rgb,_=read_working(Path(path),640);a=np.uint8(np.clip(linear_to_srgb(rgb)*255+.5,0,255));image=Image.fromarray(a)
    else:
        image=Image.new('RGB',(640,480),(70,130,180))
    width,height=image.size
    if not path:
        # Self-test exercises both models with a deterministic image and a SAM point.
        points=[{'x':.5,'y':.5,'label':1}]
    with torch.inference_mode():
        inputs=dp(images=image,text=('sky.' if prompt=='sky' else 'object. person. animal.'),return_tensors='pt').to(backend)
        output=dino(**inputs)
        detections=dp.post_process_grounded_object_detection(output,inputs.input_ids,threshold=.25,text_threshold=.2,target_sizes=[(height,width)])[0]
        boxes=detections['boxes'].detach().cpu().tolist()
        args={}
        if points:
            args={'input_points':[[[[p['x']*width,p['y']*height] for p in points]]], 'input_labels':[[[p['label'] for p in points]]]}
        elif boxes:args={'input_boxes':[boxes[:8]]}
        else:raise ValueError('没有识别到目标，请使用点选修正或手工蒙版')
        si=sp(images=image,return_tensors='pt',**args).to(backend);out=sam(**si)
        masks=sp.post_process_masks(out.pred_masks.cpu(),si['original_sizes'].cpu())[0]
        scores=out.iou_scores.detach().cpu()[0]
        selected=[]
        for i in range(masks.shape[0]):selected.append(masks[i,int(scores[i].argmax())].numpy())
        alpha=np.any(np.stack(selected),axis=0).astype(np.uint8)*255
    import base64,io
    buffer=io.BytesIO();Image.fromarray(alpha).save(buffer,format='PNG')
    return {'width':width,'height':height,'mask_png':base64.b64encode(buffer.getvalue()).decode(),'backend':backend,'boxes':boxes}
