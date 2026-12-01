#!/usr/bin/env python3
"""Compare fixed pre-upgrade, OpenCV Mertens and current fusion in fresh workers.

Generated reference-pose brackets have known geometry; real NEFs do not have
pixel truth. Source archives, output pixels and full measurements stay local.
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
BASELINE='2c5687788fa41395c7620877b30788db8e0aa4b2'


def controlled(kind):
    y,x=np.mgrid[:240,:360]
    base=60+100*x/359+8*np.sin(y/11)+5*np.cos(x/13)
    base=np.repeat(base[...,None],3,2).astype(np.float32)
    images=[];truth=[];union=np.zeros(base.shape[:2],np.uint8)
    for i,factor in enumerate([.6,1.,1.4]):
        for sequence,position in [(images,i),(truth,1)]:
            data=base.copy();block=np.s_[90:130,30+95*position:70+95*position]
            if kind=='colour':data[block]+=np.float32([80,0,-80*.114/.299])
            else:data[block]=500
            sequence.append(np.uint8(np.clip(data*factor+.5,0,255)))
        union[90:130,30+95*i:70+95*i]=255
    return images,truth,union


def legacy():
    source=subprocess.check_output(['git','show',BASELINE+':apps/engine/photorecipelab/quality_fusion.py'],cwd=ROOT,text=True)
    namespace={'__name__':'photorecipelab._benchmark_legacy','__package__':'photorecipelab'}
    exec(compile(source,'fixed-baseline-quality_fusion.py','exec'),namespace)
    return namespace['exposure_fusion']


def worker(args):
    from photorecipelab.hdr_quality import exposure_fusion
    from photorecipelab.operations import _load_all
    from photorecipelab.performance import apply_performance_mode
    from photorecipelab.sample_packs import entry,folder,installed
    from photorecipelab.model_manager import sha256
    apply_performance_mode('balanced')
    dest=args.output/args.case/args.worker;dest.mkdir(parents=True,exist_ok=False)
    if args.case in {'colour','clipped'}:
        provenance={'kind':'generated brackets','seed':'deterministic analytic scene'}
        images,truth,union=controlled(args.case);geometry=None
        truth=np.uint8(np.clip(cv2.createMergeMertens(1.,1.,1.).process(truth)*255+.5,0,255))
    else:
        pack=entry('empa-market-motion' if args.case=='market' else 'empa-museum')
        assert installed(pack)
        paths=[folder(pack)/f['name'] for f in pack['files']]
        assert [sha256(p) for p in paths]==[f['sha256'] for f in pack['files']]
        provenance={k:pack[k] for k in ['id','version','author','source','license']}
        provenance['source_sha256']=[f['sha256'] for f in pack['files']]
        images,geometry=_load_all(paths,1600,align_mode='auto',auto_crop=True)
        truth=None
    run=legacy() if args.worker=='legacy' else exposure_fusion
    start=time.perf_counter()
    if args.worker=='mertens':
        result=np.uint8(np.clip(cv2.createMergeMertens(1.,1.,1.).process(images)*255+.5,0,255))
        mask=np.zeros(images[0].shape[:2],np.uint8);report={}
    else:result,mask,report=run(images,ghost_threshold=args.threshold)
    seconds=time.perf_counter()-start
    row={'case':args.case,'method':args.worker,'threshold':args.threshold,'seconds':seconds,
        'peak_rss_mib':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/(1024**2 if sys.platform=='darwin' else 1024),
        'scope':'fusion core; peak RSS includes decode, inputs and truth metrics',
        'frames':len(images),'size':list(images[0].shape[1::-1]),'report':report,'geometry':geometry,
        'truth_scope':'reference-pose OpenCV Mertens of generated brackets' if truth is not None else 'no real pixel ground truth',
        'baseline_commit':BASELINE if args.worker=='legacy' else None}
    row['provenance']=provenance
    if truth is not None:
        inside=union>0;outside=cv2.dilate(union,np.ones((17,17),np.uint8))==0
        row.update({'motion_recall':float(np.mean(mask[inside]>0)),
            'static_false_positive':float(np.mean(mask[outside]>0)),
            'moving_roi_rmse_codes':float(np.sqrt(np.mean((result[inside].astype(float)-truth[inside])**2))),
            'static_roi_rmse_codes':float(np.sqrt(np.mean((result[outside].astype(float)-truth[outside])**2)))})
        cv2.imwrite(str(dest/'truth.png'),truth)
    cv2.imwrite(str(dest/'result.png'),result);cv2.imwrite(str(dest/'mask.png'),mask)
    (dest/'result.json').write_text(json.dumps(row,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps({k:v for k,v in row.items() if k not in {'geometry','report'}},ensure_ascii=False))


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--threshold',type=float,default=.10)
    parser.add_argument('--case',choices=['colour','clipped','market','museum'],default='colour')
    parser.add_argument('--worker',choices=['legacy','mertens','current'])
    args=parser.parse_args()
    if args.worker:return worker(args)
    for case in ['colour','clipped','market','museum']:
        for method in ['legacy','mertens','current']:
            subprocess.run([sys.executable,__file__,'--output',str(args.output),'--threshold',str(args.threshold),
                            '--case',case,'--worker',method],check=True)
    (args.output/'environment.json').write_text(json.dumps({'platform':platform.platform(),
        'python':platform.python_version(),'opencv':cv2.__version__,'numpy':np.__version__},indent=2))


if __name__=='__main__':main()
