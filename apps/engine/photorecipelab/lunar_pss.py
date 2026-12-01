"""Optional external PlanetarySystemStacker CLI, never bundled or downloaded.

PSS is GPL-3.0-or-later software by Rolf Hempel. This adapter invokes a separately
installed executable; no PSS source is copied into the MIT engine.
"""
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

import cv2
import numpy as np

from .lunar_quality import _detail_profile,_check
from .process_control import run_process
from .task_control import checkpoint
from .image_io import imread, imwrite


def pss_binary():
    configured=os.environ.get('PRL_PSS')
    if configured:
        path=Path(configured).expanduser()
        return str(path.resolve()) if path.is_file() and os.access(path,os.X_OK) else None
    return shutil.which('PlanetarySystemStacker')


def require_pss():
    binary=pss_binary()
    if not binary:raise ValueError('尚未安装 PlanetarySystemStacker CLI；请设置 PRL_PSS，或选择内置月面后端')
    return binary


def pss_stack(images,dest,*,fraction=.5,noise=7,box=96):
    binary=require_pss()
    _check(images,fraction,96,.7,-1)
    if type(noise) is not int or not 0<=noise<=11 or type(box) is not int or not 20<=box<=140:
        raise ValueError('PSS 噪声级别和对齐区域必须为有效整数')
    dest=Path(dest);dest.mkdir(parents=True,exist_ok=True);profiles=[]
    for i,image in enumerate(images):
        checkpoint(f'PSS 前置噪声筛帧 {i+1}/{len(images)}')
        profiles.append(_detail_profile(image)[1])
    best=max(p['score'] for p in profiles)
    kept=[i for i,p in enumerate(profiles) if p['score']>max(1e-6,best*.02)]
    if len(kept)<3:raise ValueError('PSS 前置检查至少需要三张可靠月面纹理照片')
    reference=max(kept,key=lambda i:profiles[i]['score'])
    env={**os.environ,'QT_QPA_PLATFORM':'offscreen'}
    log_path=dest/'pss_run.log'
    with tempfile.TemporaryDirectory(prefix='.pss-',dir=dest) as temporary:
        work=Path(temporary);inputs=work/'inputs';inputs.mkdir()
        for j,index in enumerate(kept):
            checkpoint('写入 PSS 工作尺寸无损输入')
            if not imwrite(inputs/f'{j:04d}.png',images[index]):raise ValueError('PSS 工作输入写入失败')
        argv=[binary,str(inputs),'--stack_percent',str(round(fraction*100)),
            '--noise',str(noise),'--align_box_width',str(box),'--out_format','tiff',
            '--protocol_detail','1','--buffering_level','auto']
        with log_path.open('w',encoding='utf8') as log:
            try:result=run_process(argv,stdout=log,stderr=subprocess.STDOUT,timeout=600,env=env)
            except (OSError,subprocess.TimeoutExpired) as exc:raise ValueError('PSS 启动失败或处理超过 10 分钟，请检查本机 pss_run.log') from exc
        product=work/'inputs_pss.tiff'
        if result.returncode or not product.is_file():raise ValueError('PSS 未生成堆栈，请检查本机 pss_run.log')
        candidate=imread(product,cv2.IMREAD_UNCHANGED)
        if (candidate is None or candidate.ndim!=3 or candidate.shape[2]!=3
                or candidate.dtype!=np.uint16 or min(candidate.shape[:2])<1):raise ValueError('PSS 输出格式无效：需要16位彩色堆栈')
    log_text=log_path.read_text(encoding='utf8',errors='replace')
    version=re.search(r'PlanetarySystemStacker[\w .-]*',log_text)
    report={'algorithm':'external-PlanetarySystemStacker-CLI','input_frames':len(images),
        'selected_frames':kept,'reference_index':reference,'reference_selection':'prescreen inspection reference; PSS computes its own internal reference',
        'sharpness_scores':[p['score'] for p in profiles],'frame_profiles':profiles,
        'excluded_frames':[i for i in range(len(images)) if i not in kept],
        'selection_scope':'quality-screened input pool; actual per-alignment-point PSS choices are not exported',
        'contributions_by_frame':{},'regions':[],'diagnostic_support_available':False,
        'pss':{'source':'https://github.com/Rolf-Hempel/PlanetarySystemStacker','license':'GPL-3.0-or-later',
            'version_line':version.group(0).strip() if version else None,'stack_percent':round(fraction*100),
            'noise':noise,'alignment_box_width':box,'stabilization':'Surface','drizzle':'Off','postprocess':False,
            'prescreen_relative_score_floor':.02,'input_size':list(images[0].shape[1::-1]),
            'output_size':list(candidate.shape[1::-1]),'output_dtype':str(candidate.dtype)},
        'working_space':'8-bit display BGR inputs; PSS 16-bit stack export, no RAW detail gain',
        'warnings':['PSS 自行执行全局与局部几何并可能额外裁边；预览参考仅用于前置筛帧检查，不代表 PSS 内部平均参考。'],
        'limit':'external PSS owns local geometry and selection; no internal contribution map; correlated noise, weak texture and strong turbulence still need review'}
    return candidate,report,images[reference]
