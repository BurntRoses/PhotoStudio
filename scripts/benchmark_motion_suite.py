#!/usr/bin/env python3
"""Isolated motion-core comparisons on licensed frames and generated 24MP data.

Single core call per worker; includes background estimation, excludes decoding
and output writing. Full images, provenance and timing records stay in --output.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import platform
import resource
import subprocess
import sys
import time
import types

import cv2
import numpy as np

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'apps/engine'))


def worker(args):
    from photorecipelab.model_manager import sha256
    from photorecipelab.performance import apply_performance_mode
    from photorecipelab.sample_packs import entry,folder,installed
    from photorecipelab.scene_quality import motion_trail
    apply_performance_mode('balanced')
    provenance={};options={};paths=[]
    if args.case=='scale-24mp':
        bg=np.random.default_rng(77).integers(55,135,(4000,6000,3),dtype=np.uint8)
        images=[]
        for i in range(5):
            image=bg.copy();image[1500:1900,200+i*1000:800+i*1000]=(30,220,240);images.append(image)
        del bg,image
        provenance={'kind':'generated-scale-test','seed':77,'photographic_truth':False}
    else:
        pack=entry('brisbane-traffic' if args.case=='traffic' else 'brisbane-ferry-continuous')
        if not installed(pack):raise RuntimeError('Install sample pack '+pack['id'])
        paths=[folder(pack)/f['name'] for f in pack['files']]
        hashes=[sha256(p) for p in paths]
        if hashes!=[f['sha256'] for f in pack['files']]:raise RuntimeError('Source hash mismatch')
        images=[cv2.imread(str(p)) for p in paths]
        provenance={k:pack[k] for k in ['id','version','author','source','license','files']}
        if args.case=='ferry':options['region']=(0,.7,1,1)
    if args.worker=='before':
        module=types.ModuleType('photorecipelab._motion_before');module.__package__='photorecipelab'
        exec(compile((args.output/'baseline_scene.py').read_text(encoding='utf8'),'<baseline>','exec'),module.__dict__)
        function=module.motion_trail
    else:
        function=motion_trail
        options['colour_space']='srgb' if args.worker=='after-srgb' else 'linear'
        if args.worker in {'reference','preview'}:
            if args.case=='traffic':
                options.update(reference_frame=16,subject_region=(190/640,395/480,240/640,422/480),region=(0,.58,1,1))
            else:
                options.update(reference_frame=9,subject_region=(342/640,432/480,418/640,466/480),match_confidence=.75)
            options.update(selection='reference',render=args.worker!='preview')
    start=time.perf_counter();result=function(images,**options);elapsed=time.perf_counter()-start
    rss=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/(1024**2 if sys.platform=='darwin' else 1024)
    dest=args.output/args.case/args.worker;dest.mkdir(parents=True)
    if paths and [sha256(p) for p in paths]!=hashes:raise RuntimeError('Original sources changed')
    if args.case!='scale-24mp':
        for name,array in zip(['result','background','mask','count'],result[:4]):
            if array is not None and not cv2.imwrite(str(dest/(name+'.png')),array):raise RuntimeError('Write failed')
    report={'case':args.case,'mode':args.worker,'core_seconds':elapsed,'peak_rss_mib':rss,
            'frames':len(images),'shape':list(images[0].shape),'mask_pixels':int(np.count_nonzero(result[2])),
            'provenance':provenance,'algorithm':result[-1]}
    (dest/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    print(json.dumps({k:report[k] for k in ['case','mode','core_seconds','peak_rss_mib','mask_pixels']}),flush=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',required=True,type=Path)
    parser.add_argument('--sample-root',required=True,type=Path)
    parser.add_argument('--baseline-ref',default='aa1fc97')
    parser.add_argument('--large',action='store_true')
    parser.add_argument('--worker',choices=['before','after-srgb','after-linear','reference','preview'],help=argparse.SUPPRESS)
    parser.add_argument('--case',choices=['traffic','ferry','scale-24mp'],help=argparse.SUPPRESS)
    args=parser.parse_args();args.output=args.output.resolve()
    os.environ['PRL_SAMPLE_ROOT']=str(args.sample_root.resolve())
    if args.worker:worker(args);return
    args.output.mkdir(parents=True,exist_ok=False)
    baseline=subprocess.check_output(['git','show',args.baseline_ref+':apps/engine/photorecipelab/scene_quality.py'],cwd=ROOT)
    (args.output/'baseline_scene.py').write_bytes(baseline)
    rows=[]
    for case in ['traffic','ferry']+(['scale-24mp'] if args.large else []):
        modes=['before','after-linear'] if case=='scale-24mp' else ['before','after-srgb','after-linear','reference','preview']
        for mode in modes:
            subprocess.run([sys.executable,str(Path(__file__).resolve()),'--output',str(args.output),
                '--sample-root',str(args.sample_root),'--worker',mode,'--case',case],check=True)
            row=json.loads((args.output/case/mode/'report.json').read_text(encoding='utf8'));rows.append(row)
        if case!='scale-24mp':
            for name in ['result','background','mask','count']:
                a=cv2.imread(str(args.output/case/'before'/(name+'.png')),cv2.IMREAD_UNCHANGED)
                b=cv2.imread(str(args.output/case/'after-srgb'/(name+'.png')),cv2.IMREAD_UNCHANGED)
                if not np.array_equal(a,b):raise RuntimeError('Legacy output changed: '+case+'/'+name)
    summary={'baseline_ref':args.baseline_ref,'environment':{'os':platform.platform(),'python':platform.python_version(),
        'opencv':cv2.__version__,'numpy':np.__version__},'scope':__doc__,'legacy_equal':True,'results':rows}
    (args.output/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n',encoding='utf8')


if __name__=='__main__':main()
