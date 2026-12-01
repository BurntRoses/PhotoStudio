#!/usr/bin/env python3
"""Temporal support equations and isolated core resources; emits JSON only.

Generated display-domain inputs test the specified weighted mixture, not optical
motion recovery. No photographs, reports or caches are written by this script.
"""
import argparse
import hashlib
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
BASELINE='51a98dde97e76fc8b3314d3564120f0e1f29c883'


def baseline(ref):
    source=subprocess.check_output(['git','show',ref+':apps/engine/photorecipelab/time_composite.py'],cwd=ROOT,text=True)
    namespace={'__package__':'photorecipelab','__name__':'photorecipelab._baseline_time'}
    exec(compile(source,'baseline-time-composite.py','exec'),namespace)
    return namespace['render_plan']


def reference(images,masks,plan,space):
    out=np.zeros_like(images[0],np.float64)
    for position,(lower,upper,alpha) in enumerate(zip(plan['lower'],plan['upper'],plan['alpha'])):
        region=(slice(None),position) if plan['axis']=='x' else (position,slice(None))
        values=[];weights=[]
        pairs=[(int(lower),1.)] if lower==upper else [(int(lower),1-float(alpha)),(int(upper),float(alpha))]
        for index,weight in pairs:
            value=images[index][region].astype(np.float64)/255
            if space=='linear':value=np.where(value<=.04045,value/12.92,((value+.055)/1.055)**2.4)
            valid=np.ones(value.shape[0],bool) if masks[index] is None else masks[index][region]==255
            values.append(value);weights.append(weight*valid)
        total=sum(weights)
        mixed=np.divide(sum(v*w[:,None] for v,w in zip(values,weights)),total[:,None],
            out=np.zeros_like(values[0]),where=total[:,None]>0)
        if space=='linear':mixed=np.where(mixed<=.0031308,mixed*12.92,1.055*mixed**(1/2.4)-.055)
        out[region]=mixed*255
    return np.uint8(np.clip(out+.5,0,255))


def controlled(ref):
    from photorecipelab.time_composite import plan_axis,render_plan,valid_masks
    old=baseline(ref);rows=[]
    y,x=np.mgrid[:97,:149];rng=np.random.default_rng(717)
    for content in ['constant','texture','clipped']:
        if content=='constant':images=[np.full((97,149,3),[0,90,170],np.uint8) for _ in range(3)]
        else:
            images=[rng.integers(0,256,(97,149,3),dtype=np.uint8) for _ in range(3)]
            if content=='clipped':
                for im in images:im[::3]=255;im[1::3,:,0]=0
        for domain in ['border','hole','diagonal']:
            masks=[np.full((97,149),255,np.uint8),None,np.full((97,149),255,np.uint8)]
            if domain=='border':masks[0][:,:39]=0;masks[2][:,-43:]=0
            elif domain=='hole':masks[0][20:80,20:100]=0;masks[2][30:90,40:120]=0
            else:masks[0][x<y]=0;masks[2][x>149-y]=0
            frames=[im.copy() for im in images]
            for im,mask in zip(frames,masks):
                if mask is not None:im[mask==0]=0
                im.setflags(write=False)
            masks=valid_masks(frames,masks)
            for kind in ['timeslice','gradient_blend']:
                for direction in ['horizontal','vertical']:
                    axis='x' if (kind=='timeslice' and direction=='vertical') or (kind=='gradient_blend' and direction=='horizontal') else 'y'
                    plan=plan_axis(149 if axis=='x' else 97,3,kind=kind,direction=direction,feather=.5)
                    for space in ['linear','srgb']:
                        truth=reference(frames,masks,plan,space)
                        before=old(frames,plan,colour_space=space)
                        after,support,info=render_plan(frames,plan,colour_space=space,masks=masks,return_support=True)
                        delta=after.astype(float)-truth
                        assert np.max(abs(delta))<=1
                        error=lambda image:float(np.mean((image.astype(float)-truth)**2))
                        rows.append({'case':f'{content}-{domain}-{kind}-{direction}-{space}',
                            'before_mse_codes':error(before),'after_mse_codes':error(after),
                            'unsupported_pixels':info['geometry_support']['unsupported_pixels']})
    return rows


def worker(args):
    from photorecipelab.time_composite import plan_axis,render_plan,valid_masks
    rng=np.random.default_rng(717);tile=rng.integers(0,256,(400,600,3),dtype=np.uint8)
    images=[np.tile(np.roll(tile,i*3,axis=1),(10,10,1)) for i in range(3)]
    masks=[None]*3
    if args.masked:
        masks[0]=np.full((4000,6000),255,np.uint8);masks[0][:,:1231]=0
        masks[2]=np.full((4000,6000),255,np.uint8);masks[2][:,-1317:]=0
        # Populate these known rectangular borders without a large fancy-index
        # temporary that would otherwise dominate the measured process peak.
        images[0][:,:1231]=0;images[2][:,-1317:]=0
        for mask in masks:
            if mask is not None:mask.setflags(write=False)
    for im in images:im.setflags(write=False)
    plan=plan_axis(6000,3,kind=args.method,direction='vertical' if args.method=='timeslice' else 'horizontal',feather=.5)
    fn=baseline(args.baseline_ref) if args.worker=='before' else render_plan
    start=time.perf_counter()
    if args.worker=='before':result=fn(images,plan)
    else:result=fn(images,plan,masks=valid_masks(images,masks),return_support=True)[0]
    elapsed=time.perf_counter()-start
    return {'version':args.worker,'method':args.method,'masked':args.masked,'seconds':elapsed,
        'peak_rss_mib':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/(1024**2 if sys.platform=='darwin' else 1024),
        'output_sha256':hashlib.sha256(result).hexdigest()}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--baseline-ref',default=BASELINE);p.add_argument('--performance',action='store_true')
    p.add_argument('--worker',choices=['before','after']);p.add_argument('--method',choices=['timeslice','gradient_blend'],default='timeslice')
    p.add_argument('--masked',action='store_true');p.add_argument('--repeats',type=int,default=3)
    args=p.parse_args();cv2.setNumThreads(4)
    if args.worker:print(json.dumps(worker(args)));return
    report={'baseline_ref':args.baseline_ref,'scope':'generated 8-bit display mixtures; no optical recovery claim',
        'numpy':np.__version__,'opencv':cv2.__version__,'controlled':controlled(args.baseline_ref)}
    if args.performance:
        runs=[]
        for kind in ['timeslice','gradient_blend']:
            for masked in [False,True]:
                for repeat in range(args.repeats):
                    for version in (['before','after'] if repeat%2==0 else ['after','before']):
                        command=[sys.executable,__file__,'--worker',version,'--method',kind,'--baseline-ref',args.baseline_ref]
                        if masked:command.append('--masked')
                        runs.append(json.loads(subprocess.check_output(command,cwd=ROOT,text=True)))
        report['performance']=runs
    print(json.dumps(report,indent=2))


if __name__=='__main__':main()
