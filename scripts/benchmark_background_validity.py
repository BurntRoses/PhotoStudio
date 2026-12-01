#!/usr/bin/env python3
"""Compare observed-only background recovery with a frozen baseline and NumPy.

Licensed photo crops receive controlled missing observations/noise/occluders.
They are not optical clean-capture pairs. Original photos stay outside Git.
"""
from __future__ import annotations
import argparse
import hashlib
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
sys.path.insert(0,str(ROOT/'apps'/'engine'))
BASELINE='cdf4807269f4546fc5ae7d10a0f6aa9ff1cf93af'
SEED=20261108


def previous():
    code=subprocess.check_output(['git','show',BASELINE+':apps/engine/photorecipelab/background_quality.py'],cwd=ROOT,text=True)
    scope={'__name__':'photorecipelab._background_before_validity','__package__':'photorecipelab'}
    exec(compile(code,'fixed-background-baseline.py','exec'),scope)
    return scope['estimate_background']


def digest(array):return hashlib.sha256(memoryview(np.ascontiguousarray(array))).hexdigest()


def make_observations(truth,kind,missing,sigma):
    rng=np.random.default_rng(SEED);h,w=truth.shape[:2];frames=[];masks=[]
    for i in range(7):
        image=np.uint8(np.clip(truth.astype(float)+rng.normal(0,sigma,truth.shape)+.5,0,255))
        if kind=='moving':
            x=5+(i*43)%(w-50);image[h//3:2*h//3,x:x+40]=(20,220,40)
        elif kind=='majority' and i<5:image[h//3:2*h//3,w//3:2*w//3]=(20,220,40)
        mask=None
        if missing!='full' and i!=3:
            mask=np.full((h,w),255,np.uint8)
            mask[:,:24+i*4]=0 if i%2==0 else 255
            if i%2:mask[:,-24-i*4:]=0
            if missing=='holes':mask[h//2-24:h//2+24,w//2-24+i*3:w//2+24+i*3]=0
            image[mask==0]=0
        frames.append(image);masks.append(mask)
    return frames,masks


def mse(image,truth,valid=None):
    delta=(image.astype(float)-truth.astype(float))**2
    return float(np.mean(delta if valid is None else delta[valid])) if valid is None or valid.any() else None


def controlled(dest):
    from benchmark_background_quality import source
    from photorecipelab.background_quality import estimate_background
    old=previous();rows=[];sources=[]
    for pack,name in [('lily-focus','lily-0008.jpg'),('empa-museum',None)]:
        original,info=source(pack,name);sources.append(info);h,w=original.shape[:2]
        truth=original[(h-192)//2:(h-192)//2+192,(w-288)//2:(w-288)//2+288].copy()
        for kind in ['static','moving','majority']:
            for missing in ['border','holes','full']:
                for sigma in [0,12]:
                    frames,masks=make_observations(truth,kind,missing,sigma)
                    valid=np.stack([np.ones(truth.shape[:2],bool) if mask is None else mask>0 for mask in masks])
                    coverage=valid.sum(axis=0);before=[digest(f) for f in frames]
                    # Actual mature NumPy masked median, computed independently
                    # of this implementation's padded rank selection.
                    observed=np.ma.array(np.stack(frames),mask=np.broadcast_to(~valid[:,:,:,None],(7,*truth.shape)))
                    reference=np.uint8(np.ma.median(observed,axis=0).filled(0)+.5)
                    changed=[f.copy() for f in frames];rng=np.random.default_rng(27)
                    for frame,mask in zip(changed,masks):
                        if mask is not None:frame[mask==0]=rng.integers(0,256,(np.count_nonzero(mask==0),3),dtype=np.uint8)
                    for mode in ['robust','medoid','median']:
                        baseline=old(frames,mode=mode,return_support=True)
                        current=estimate_background(frames,mode=mode,valid_masks=masks,return_support=True)
                        repeated=estimate_background(changed,mode=mode,valid_masks=masks,return_support=True)
                        for index in [0,1,2,4]:np.testing.assert_array_equal(current[index],repeated[index])
                        assert current[3]==repeated[3]
                        if missing=='full':
                            for index in [0,1,2,4]:np.testing.assert_array_equal(current[index],baseline[index])
                            assert current[3]==baseline[3]
                        if mode=='median':np.testing.assert_array_equal(current[0],reference)
                        rows.append({'pack':pack,'kind':kind,'missing':missing,'sigma_codes':sigma,'mode':mode,
                            'old_mse':mse(baseline[0],truth),'new_mse':mse(current[0],truth),'numpy_masked_median_mse':mse(reference,truth),
                            'old_partial_mse':mse(baseline[0],truth,coverage<7),'new_partial_mse':mse(current[0],truth,coverage<7),
                            'old_mean_support':baseline[3]['mean_effective_support'],'new_mean_support':current[3]['mean_effective_support'],
                            'missing_values_irrelevant':True,'majority_occlusion_recovered':False if kind=='majority' else None})
                        if mode=='robust' and missing=='border' and sigma==12 and kind=='moving':
                            tiles=[]
                            for label,image in [('known target',truth),('middle observed input',frames[3]),('previous / missing=black',baseline[0]),
                                                ('observed-only robust',current[0]),('NumPy masked median',reference)]:
                                tile=cv2.copyMakeBorder(image,24,0,0,0,cv2.BORDER_CONSTANT)
                                cv2.putText(tile,label,(5,17),cv2.FONT_HERSHEY_SIMPLEX,.4,(255,255,255),1)
                                tiles.append(tile)
                            assert cv2.imwrite(str(dest/(pack+'-comparison.png')),np.hstack(tiles))
                    assert before==[digest(f) for f in frames]
    summary={'baseline':BASELINE,'seed':SEED,'sources':sources,'scope':__doc__,'rows':rows,
        'environment':{'platform':platform.platform(),'python':platform.python_version(),'numpy':np.__version__,'opencv':cv2.__version__}}
    (dest/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2))
    for mode in ['robust','medoid','median']:
        group=[r for r in rows if r['mode']==mode]
        print(json.dumps({'mode':mode,'cases':len(group),'improved':sum(r['new_mse']<r['old_mse'] for r in group),
            'equal':sum(r['new_mse']==r['old_mse'] for r in group),'worse':sum(r['new_mse']>r['old_mse'] for r in group)}),flush=True)


def worker(args):
    from photorecipelab.background_quality import estimate_background
    from photorecipelab.performance import apply_performance_mode
    apply_performance_mode('balanced')
    if args.case=='large':
        rng=np.random.default_rng(SEED);tile=rng.integers(40,180,(400,600,3),dtype=np.uint8)
        truth=np.tile(tile,(10,10,1));frames=[];masks=[]
        for i in range(5):
            frame=truth.copy();frame[1500:1700,300+i*900:900+i*900]=(20,220,40)
            mask=None
            if not args.crop and i!=2:
                mask=np.full(truth.shape[:2],255,np.uint8)
                if i%2:mask[:,-96:]=0
                else:mask[:,:96]=0
                mask[1000:1100,2000:2100]=0;frame[mask==0]=0
            frames.append(frame);masks.append(mask)
        provenance={'kind':'generated 24MPx5 display-domain texture; not real high-resolution photos','seed':SEED}
        del truth
    else:
        from photorecipelab.sample_packs import entry,folder,installed
        from photorecipelab.model_manager import sha256
        from photorecipelab.operations import _load_all
        pack=entry(args.case);assert installed(pack)
        paths=[folder(pack)/f['name'] for f in pack['files']]
        before=[sha256(p) for p in paths];assert before==[f['sha256'] for f in pack['files']]
        frames,geometry,masks=_load_all(paths,640,align_mode='auto',auto_crop=args.crop,with_masks=True)
        provenance={k:pack[k] for k in ['id','author','source','license']}
        provenance.update(source_sha256=before,geometry=geometry)
        assert before==[sha256(p) for p in paths]
    fn=previous() if args.worker=='baseline' else estimate_background
    options={'valid_masks':masks} if args.worker=='current' else {}
    start=time.perf_counter();result,occ,agreement,report,support=fn(frames,return_support=True,**options)
    elapsed=time.perf_counter()-start
    peak=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/(2**20 if sys.platform=='darwin' else 1024)
    row={'worker':args.worker,'case':args.case,'crop':args.crop,'seconds':elapsed,'peak_rss_mib':peak,
        'scope':'reducer only; RSS includes input generation or decoding/geometry; single non-exclusive observation',
        'size':list(result.shape[1::-1]),'frames':len(frames),'provenance':provenance,'report':report,
        'sha256':{'candidate':digest(result),'occupancy':digest(occ),'agreement':digest(agreement),'support':digest(support)}}
    tag=args.case+('-crop' if args.crop else '-full')+'-'+args.worker
    if args.case!='large':assert cv2.imwrite(str(args.output/(tag+'.png')),result)
    (args.output/(tag+'.json')).write_text(json.dumps(row,ensure_ascii=False,indent=2))
    print(json.dumps({k:row[k] for k in ['case','worker','crop','seconds','peak_rss_mib','size','frames']}),flush=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--worker',choices=['baseline','current']);parser.add_argument('--case',default='large',choices=['large','brisbane-traffic','hdrplus-chair-burst'])
    parser.add_argument('--crop',action='store_true');args=parser.parse_args()
    args.output.mkdir(parents=True,exist_ok=True)
    if args.worker:worker(args)
    else:controlled(args.output)


if __name__=='__main__':main()
