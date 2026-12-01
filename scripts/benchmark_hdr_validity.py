#!/usr/bin/env python3
"""Exposure fusion with unavailable warp observations; licensed originals stay local.

The generated target is full-observation, reference-pose SDR Mertens, not a
radiance truth. Losing an exposure can legitimately change its local tone.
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
sys.path.insert(0,str(ROOT/'apps/engine'))
BASELINE='067e8d76332818db8644b55c31e1858f5a9f3366'
KINDS=['constant','colour','clipped','static']


def digest(array):return hashlib.sha256(memoryview(np.ascontiguousarray(array))).hexdigest()


def previous():
    code=subprocess.check_output(['git','show',BASELINE+':apps/engine/photorecipelab/hdr_quality.py'],cwd=ROOT,text=True)
    scope={'__name__':'photorecipelab._hdr_pre_validity','__package__':'photorecipelab'}
    exec(compile(code,'fixed-baseline-hdr.py','exec'),scope);return scope


def generated(kind,missing,sigma):
    from benchmark_hdr_quality import controlled
    images,truth,_=controlled('colour' if kind=='static' else kind)
    if kind=='constant':images=[np.full_like(im,150) for im in images];truth=[im.copy() for im in images]
    if kind=='static':
        images=[np.uint8(np.clip(images[1].astype(float)*v,0,255)) for v in [.7,1,1.3]]
        truth=[im.copy() for im in images]
    target=np.uint8(np.clip(cv2.createMergeMertens(1,1,1).process(truth)*255+.5,0,255))
    rng=np.random.default_rng(20261108);masks=[]
    for i,im in enumerate(images):
        if sigma:im[:]=np.uint8(np.clip(im.astype(float)+rng.normal(0,sigma,im.shape),0,255))
        mask=None
        if missing!='full' and i!=1:
            mask=np.full(im.shape[:2],255,np.uint8)
            if i==0:mask[:,:32]=0
            else:mask[:,-32:]=0
            if missing=='holes':mask[70:115,75+i*65:100+i*65]=0
            im[mask==0]=0
        masks.append(mask)
    return images,masks,target,1,{'kind':'generated display-domain brackets; reference-pose full-observation SDR target','seed':20261108}


def inputs(args):
    if args.case in KINDS:return generated(args.case,args.missing,args.sigma)
    if args.case=='large':
        from benchmark_hdr_preparation import inputs as old_inputs
        images,provenance,_=old_inputs('24mp-selected')
        mask=np.full(images[0].shape[:2],255,np.uint8);mask[:,:192]=0
        mask[1500:1750,2800:3050]=0;images[1][mask==0]=0
        return images,[None,mask],None,0,provenance
    from photorecipelab.sample_packs import entry,folder,installed
    from photorecipelab.operations import _load_all
    from photorecipelab.model_manager import sha256
    pack=entry('empa-market-motion' if args.case=='market' else 'empa-museum');assert installed(pack)
    paths=[folder(pack)/f['name'] for f in pack['files']];before=[sha256(p) for p in paths]
    assert before==[f['sha256'] for f in pack['files']]
    reference=3 if args.case=='market' else -1
    images,geometry,masks=_load_all(paths,1600,align_mode='auto',auto_crop=args.crop,
        reference_index=reference if reference>=0 else None,with_masks=True)
    assert before==[sha256(p) for p in paths]
    provenance={k:pack[k] for k in ['id','version','author','source','license']}
    provenance.update(source_sha256=before,geometry=geometry,originals_unchanged=True)
    return images,masks,None,reference,provenance


def worker(args):
    from photorecipelab import hdr_quality as hdr
    from photorecipelab.performance import apply_performance_mode
    apply_performance_mode('balanced')
    images,masks,target,reference,provenance=inputs(args);before=[digest(im) for im in images]
    module=previous() if args.worker=='baseline' else hdr.__dict__
    started=time.perf_counter()
    if args.worker=='native':prepared=images;motion=None;report={}
    else:
        kwargs={'reference_index':reference}
        if args.worker=='current':kwargs['valid_masks']=masks
        prepared,motion,report=module['prepare_exposure'](images,**kwargs)
    preparation=time.perf_counter()-started;started=time.perf_counter()
    result=(hdr.render_exposure(prepared,valid_masks=masks) if args.worker=='current'
            else module['render_exposure'](prepared))
    fusion=time.perf_counter()-started
    peak=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/(2**20 if sys.platform=='darwin' else 1024)
    row={'case':args.case,'method':args.worker,'missing':args.missing,'sigma':args.sigma,'crop':args.crop,
        'frames':len(images),'size':list(images[0].shape[1::-1]),'preparation_seconds':preparation,'fusion_seconds':fusion,
        'peak_rss_mib':peak,'scope':'single preparation and fusion core; RSS includes decode/geometry/target generation',
        'input_sha256':before,'prepared_sha256':[digest(im) for im in prepared],'result_sha256':digest(result),
        'baseline_commit':BASELINE,'provenance':provenance,'report':report}
    if target is not None:row['mse_codes']=float(np.mean((result.astype(float)-target.astype(float))**2))
    if motion is not None:row['motion_pixels']=int(np.count_nonzero(motion))
    if args.worker=='current' and args.case!='large':
        changed=[im.copy() for im in images];rng=np.random.default_rng(471)
        for image,mask in zip(changed,masks):
            if mask is not None:image[mask==0]=rng.integers(0,256,(np.count_nonzero(mask==0),3),dtype=np.uint8)
        repeated,other,info=hdr.prepare_exposure(changed,reference_index=reference,valid_masks=masks)
        np.testing.assert_array_equal(other,motion);assert info==report
        for a,b,mask in zip(prepared,repeated,masks):
            if mask is None:np.testing.assert_array_equal(a,b)
            else:np.testing.assert_array_equal(a[mask>0],b[mask>0])
        repeated_result=hdr.render_exposure(repeated,valid_masks=masks)
        if any(mask is not None for mask in masks):np.testing.assert_array_equal(result,repeated_result)
        else:assert np.abs(result.astype(int)-repeated_result.astype(int)).max()<=1
        row['missing_values_irrelevant']=True
    assert before==[digest(im) for im in images]
    tag=f'{args.case}-{args.missing}-s{args.sigma:g}'+('-crop' if args.crop else '')
    dest=args.output/tag/args.worker;dest.mkdir(parents=True,exist_ok=False)
    if args.case!='large':
        assert cv2.imwrite(str(dest/'result.png'),result)
        if motion is not None:assert cv2.imwrite(str(dest/'motion.png'),motion)
    (dest/'summary.json').write_text(json.dumps(row,ensure_ascii=False,indent=2))
    print(json.dumps({k:v for k,v in row.items() if k not in {'report','provenance','input_sha256','prepared_sha256','result_sha256'}},ensure_ascii=False),flush=True)


def main():
    p=argparse.ArgumentParser();p.add_argument('--output',type=Path,required=True)
    p.add_argument('--worker',choices=['baseline','current','native']);p.add_argument('--case',choices=KINDS+['market','museum','large'],default='static')
    p.add_argument('--missing',choices=['border','holes','full'],default='border');p.add_argument('--sigma',type=float,default=0)
    p.add_argument('--crop',action='store_true');args=p.parse_args()
    if args.worker:return worker(args)
    for case in KINDS:
        for missing in ['border','holes','full']:
            for sigma in [0,8]:
                for method in ['baseline','current','native']:
                    subprocess.run([sys.executable,__file__,'--output',str(args.output),'--case',case,
                        '--missing',missing,'--sigma',str(sigma),'--worker',method],check=True)
    rows=[]
    for current in sorted(args.output.glob('*/current/summary.json')):
        new=json.loads(current.read_text());old=json.loads((current.parent.parent/'baseline/summary.json').read_text())
        native=json.loads((current.parent.parent/'native/summary.json').read_text())
        assert new['missing_values_irrelevant']
        diff=np.abs(cv2.imread(str(current.parent/'result.png')).astype(int)-cv2.imread(str(current.parent.parent/'baseline/result.png')).astype(int))
        if new['missing']=='full':
            assert new['prepared_sha256']==old['prepared_sha256'] and diff.max()<=1
        rows.append({'case':new['case'],'missing':new['missing'],'sigma':new['sigma'],
            'old_mse':old['mse_codes'],'new_mse':new['mse_codes'],'native_mse':native['mse_codes'],
            'old_motion_pixels':old['motion_pixels'],'new_motion_pixels':new['motion_pixels'],
            'max_result_difference':int(diff.max())})
    summary={'rows':rows,'baseline_commit':BASELINE,'environment':{'platform':platform.platform(),
        'python':platform.python_version(),'opencv':cv2.__version__,'numpy':np.__version__},
        'better':sum(r['new_mse']<r['old_mse'] for r in rows),
        'equal':sum(r['new_mse']==r['old_mse'] for r in rows),'worse':sum(r['new_mse']>r['old_mse'] for r in rows)}
    (args.output/'summary.json').write_text(json.dumps(summary,indent=2))


if __name__=='__main__':main()
