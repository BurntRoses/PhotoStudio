"""Shared review for temporal slice/gradient candidates and exact source plans."""
import json
import shutil
import zipfile

import cv2
import numpy as np

from .model_manager import sha256
from .task_control import checkpoint

FILES={'temporal_candidate.png','temporal_reference.png','temporal_preview.jpg',
       'temporal_sources.json','temporal_report.json','temporal_index.png','temporal_weights.png'}
OUTPUT_NAMES={'timeslice':'timeslice.png','gradient_blend':'time_gradient.png'}
SUPPORT_FILES={'temporal_masks.zip','temporal_support.png'}


def save_review(folder,reference,candidate,plan,report,*,review,valid_masks=None,support=None):
    from .operations import _write
    from .time_composite import serializable_plan
    names=set(FILES);version=1
    if support is not None:
        masked=report['geometry_support']['masked_frames']
        with zipfile.ZipFile(folder/'temporal_masks.zip','w',compression=zipfile.ZIP_STORED) as archive:
            for index in masked:
                checkpoint('冻结时域有效区域')
                ok,encoded=cv2.imencode('.png',valid_masks[index])
                if not ok:raise ValueError('无法保存时域有效掩膜')
                archive.writestr(f'{index:04d}.png',encoded.tobytes())
        _write(folder/'temporal_support.png',support)
        version=2;names|=SUPPORT_FILES
        plan={**plan,'version':2,'validity':{
            'masked_frames':masked,'mask_archive':'temporal_masks.zip','support':'temporal_support.png',
            'rule':report['geometry_support']['rule'],
            'full_frames':'indices absent from masked_frames have full support',
            'support_values':'count of positive-weight valid planned sources: 0, 1 or 2'}}
    _write(folder/'temporal_reference.png',reference)
    (folder/'temporal_sources.json').write_text(json.dumps(serializable_plan(plan)),encoding='utf8')
    (folder/'temporal_report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    h,w=candidate.shape[:2];shape=(1,w) if plan['axis']=='x' else (h,1)
    index=np.uint8(np.rint(plan['lower'].astype(np.float32)*255/max(1,plan['frames']-1)))
    index=np.broadcast_to(index.reshape(shape),(h,w))
    weights=np.broadcast_to(np.uint8(plan['alpha']*255+.5).reshape(shape),(h,w))
    _write(folder/'temporal_index.png',index);_write(folder/'temporal_weights.png',weights)
    scale=min(1,640/max(h,w));size=(max(1,round(w*scale)),max(1,round(h*scale)))
    tiles=[]
    for label,image in [('Middle input / comparison only',reference),('Candidate / inspect PNG at 100%',candidate),
                        ('Nominal lower / masks in ZIP' if version==2 else 'Lower source / exact indices in JSON',index),
                        ('Nominal alpha / masks in ZIP' if version==2 else 'Upper source alpha / black = lower only',weights)]:
        checkpoint('保存时域来源与混合检查图')
        tile=cv2.resize(image,size,interpolation=cv2.INTER_AREA)
        if tile.ndim==2:tile=cv2.cvtColor(tile,cv2.COLOR_GRAY2BGR)
        tile=cv2.copyMakeBorder(tile,26,0,0,0,cv2.BORDER_CONSTANT)
        cv2.putText(tile,label,(5,18),cv2.FONT_HERSHEY_SIMPLEX,.42,(255,255,255),1,cv2.LINE_AA)
        tiles.append(tile)
    _write(folder/'temporal_preview.jpg',np.vstack([np.hstack(tiles[:2]),np.hstack(tiles[2:])]))
    return {'version':version,'method':report['method'],
        'hashes':{name:sha256(folder/name) for name in sorted(names)}} if review else None


def reviewed_candidate(folder,receipt):
    version=receipt.get('version');names=FILES|SUPPORT_FILES if version==2 else FILES
    if version not in {1,2} or receipt.get('method') not in OUTPUT_NAMES or set(receipt.get('hashes',{}))!=names:
        raise ValueError('时域候选记录无效，请重新预览')
    for name in sorted(names):
        checkpoint('核对时域候选和来源计划')
        if sha256(folder/name)!=receipt['hashes'][name]:raise ValueError('时域候选或检查文件已改变，请重新预览')
    report=json.loads((folder/'temporal_report.json').read_text(encoding='utf8'))
    if report.get('method')!=receipt['method']:raise ValueError('时域候选模式不匹配')
    if version==1 and report.get('geometry_support'):
        raise ValueError('时域有效区域缺少确认记录，请重新预览')
    return report


def export_confirmed(folder,receipt,dest,source_job):
    report=reviewed_candidate(folder,receipt)
    checkpoint('导出已确认时域成片')
    dest.mkdir(parents=True,exist_ok=True);name=OUTPUT_NAMES[receipt['method']]
    shutil.copyfile(folder/'temporal_candidate.png',dest/name)
    shutil.copyfile(folder/'temporal_sources.json',dest/'temporal_sources.json')
    extra=[]
    if receipt['version']==2:
        for file in sorted(SUPPORT_FILES):
            shutil.copyfile(folder/file,dest/file);extra.append(file)
    report.update(phase='confirmed',source_job=source_job,source_receipt=receipt,
        original_sources_decoded_again=False,geometry_recomputed=False,temporal_recomputed=False)
    (dest/'temporal_report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    return {'method':receipt['method'],'outputs':[name,'temporal_sources.json','temporal_report.json',*extra],
            'temporal_confirmation':report,'detail':'导出已检查的相同PNG和来源计划；未重复解码、几何或混合'}
