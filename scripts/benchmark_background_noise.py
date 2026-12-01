#!/usr/bin/env python3
"""Compare noise-adaptive background windows with fixed and actual references.

Licensed photo crops receive known degradations, not physical clean-capture
truth. Full pixels and provenance stay in a new --output outside the repository.
"""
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

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'apps'/'engine'))
sys.path.insert(0,str(ROOT/'scripts'))
BASELINE='306e61b1fe04f8ba2374eeb0de5ac3dc17904491'
SEED=20261107


def baseline():
    source=subprocess.check_output(['git','show',BASELINE+':apps/engine/photorecipelab/background_quality.py'],cwd=ROOT,text=True)
    namespace={'__name__':'photorecipelab._background_noise_baseline','__package__':'photorecipelab'}
    exec(compile(source,'baseline-background.py','exec'),namespace)
    return namespace['estimate_background']


def reduced(frames,truth):
    from benchmark_background_quality import score
    from photorecipelab.background_quality import estimate_background
    old=baseline()(frames,return_support=True)
    fixed=estimate_background(frames,noise_model='fixed',return_support=True)
    for i in [0,1,2,4]:np.testing.assert_array_equal(old[i],fixed[i])
    adaptive=estimate_background(frames,return_support=True)
    stack=np.sort(np.stack(frames),axis=0);count=len(frames);trim=int(count*.2)
    cv2.setRNGSeed(SEED)
    model=cv2.createBackgroundSubtractorMOG2(history=count,varThreshold=16,detectShadows=False)
    for frame in frames:model.apply(frame,learningRate=-1)
    outputs={'fixed':fixed[0],'adaptive':adaptive[0],
             'median':np.uint8(np.median(stack,axis=0)+.5),
             'trim20':np.uint8(np.mean(stack[trim:count-trim],axis=0)+.5),
             'MOG2':model.getBackgroundImage()}
    return {'scores':{name:score(image,truth) for name,image in outputs.items()},
            'temporal_sigma_codes':adaptive[3]['temporal_noise_sigma_codes'],
            'cutoff_cap_codes':adaptive[3]['robust_cutoff_cap_codes'],
            'support_fixed':fixed[3]['mean_effective_support'],
            'support_adaptive':adaptive[3]['mean_effective_support'],
            'fixed_matches_baseline':True},outputs


def cases(dest):
    from benchmark_background_quality import source
    rows=[];provenance=[];rng=np.random.default_rng(20261106)
    for pack,name in [('lily-focus','lily-0008.jpg'),('empa-museum',None)]:
        source_image,info=source(pack,name);provenance.append(info)
        h,w=source_image.shape[:2]
        truth=source_image[(h-256)//2:(h-256)//2+256,(w-384)//2:(w-384)//2+384].copy()
        for noise in [0,2,6,12]:
            for count in [5,11,21]:
                frames=[]
                for i in range(count):
                    image=truth.astype(np.float32)+rng.normal(0,noise,truth.shape)
                    x=10+(i*37)%300;image[70:130,x:x+45]=[200 if i%2 else 20,40,240]
                    frames.append(np.uint8(np.clip(image+.5,0,255)))
                row,outputs=reduced(frames,truth)
                row.update(pack=pack,kind='independent',sigma=noise,frames=count)
                rows.append(row)
                if noise==12 and count==11:
                    panels=[]
                    for label,image in [('truth',truth),('middle input',frames[count//2]),*outputs.items()]:
                        tile=cv2.copyMakeBorder(image,24,0,0,0,cv2.BORDER_CONSTANT)
                        cv2.putText(tile,label,(6,18),cv2.FONT_HERSHEY_SIMPLEX,.45,(255,255,255),1)
                        panels.append(tile)
                    while len(panels)%4:panels.append(np.zeros_like(panels[0]))
                    cv2.imwrite(str(dest/(pack+'-comparison.png')),np.vstack([np.hstack(panels[i:i+4]) for i in range(0,len(panels),4)]))
        stress_rng=np.random.default_rng(SEED);n=11
        for kind in ['low-contrast','colour-shift','spatial-correlated','shared-noise','column-noise','repeated','minority-near-half','majority']:
            for noise in [6,12]:
                frames=[];shared=stress_rng.normal(0,noise,truth.shape)
                for i in range(n):
                    perturbation=stress_rng.normal(0,noise,truth.shape).astype(np.float32)
                    if kind=='spatial-correlated':
                        perturbation=cv2.GaussianBlur(perturbation,(5,5),1)*3.48
                    elif kind=='shared-noise':perturbation=shared
                    elif kind=='column-noise':
                        perturbation=np.broadcast_to(stress_rng.normal(0,noise,(1,truth.shape[1],3)),truth.shape)
                    if kind=='repeated' and i>=3:
                        frames.append(frames[i%3].copy());continue
                    image=truth.astype(np.float32)+perturbation
                    x=10+(i*37)%300;region=np.s_[70:130,x:x+45]
                    if kind in {'minority-near-half','majority'}:
                        if i<(5 if kind=='minority-near-half' else 7):image[70:130,100:200]+=[20,30,-10]
                    elif kind=='low-contrast':image[region]+=[10,10,10]
                    elif kind=='colour-shift':image[region]+=[15,0,-15*.114/.299]
                    else:image[region]=[200 if i%2 else 20,40,240]
                    frames.append(np.uint8(np.clip(image+.5,0,255)))
                row,_=reduced(frames,truth)
                row.update(pack=pack,kind=kind,sigma=noise,frames=n)
                if kind=='majority':row['scope']='failure example: majority appearance does not identify hidden background'
                if kind in {'shared-noise','repeated'}:row['support_scope']='correlation/repetition not counted as independence'
                rows.append(row)
    (dest/'results.json').write_text(json.dumps({'baseline':BASELINE,'seeds':[20261106,SEED],
        'scope':'controlled degradations of decoded real photo crops, not optical clean captures',
        'sources':provenance,'rows':rows},indent=2),encoding='utf8')
    for kind in sorted({r['kind'] for r in rows}):
        group=[r for r in rows if r['kind']==kind]
        delta=[r['scores']['adaptive']['psnr_db']-r['scores']['fixed']['psnr_db'] for r in group]
        print(json.dumps({'kind':kind,'n':len(group),'improve':sum(d>1e-8 for d in delta),
              'same':sum(abs(d)<=1e-8 for d in delta),'worse':sum(d< -1e-8 for d in delta),
              'delta_min':min(delta),'delta_max':max(delta)}),flush=True)


def worker(args):
    from photorecipelab.background_quality import estimate_background
    from photorecipelab.performance import apply_performance_mode
    apply_performance_mode('balanced')
    rng=np.random.default_rng(SEED);frames=[]
    for i in range(5):
        tile=np.uint8(np.clip(100+rng.normal(0,12,(400,600,3))+.5,0,255))
        image=np.tile(tile,(10,10,1));image[1500:1700,300+i*900:900+i*900]=(20,220,40)
        frames.append(image)
    fn=baseline() if args.worker=='baseline' else estimate_background
    t=time.perf_counter();output=fn(frames,return_support=True);seconds=time.perf_counter()-t
    row={'worker':args.worker,'shape':[6000,4000],'frames':5,'seconds':seconds,
         'peak_process_rss_mib':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1024**2,
         'scope':'generated24MP reducer; excludes decoding, staging and exports',
         'mean_support':output[3]['mean_effective_support']}
    (args.output/(args.worker+'-24mp.json')).write_text(json.dumps(row,indent=2));print(json.dumps(row),flush=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--worker',choices=['baseline','adaptive']);parser.add_argument('--large',action='store_true')
    args=parser.parse_args()
    if args.worker:return worker(args)
    args.output.mkdir(parents=True,exist_ok=False);cv2.setNumThreads(4)
    cases(args.output)
    (args.output/'environment.json').write_text(json.dumps({'os':platform.platform(),'python':platform.python_version(),
        'numpy':np.__version__,'opencv':cv2.__version__},indent=2))
    if args.large:
        for method in ['baseline','adaptive']:
            subprocess.run([sys.executable,__file__,'--output',str(args.output),'--worker',method],cwd=ROOT,check=True)


if __name__=='__main__':main()
