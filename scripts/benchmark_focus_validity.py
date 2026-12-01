#!/usr/bin/env python3
"""Known display-domain focus truth with explicit missing warp support.

Old fusion has no validity input. Current fusion uses the exact warp masks;
these are unavailable observations, not black object segmentation. Real JPEG
cases retain original licensing and have no complete optical focus truth.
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
BASELINE='afd09377d4010c45027a79f7913c6297f70c4c1f'
CASES=['constant','texture','holes','full']
PACKS=['lily-focus','devcam-shelf','devcam-balcony']


def digest(array):return hashlib.sha256(memoryview(np.ascontiguousarray(array))).hexdigest()


def previous():
    scope={'__name__':'photorecipelab._focus_pre_validity','__package__':'photorecipelab'}
    code=subprocess.check_output(['git','show',BASELINE+':apps/engine/photorecipelab/quality_fusion.py'],cwd=ROOT,text=True)
    exec(compile(code,'fixed-baseline-focus.py','exec'),scope);return scope['focus_fusion']


def generate(case,sigma,seed,large=False):
    rng=np.random.default_rng(seed);h,w,n=(4000,6000,5) if large else (192,288,3)
    truth=np.full((h,w,3),150,np.uint8)
    if case!='constant':
        # A small reproducible patch tiles without a large float RGB truth.
        block=cv2.GaussianBlur(rng.integers(30,220,(192,288,3),dtype=np.uint8),(0,0),.6)
        truth[:]=np.tile(block,((h+191)//192,(w+287)//288,1))[:h,:w]
    blur=cv2.GaussianBlur(truth,(0,0),3);images=[];masks=[]
    for i in range(n):
        image=blur.copy();x1=i*w//n;x2=(i+1)*w//n
        image[:,x1:x2]=truth[:,x1:x2]
        if sigma:
            for y in range(0,h,128):image[y:y+128]=np.uint8(np.clip(image[y:y+128].astype(np.float32)+rng.normal(0,sigma,image[y:y+128].shape),0,255))
        mask=None
        if i!=n//2 and case!='full':
            mask=np.full((h,w),255,np.uint8)
            if i<n//2:mask[:,:32]=0
            else:mask[:,-32:]=0
            if case=='holes':mask[h//3:h//3+31,w//3:w//3+29]=0
            image[mask==0]=0
        images.append(image);masks.append(mask)
    return images,masks,truth


def quality(output,truth):
    total=0.;absolute=0;maximum=0
    for y in range(0,len(output),128):
        delta=output[y:y+128].astype(np.int16)-truth[y:y+128].astype(np.int16)
        absolute+=int(np.abs(delta).sum());maximum=max(maximum,int(np.abs(delta).max()))
        total+=float(np.sum(delta.astype(np.float64)**2))
    return {'mse_codes':total/output.size,'mae_codes':absolute/output.size,'max_abs_codes':maximum}


def worker(args):
    from photorecipelab.quality_fusion import focus_fusion
    from photorecipelab.performance import apply_performance_mode
    apply_performance_mode('balanced')
    provenance={'kind':'generated display focus/noise and missing support; not optical truth','seed':args.seed}
    if args.case in PACKS:
        from photorecipelab.sample_packs import entry,folder,installed
        from photorecipelab.operations import _load_all
        from photorecipelab.model_manager import sha256
        pack=entry(args.case);assert installed(pack)
        paths=[folder(pack)/f['name'] for f in pack['files']];expected=[f['sha256'] for f in pack['files']]
        assert [sha256(p) for p in paths]==expected
        images,geometry,masks=_load_all(paths,1600,'auto',args.crop,True,with_masks=True)
        assert [sha256(p) for p in paths]==expected
        provenance={k:pack[k] for k in ['id','version','author','source','license']}
        provenance.update(source_sha256=expected,geometry=geometry,originals_unchanged=True);truth=None
    else:images,masks,truth=generate(args.case,args.sigma,args.seed,args.large)
    before=[digest(im) for im in images];run=previous() if args.worker=='baseline' else focus_fusion
    started=time.perf_counter()
    result,source,confidence,report=(run(images,source_indices=True) if args.worker=='baseline' else
        run(images,source_indices=True,valid_masks=masks))
    seconds=time.perf_counter()-started
    peak=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/(2**20 if sys.platform=='darwin' else 1024)
    invalid=0
    for i,mask in enumerate(masks):
        if mask is not None:invalid+=int(np.count_nonzero((source==i)&(mask==0)))
    row={'case':args.case,'method':args.worker,'baseline_commit':BASELINE,'sigma':args.sigma,'seed':args.seed,
        'large':args.large,'crop':args.crop,'size':list(result.shape[1::-1]),'frames':len(images),'seconds':seconds,
        'peak_rss_mib':peak,'scope':'single fusion core; process RSS includes input/decode/geometry, not export timing',
        'selected_invalid_pixels':invalid,'input_sha256':before,'result_sha256':digest(result),
        'source_sha256':digest(source),'confidence_sha256':digest(confidence),'report':report,'provenance':provenance}
    if truth is not None:row.update(quality(result,truth))
    assert before==[digest(im) for im in images]
    if args.worker=='current' and not args.large:
        changed=[im.copy() for im in images];rng=np.random.default_rng(329)
        for im,mask in zip(changed,masks):
            if mask is not None:im[mask==0]=rng.integers(0,256,(np.count_nonzero(mask==0),3),dtype=np.uint8)
        repeated=run(changed,source_indices=True,valid_masks=masks)
        for a,b in zip([result,source,confidence],repeated[:3]):np.testing.assert_array_equal(a,b)
        row['missing_values_randomized_result_equal']=True
    tag=f'{args.case}-s{args.sigma:g}-seed{args.seed}'+('-large' if args.large else '')+('-crop' if args.crop else '')
    dest=args.output/tag/args.worker;dest.mkdir(parents=True,exist_ok=False)
    if not args.large:
        assert cv2.imwrite(str(dest/'result.png'),result)
        assert cv2.imwrite(str(dest/'sources.tiff'),source)
    (dest/'summary.json').write_text(json.dumps(row,ensure_ascii=False,indent=2))
    print(json.dumps({k:v for k,v in row.items() if k not in {'provenance','report','input_sha256','result_sha256','source_sha256','confidence_sha256'}},ensure_ascii=False),flush=True)


def main():
    p=argparse.ArgumentParser();p.add_argument('--output',type=Path,required=True)
    p.add_argument('--worker',choices=['baseline','current']);p.add_argument('--case',choices=CASES+PACKS,default='texture')
    p.add_argument('--sigma',type=float,default=0);p.add_argument('--seed',type=int,default=20261107)
    p.add_argument('--large',action='store_true');p.add_argument('--crop',action='store_true');args=p.parse_args()
    if args.worker:return worker(args)
    for case in CASES:
        for sigma in [0,4,12]:
            for seed in [20261107,20261108]:
                for method in ['baseline','current']:
                    command=[sys.executable,__file__,'--output',str(args.output),'--case',case,'--sigma',str(sigma),
                             '--seed',str(seed),'--worker',method]
                    subprocess.run(command,check=True)
    (args.output/'environment.json').write_text(json.dumps({'platform':platform.platform(),'python':platform.python_version(),
        'opencv':cv2.__version__,'numpy':np.__version__,'baseline_commit':BASELINE},indent=2))
    rows=[]
    for current in sorted(args.output.glob('*/current/summary.json')):
        new=json.loads(current.read_text());old=json.loads((current.parent.parent/'baseline/summary.json').read_text())
        assert new['selected_invalid_pixels']==0 and new['missing_values_randomized_result_equal']
        if new['case']=='full':
            for key in ['result_sha256','source_sha256','confidence_sha256']:assert old[key]==new[key]
        rows.append({'case':new['case'],'sigma':new['sigma'],'seed':new['seed'],
            'old_mse':old['mse_codes'],'new_mse':new['mse_codes'],
            'old_invalid_sources':old['selected_invalid_pixels'],'new_invalid_sources':new['selected_invalid_pixels']})
    summary={'rows':rows,'better':sum(r['new_mse']<r['old_mse'] for r in rows),
        'equal':sum(r['new_mse']==r['old_mse'] for r in rows),'worse':sum(r['new_mse']>r['old_mse'] for r in rows)}
    (args.output/'summary.json').write_text(json.dumps(summary,indent=2))


if __name__=='__main__':main()
