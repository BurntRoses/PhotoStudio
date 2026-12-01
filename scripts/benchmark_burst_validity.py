#!/usr/bin/env python3
"""Known display-domain truth with missing warp coverage; no camera-truth claim."""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import resource
import subprocess
import sys
import time

import cv2
import numpy as np

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'apps/engine'))
BASELINE='d12eb2225054245d57ea3a416072736e2ce182b4'


def previous():
    source=subprocess.check_output(['git','show',BASELINE+':apps/engine/photorecipelab/denoise_quality.py'],cwd=ROOT,text=True)
    scope={'__name__':'photorecipelab._previous_denoise','__package__':'photorecipelab'}
    exec(compile(source,'previous-denoise.py','exec'),scope)
    return scope['denoise_burst']


def generate(case,sigma):
    h,w,n=(4000,6000,5) if case=='24mp' else (256,384,7)
    rng=np.random.default_rng(20261107);reference=n//2
    truth=np.full((h,w,3),16,np.uint8)
    if case=='texture':
        y,x=np.mgrid[:h,:w]
        truth[:]=np.uint8(70+25*np.sin(x*.18)+20*np.cos(y*.09))[...,None]
        truth[80:100,100:260]=[20,170,230]
    images=[];masks=[]
    for i in range(n):
        im=truth.copy()
        for c in range(3):im[...,c]=np.uint8(np.clip(truth[...,c].astype(np.float32)+rng.normal(0,sigma,(h,w))+.5,0,255))
        mask=None
        if i!=reference and case!='full':
            mask=np.full((h,w),255,np.uint8);mask[:,:14]=0
            if case in {'holes','texture'}:mask[117:145,78:121]=0
            im[mask==0]=0
        images.append(im);masks.append(mask)
    return images,masks,truth,reference


def mse(image,truth,mask):
    # Metric only; stripe differences avoid another full float RGB allocation.
    total=0.;count=0
    for y in range(0,len(image),128):
        valid=mask[y:y+128]
        delta=(image[y:y+128].astype(np.float64)-truth[y:y+128])[valid]
        total+=float(np.sum(delta*delta));count+=delta.size
    return total/count if count else None


def worker(args):
    from photorecipelab.denoise_quality import denoise_burst
    from photorecipelab.performance import apply_performance_mode
    apply_performance_mode('balanced')
    images,masks,truth,ref=generate(args.case,args.sigma)
    run=previous() if args.worker=='previous' else denoise_burst
    start=time.perf_counter()
    output,_,support,report=(run(images) if args.worker=='previous' else run(images,valid_masks=masks))
    seconds=time.perf_counter()-start
    no_coverage=np.zeros(truth.shape[:2],bool);no_coverage[:,:10]=args.case!='full'
    full_coverage=np.ones(truth.shape[:2],np.uint8)*255
    for mask in masks:
        if mask is not None:full_coverage &= mask
    full_coverage=cv2.erode(full_coverage,np.ones((7,7),np.uint8))>0
    row={'case':args.case,'sigma':args.sigma,'method':args.worker,'seed':20261107,'size':list(truth.shape[1::-1]),
         'frames':len(images),'seconds':seconds,
         'peak_process_rss_mib':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/(1024**2 if sys.platform=='darwin' else 1024),
         'reference_only_edge_mse':mse(output,truth,no_coverage),
         'single_edge_mse':mse(images[ref],truth,no_coverage),
         'full_coverage_mse':mse(output,truth,full_coverage),
         'reference_only_edge_effective_frames':float(support[no_coverage].mean()/256) if no_coverage.any() else None,
         'source':'generated Gaussian display noise and explicit missing support; not optical camera truth',
         'scope':'core time; RSS includes uint8 sources, masks, truth, diagnostics and metrics'}
    args.output.mkdir(parents=True,exist_ok=True)
    (args.output/f'{args.case}-{args.sigma:g}-{args.worker}.json').write_text(json.dumps(row,indent=2))
    print(json.dumps(row),flush=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--case',choices=['dark','holes','texture','full','24mp'],default='dark')
    parser.add_argument('--sigma',type=float,default=7)
    parser.add_argument('--worker',choices=['previous','current'])
    args=parser.parse_args()
    if args.worker:return worker(args)
    for case in ['dark','holes','texture','full']:
        for sigma in [3,7,14,20]:
            for method in ['previous','current']:
                subprocess.run([sys.executable,__file__,'--output',str(args.output),'--case',case,'--sigma',str(sigma),'--worker',method],check=True)


if __name__=='__main__':main()
