#!/usr/bin/env python3
"""Fixed-seed lunar quality and licensed capture benchmarks, isolated workers.

An external PlanetarySystemStacker CLI can consume the exported 8-bit input
folders. Its code/dependencies are not included in this repository.
"""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import platform
import resource
import subprocess
import sys
import time
import cv2
import numpy as np

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'apps/engine'))
BASELINE='a4c4ba0aa1fccb92c493b9ab6e5e4169dad5dbc6'


def controlled(case):
    rng=np.random.default_rng(20261105)
    h,w=(4000,6000) if case=='24mp' else (256,384)
    truth=np.empty((h,w,3),np.uint8)
    for y in range(0,h,128):
        yy=np.arange(y,min(h,y+128),dtype=np.float32)[:,None];xx=np.arange(w,dtype=np.float32)[None,:]
        gray=150+16*np.sin(xx*(.7 if case=='24mp' else .16))+12*np.cos(yy*(.55 if case=='24mp' else .12))
        truth[y:y+128]=np.uint8(np.clip(gray,0,255))[...,None]
    if case!='24mp':
        for _ in range(75):
            x=int(rng.integers(12,w-12));y=int(rng.integers(12,h-12));r=int(rng.integers(2,8))
            cv2.circle(truth,(x,y),r,(110,110,110),-1)
            cv2.circle(truth,(x-1,y-1),r,(185,185,185),1)
    images=[]
    for i in range(5 if case=='24mp' else 6 if case=='noise' else 12):
        clean=truth.copy();sigma=6 if case=='24mp' else 3 if case=='noise' and i<3 else 30+5*(i-3) if case=='noise' else 5
        if case=='noise' and i>=3:clean=cv2.GaussianBlur(clean,(0,0),2)
        if case=='local':
            blur=cv2.GaussianBlur(clean,(0,0),1.8)
            if i%2:clean[:h//2]=blur[:h//2]
            else:clean[h//2:]=blur[h//2:]
        image=np.empty_like(clean)
        for y in range(0,h,128):
            part=clean[y:y+128];image[y:y+128]=np.uint8(np.clip(part.astype(np.float32)+rng.normal(0,sigma,part.shape)+.5,0,255))
        if case=='local':image=cv2.warpAffine(image,np.float32([[1,0,i%3-1],[0,1,i%4-1]]),(w,h),borderMode=cv2.BORDER_REFLECT_101)
        images.append(image)
    return images,truth


def legacy():
    source=subprocess.check_output(['git','show',BASELINE+':apps/engine/photorecipelab/burst_quality.py'],cwd=ROOT,text=True)
    namespace={'__name__':'photorecipelab._lunar_baseline','__package__':'photorecipelab'}
    exec(compile(source,'fixed-baseline-lunar.py','exec'),namespace)
    return namespace['lucky_lunar_stack']


def score_output(output,truth):
    # All methods use the same 12px output inset and integer translation search.
    output=output[12:-12,12:-12]
    match=cv2.matchTemplate(cv2.cvtColor(truth,cv2.COLOR_BGR2GRAY),cv2.cvtColor(output,cv2.COLOR_BGR2GRAY),cv2.TM_CCOEFF_NORMED)
    _,corr,_,(x,y)=cv2.minMaxLoc(match);target=truth[y:y+output.shape[0],x:x+output.shape[1]]
    error=output.astype(np.float32)-target
    mse=float(np.mean(error*error));return {'psnr_rgb_db':float(10*np.log10(255**2/max(mse,1e-10))),
        'mae_rgb_codes':float(np.mean(np.abs(error))),'scoring_crop_xy':[x,y],'scoring_correlation':corr}


def worker(args):
    from photorecipelab.lunar_quality import lucky_lunar_stack
    from photorecipelab.operations import read_image
    from photorecipelab.performance import apply_performance_mode
    from photorecipelab.sample_packs import entry,folder,installed
    from photorecipelab.model_manager import sha256
    apply_performance_mode('balanced');truth=None
    dest=args.output/args.case/args.worker;dest.mkdir(parents=True,exist_ok=False)
    if args.case=='real':
        pack=entry('lunar-c8-burst');assert installed(pack)
        paths=[folder(pack)/f['name'] for f in pack['files']]
        assert [sha256(p) for p in paths]==[f['sha256'] for f in pack['files']]
        images=[read_image(p,1600) for p in paths]
        provenance={k:pack[k] for k in ['id','version','source','author','license','extraction']}
    else:
        images,truth=controlled(args.case);provenance={'kind':'generated display-domain crater field','seed':20261105,'true_clean_pixels':True}
    start=time.perf_counter()
    if args.worker=='pss':
        from photorecipelab.lunar_pss import pss_stack
        output,report,_=pss_stack(images,dest)
    else:
        run=legacy() if args.worker=='legacy' else lucky_lunar_stack
        output,report=run(images,fraction=.5,local_keep=.7,auto_crop=False,
            **({'local_align':False} if args.worker=='global_only' else {}))
    elapsed=time.perf_counter()-start
    row={'case':args.case,'method':args.worker,'frames':len(images),'size':list(output.shape[1::-1]),
        ('adapter_seconds' if args.worker=='pss' else 'core_seconds'):elapsed,
        'peak_process_rss_mib':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/(1024**2 if sys.platform=='darwin' else 1024),
        'scope':('adapter includes prescreen, PNG IPC and external PSS; RSS excludes child process' if args.worker=='pss'
                 else 'core excludes decode/export; RSS includes inputs/generation; no clean truth for real captures'),
        'report':report,'provenance':provenance,
        'environment':{'platform':platform.platform(),'python':platform.python_version(),'opencv':cv2.__version__,'numpy':np.__version__}}
    if truth is not None and args.case!='24mp':
        display=np.uint8((output.astype(np.uint32)+128)//257) if output.dtype==np.uint16 else output
        row.update(score_output(display,truth))
    cv2.imwrite(str(dest/'result.png'),output)
    if args.worker=='current' and args.case!='24mp':
        inputs=args.output/'pss-inputs'/args.case;inputs.mkdir(parents=True,exist_ok=False)
        for i,image in enumerate(images):cv2.imwrite(str(inputs/f'{i:04}.png'),image)
        if truth is not None:cv2.imwrite(str(dest/'truth.png'),truth)
    (dest/'result.json').write_text(json.dumps(row,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps({k:v for k,v in row.items() if k not in {'report','provenance','environment'}},ensure_ascii=False),flush=True)


def main():
    p=argparse.ArgumentParser();p.add_argument('--output',type=Path,required=True)
    p.add_argument('--case',choices=['noise','local','real','24mp'],default='noise')
    p.add_argument('--worker',choices=['legacy','current','global_only','pss'])
    a=p.parse_args()
    if a.worker:return worker(a)
    for case in ['noise','local','real','24mp']:
        for method in ['legacy','current']:
            subprocess.run([sys.executable,__file__,'--output',str(a.output),'--case',case,'--worker',method],check=True)


if __name__=='__main__':main()
