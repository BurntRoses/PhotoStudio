#!/usr/bin/env python3
"""Licensed backgrounds with fixed synthetic occluders/noise and real sequences."""
import argparse
import json
from pathlib import Path
import resource
import subprocess
import sys
import time

import cv2
import numpy as np

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'apps/engine'))
BASELINE='1506433e667584477e1f2f851132efc8b7f5c6e9'
SEED=20261106


def legacy():
    code=subprocess.check_output(['git','show',BASELINE+':apps/engine/photorecipelab/scene_quality.py'],cwd=ROOT,text=True)
    scope={'__package__':'photorecipelab','__name__':'photorecipelab._old_background'}
    exec(compile(code,'previous-background.py','exec'),scope)
    return scope['background_median']


def source(pack_id,name=None):
    from photorecipelab.sample_packs import entry,folder,installed
    from photorecipelab.model_manager import sha256
    from photorecipelab.operations import read_image
    pack=entry(pack_id);assert installed(pack)
    item=next((f for f in pack['files'] if f['name']==name),pack['files'][0]);path=folder(pack)/item['name']
    assert sha256(path)==item['sha256']
    return read_image(path,1600),{'pack':pack_id,'file':path.name,'sha256':item['sha256'],
        'source':pack['source'],'author':pack['author'],'license':pack['license']}


def score(image,truth):
    mse=float(np.mean((image.astype(np.float64)-truth)**2))
    return {'mse':mse,'psnr_db':float(10*np.log10(255**2/max(mse,1e-10)))}


def controlled(dest):
    from photorecipelab.background_quality import estimate_background
    old=legacy();rng=np.random.default_rng(SEED);rows=[];sources=[]
    for pack,name in [('lily-focus','lily-0008.jpg'),('empa-museum',None)]:
        image,info=source(pack,name);h,w=image.shape[:2]
        truth=image[(h-256)//2:(h-256)//2+256,(w-384)//2:(w-384)//2+384].copy();sources.append(info)
        for noise in [0,2,6,12]:
            for count in [5,11,21]:
                frames=[]
                for i in range(count):
                    img=truth.astype(np.float32)+rng.normal(0,noise,truth.shape)
                    x=10+(i*37)%300;img[70:130,x:x+45]=[200 if i%2 else 20,40,240]
                    frames.append(np.uint8(np.clip(img+.5,0,255)))
                outputs={'old_medoid':old(frames,mode='medoid')[0],
                    'new_default':estimate_background(frames)[0],
                    'numpy_median':np.uint8(np.median(np.stack(frames),axis=0)+.5)}
                # Independent fixed 20% per-channel trimmed mean, not tuned to GT.
                stack=np.sort(np.stack(frames),axis=0);trim=int(count*.2)
                outputs['trimmed_mean20']=np.uint8(np.mean(stack[trim:count-trim],axis=0)+.5)
                cv2.setRNGSeed(SEED)
                model=cv2.createBackgroundSubtractorMOG2(history=count,varThreshold=16,detectShadows=False)
                for frame in frames:model.apply(frame,learningRate=-1)
                outputs['OpenCV_MOG2']=model.getBackgroundImage()
                row={'source':pack,'noise_sigma':noise,'frames':count,
                     'scores':{k:score(v,truth) for k,v in outputs.items()}}
                rows.append(row);print(json.dumps(row),flush=True)
                if noise==6 and count==11:
                    panels=[]
                    for key,img in [('input',frames[count//2]),*outputs.items(),('reference',truth)]:
                        tile=cv2.copyMakeBorder(img,24,0,0,0,cv2.BORDER_CONSTANT)
                        cv2.putText(tile,key,(5,17),cv2.FONT_HERSHEY_SIMPLEX,.45,(255,255,255),1)
                        panels.append(tile)
                    cv2.imwrite(str(dest/(pack+'-controlled.jpg')),np.vstack([np.hstack(panels[:3]),np.hstack(panels[3:6])]))
        # Observed majority occlusion stays a failure even though support is high.
        frames=[truth.copy() for _ in range(7)]
        for img in frames[:5]:img[70:130,100:200]=(20,210,60)
        candidate,_,_,report,support=estimate_background(frames,return_support=True)
        rows.append({'source':pack,'case':'majority-occlusion','background_hidden_fraction':5/7,
            'score':score(candidate,truth),'occluded_roi_mean_support':float(support[70:130,100:200].mean()),
            'scope':'FAIL: true background not identified from majority appearance; no claim support certifies truth'})
    (dest/'controlled.json').write_text(json.dumps({'seed':SEED,'sources':sources,'cases':rows,
        'scope':'synthetic moving opaque RGB rectangles and independent Gaussian noise on real 8-bit decoded crops; not physical capture ground truth',
        'reference_scope':'MOG2 is an ordered online update with automatic learning rate, not an oracle stationary-background initializer'},indent=2))


def real(dest):
    from photorecipelab.background_quality import estimate_background
    from photorecipelab.sample_packs import entry,folder,installed
    from photorecipelab.model_manager import sha256
    from photorecipelab.image_io import imread,imwrite
    pack=entry('brisbane-traffic');assert installed(pack)
    images=[]
    for item in pack['files']:
        path=folder(pack)/item['name'];assert sha256(path)==item['sha256'];images.append(imread(path))
    old=legacy()(images,mode='medoid')[0]
    result,occupancy,agreement,report,support=estimate_background(images,return_support=True)
    for name,img in [('old',old),('new',result),('input',images[len(images)//2])]:assert imwrite(dest/(name+'.png'),img)
    (dest/'real.json').write_text(json.dumps({'source':{k:pack[k] for k in ['source','license','author']},
        'shape':list(images[0].shape),'frames':len(images),'mean_change_from_old_codes':float(np.abs(result.astype(float)-old).mean()),
        'report':report,'scope':'real video-derived sequence, no clean ground-truth background'},indent=2))


def worker(args):
    from photorecipelab.performance import apply_performance_mode
    apply_performance_mode('balanced')
    from photorecipelab import operations,scene_quality
    if args.worker=='old':
        scene_quality.background_median=legacy()
        code=subprocess.check_output(['git','show',BASELINE+':apps/engine/photorecipelab/operations.py'],cwd=ROOT,text=True)
        scope={'__package__':'photorecipelab','__name__':'photorecipelab._old_ops'}
        exec(compile(code,'previous-ops.py','exec'),scope);fn=scope['_simple_composite']
    else:fn=operations._simple_composite
    if args.case=='generated24mp':paths=sorted((args.output/'inputs24mp').glob('*.png'))
    else:
        from photorecipelab.sample_packs import entry,folder
        pack=entry('brisbane-traffic');paths=[folder(pack)/f['name'] for f in pack['files']]
    target=args.output/(args.case+'-'+args.worker);target.mkdir(exist_ok=True)
    start=time.perf_counter();result=fn(paths,target,'median',0);elapsed=time.perf_counter()-start
    print(json.dumps({'case':args.case,'method':args.worker,'frames':len(paths),'seconds':elapsed,
        'process_peak_rss_mib':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/(1024**2 if sys.platform=='darwin' else 1024),
        'report':json.loads((target/'background_report.json').read_text(encoding='utf8'))}))


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',required=True,type=Path)
    p.add_argument('--worker',choices=['old','new']);p.add_argument('--case',choices=['brisbane','generated24mp'],default='brisbane')
    p.add_argument('--performance-only',action='store_true');args=p.parse_args();args.output.mkdir(parents=True,exist_ok=True)
    if args.worker:return worker(args)
    if not args.performance_only:controlled(args.output);real(args.output)
    from photorecipelab.image_io import imwrite
    inputs=args.output/'inputs24mp';inputs.mkdir(exist_ok=True)
    if not list(inputs.glob('*.png')):
        rng=np.random.default_rng(SEED);tile=np.uint8(rng.integers(40,180,(400,600,3)))
        for i in range(5):
            frame=np.tile(tile,(10,10,1));frame[1500:1700,300+i*900:900+i*900]=(20,220,40)
            assert imwrite(inputs/f'{i}.png',frame)
    runs=[]
    for case in ['brisbane','generated24mp']:
        for method in ['old','new']:
            out=subprocess.check_output([sys.executable,__file__,'--output',str(args.output),'--worker',method,'--case',case],cwd=ROOT,text=True)
            row=json.loads(out);runs.append(row);print(json.dumps(row),flush=True)
    (args.output/'performance.json').write_text(json.dumps(runs,indent=2))


if __name__=='__main__':main()
