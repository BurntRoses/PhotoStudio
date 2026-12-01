#!/usr/bin/env python3
"""Compare exact HDR prepared pixels and resource use in fresh workers.

Licensed originals remain local. 24MP inputs are generated, not a camera test.
The unchanged OpenCV Mertens stage is measured separately on the small cases.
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
BASELINE='28d7cea803591a19df7b2c198e4a8014064ea952'
CASES=['colour','clipped','static','market','museum','24mp-selected','24mp-auto']


def digest(array):
    return hashlib.sha256(memoryview(np.ascontiguousarray(array))).hexdigest()


def inputs(case):
    from benchmark_hdr_quality import controlled
    if case in {'colour','clipped','static'}:
        images,_,_=controlled('colour' if case=='static' else case)
        if case=='static':images=[np.uint8(np.clip(images[1].astype(float)*v,0,255)) for v in [.7,1,1.3]]
        return images,{'kind':'generated analytic bracket'},None
    if case.startswith('24mp'):
        images=[]
        x=np.arange(6000,dtype=np.float32)[None,:]
        for index,factor in enumerate([.7,1.3]):
            image=np.empty((4000,6000,3),np.uint8)
            for y in range(0,4000,128):
                yy=np.arange(y,min(y+128,4000),dtype=np.float32)[:,None]
                base=30+180*x/5999+9*np.sin(yy/17)+7*np.cos(x/19)
                for channel,offset in enumerate([-12,0,12]):
                    image[y:y+128,:,channel]=np.uint8(np.clip((base+offset)*factor+.5,0,255))
            image[1600:2100,700+index*2400:1200+index*2400]=[240,80,20]
            images.append(image)
        return images,{'kind':'generated 24MP pair; no optical ground truth'},None
    from photorecipelab.operations import _load_all
    from photorecipelab.sample_packs import entry,folder,installed
    from photorecipelab.model_manager import sha256
    pack=entry('empa-market-motion' if case=='market' else 'empa-museum')
    assert installed(pack)
    paths=[folder(pack)/f['name'] for f in pack['files']]
    expected=[f['sha256'] for f in pack['files']]
    assert [sha256(p) for p in paths]==expected
    images,geometry=_load_all(paths,1600,align_mode='auto',auto_crop=True)
    provenance={k:pack[k] for k in ['id','version','author','source','license']}
    provenance['source_sha256']=expected
    return images,provenance,geometry


def worker(args):
    from photorecipelab import hdr_quality as current
    from photorecipelab.performance import apply_performance_mode
    apply_performance_mode('balanced')
    module=current.__dict__
    if args.worker=='baseline':
        source=subprocess.check_output(['git','show',BASELINE+':apps/engine/photorecipelab/hdr_quality.py'],cwd=ROOT,text=True)
        module={'__name__':'photorecipelab._hdr_baseline','__package__':'photorecipelab'}
        exec(compile(source,'fixed-baseline-hdr.py','exec'),module)
    started=time.perf_counter()
    images,provenance,geometry=inputs(args.case)
    input_seconds=time.perf_counter()-started
    before=[digest(im) for im in images]
    reference=-1 if args.case in {'static','museum','24mp-auto'} else (3 if args.case=='market' else 0)
    started=time.perf_counter()
    prepared,mask,report=module['prepare_exposure'](images,reference_index=reference)
    seconds=time.perf_counter()-started
    peak=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/(1024**2 if sys.platform=='darwin' else 1024)
    assert before==[digest(im) for im in images]
    stable_report={k:v for k,v in report.items() if k!='memory_policy'}
    row={'case':args.case,'method':args.worker,'baseline_commit':BASELINE,
         'frames':len(images),'size':list(images[0].shape[1::-1]),'input_seconds':input_seconds,
         'preparation_seconds':seconds,'peak_rss_mib_at_preparation':peak,
         'scope':'prepare_exposure only; process RSS includes inputs/decode/geometry',
         'prepared_sha256':[digest(im) for im in prepared],'motion_sha256':digest(mask),
         'report':stable_report,'provenance':provenance,'geometry':geometry,'original_work_pixels_unchanged':True}
    dest=args.output/args.case/args.worker;dest.mkdir(parents=True,exist_ok=False)
    if not args.case.startswith('24mp'):
        started=time.perf_counter();result=current.render_exposure(prepared)
        row['mertens_seconds']=time.perf_counter()-started
        cv2.imwrite(str(dest/'fusion.png'),result)
    (dest/'summary.json').write_text(json.dumps(row,ensure_ascii=False,indent=2))
    print(json.dumps({k:v for k,v in row.items() if k not in {'report','provenance','geometry','prepared_sha256'}},ensure_ascii=False))


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--case',choices=CASES,default='colour')
    parser.add_argument('--worker',choices=['baseline','current'])
    args=parser.parse_args()
    if args.worker:return worker(args)
    rows=[]
    for case in CASES:
        pair=[]
        for method in ['baseline','current']:
            subprocess.run([sys.executable,__file__,'--output',str(args.output),'--case',case,'--worker',method],check=True)
            pair.append(json.loads((args.output/case/method/'summary.json').read_text()))
        old,new=pair
        for key in ['prepared_sha256','motion_sha256','report']:
            assert old[key]==new[key],(case,key)
        row={'case':case,'baseline_seconds':old['preparation_seconds'],'current_seconds':new['preparation_seconds'],
             'baseline_rss_mib':old['peak_rss_mib_at_preparation'],'current_rss_mib':new['peak_rss_mib_at_preparation'],
             'prepared_mask_report_equal':True}
        if not case.startswith('24mp'):
            a=cv2.imread(str(args.output/case/'baseline/fusion.png'))
            b=cv2.imread(str(args.output/case/'current/fusion.png'))
            row['fusion_max_abs_code_difference']=int(np.max(np.abs(a.astype(np.int16)-b.astype(np.int16))))
            assert row['fusion_max_abs_code_difference']<=1,row
        rows.append(row)
    (args.output/'summary.json').write_text(json.dumps({'baseline_commit':BASELINE,'rows':rows,
        'environment':{'platform':platform.platform(),'python':platform.python_version(),'opencv':cv2.__version__,
                       'numpy':np.__version__},'timing_limit':'single non-isolated run per method, not a universal speed claim'},indent=2))
    print(json.dumps(rows,indent=2))


if __name__=='__main__':main()
