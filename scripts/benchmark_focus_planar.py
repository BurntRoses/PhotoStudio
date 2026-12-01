#!/usr/bin/env python3
"""Fixed RGB/planar focus differential and optional native focus-stack runs.

Only final small-case images and JSON are kept. Generated24MP stays in memory;
it measures the core, not full-resolution photography or registration.
"""
from __future__ import annotations
import argparse
import gc
import hashlib
import json
from pathlib import Path
import platform
import resource
import subprocess
import sys
import tempfile
import time

import cv2
import numpy as np

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'apps/engine'))
from benchmark_focus_suite import controlled_cases,metrics,split_focus
BASELINE='5f488044b0fa3bb9752089e0b222471528e17ea7'
PACKS=['lily-focus','devcam-shelf','devcam-balcony']
CASES=[name for name,_,_ in controlled_cases()]+['controlled-'+p for p in PACKS]+['real-'+p for p in PACKS]


def digest(array):return hashlib.sha256(memoryview(np.ascontiguousarray(array))).hexdigest()


def load(case):
    for name,truth,images in controlled_cases():
        if name==case:return images,truth,{'kind':'generated analytic/texture scene, seed20261105'}
    if case=='24mp':
        dense=cv2.GaussianBlur(np.random.default_rng(20261107).integers(25,230,(4000,6000,3),dtype=np.uint8),(0,0),.6)
        blurred=cv2.GaussianBlur(dense,(0,0),3);images=[]
        for index in range(5):
            image=blurred.copy();image[:,index*1200:(index+1)*1200]=dense[:,index*1200:(index+1)*1200];images.append(image)
        return images,None,{'kind':'generated24MPx5 complementary texture; not optical ground truth'}
    from photorecipelab.operations import _load_all
    from photorecipelab.sample_packs import entry,folder,installed
    from photorecipelab.model_manager import sha256
    pack_id=case.removeprefix('real-').removeprefix('controlled-')
    pack=entry(pack_id);assert installed(pack)
    paths=[folder(pack)/f['name'] for f in pack['files']]
    expected=[f['sha256'] for f in pack['files']];assert [sha256(p) for p in paths]==expected
    images,geometry=_load_all(paths,1600,'auto',True,True)
    assert [sha256(p) for p in paths]==expected
    provenance={k:pack[k] for k in ['id','version','author','source','license']}
    provenance.update(source_sha256=expected,originals_unchanged=True,geometry=geometry)
    if case.startswith('controlled-'):return split_focus(images[0]),images[0],provenance
    return images,None,provenance


def worker(args):
    from photorecipelab.quality_fusion import focus_fusion
    from photorecipelab.performance import apply_performance_mode
    apply_performance_mode('balanced');fn=focus_fusion
    if args.worker=='baseline':
        scope={'__name__':'photorecipelab._baseline_planar','__package__':'photorecipelab'}
        code=subprocess.check_output(['git','show',BASELINE+':apps/engine/photorecipelab/quality_fusion.py'],cwd=ROOT,text=True)
        exec(compile(code,'fixed-baseline-focus.py','exec'),scope);fn=scope['focus_fusion']
    images,truth,provenance=load(args.case);before=[digest(im) for im in images]
    dest=args.output/args.case/args.worker;dest.mkdir(parents=True,exist_ok=False)
    if args.worker=='external':
        with tempfile.TemporaryDirectory(prefix='photostudio-focus-native-') as folder:
            paths=[]
            for i,image in enumerate(images):
                p=Path(folder)/f'{i:04d}.png';assert cv2.imwrite(str(p),image);paths.append(p)
            started=time.perf_counter()
            run=subprocess.run([str(args.focus_stack),'--no-align','--no-opencl','--threads=4',
                '--output='+str(dest/'result.png'),*map(str,paths)],capture_output=True,timeout=180)
            times=[time.perf_counter()-started];(dest/'native.log').write_bytes(run.stdout+run.stderr);run.check_returncode()
        result=cv2.imread(str(dest/'result.png'));assert result.shape==images[0].shape
        report={};hashes={};scope='native CLI decode+core+write; single run; child RSS only'
        rss=resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    else:
        times=[]
        for index in range(4):
            started=time.perf_counter();result,winner,confidence,report=fn(images,source_indices=True)
            elapsed=time.perf_counter()-started
            if index:times.append(elapsed)
            if index<3:del result,winner,confidence;gc.collect()
        rss=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        scope='warm fusion core median of3; process RSS includes inputs and warmup; no decode/geometry/write timing'
        hashes={'result':digest(result),'source':digest(winner),'confidence':digest(confidence)}
        report={k:v for k,v in report.items() if k!='pyramid_storage'}
        if args.case!='24mp':assert cv2.imwrite(str(dest/'result.png'),result)
        elif args.worker=='baseline':np.save(dest/'result.npy',result)
    assert before==[digest(im) for im in images]
    row={'case':args.case,'method':args.worker,'baseline_commit':BASELINE,'frames':len(images),
         'size':list(images[0].shape[1::-1]),'input_sha256':before,'output_sha256':hashes,'report':report,
         'seconds':times,'median_seconds':float(np.median(times)),
         'peak_rss_mib':rss/(2**20 if sys.platform=='darwin' else 1024),'scope':scope,'provenance':provenance}
    if args.worker=='current':
        baseline=args.output/args.case/'baseline'
        old=np.load(baseline/'result.npy',mmap_mode='r') if args.case=='24mp' else cv2.imread(str(baseline/'result.png'))
        maximum=0;changed=0;total=0
        for y in range(0,result.shape[0],128):
            diff=np.abs(result[y:y+128].astype(np.int16)-old[y:y+128].astype(np.int16))
            maximum=max(maximum,int(diff.max()));changed+=int(np.count_nonzero(diff));total+=int(diff.sum())
        row['difference_from_baseline']={'max_abs_codes':maximum,'changed_channel_values':changed,'mae_codes':total/result.size}
        assert maximum<=1,row['difference_from_baseline']
    if truth is not None:row.update(metrics(result,truth))
    (dest/'summary.json').write_text(json.dumps(row,ensure_ascii=False,indent=2))
    print(json.dumps({k:v for k,v in row.items() if k not in {'provenance','report','input_sha256','output_sha256'}},ensure_ascii=False),flush=True)


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--output',required=True,type=Path)
    parser.add_argument('--worker',choices=['baseline','current','external']);parser.add_argument('--case',default='complementary',choices=CASES+['24mp'])
    parser.add_argument('--focus-stack',type=Path);parser.add_argument('--large',action='store_true')
    args=parser.parse_args();args.output=args.output.resolve()
    if args.focus_stack:args.focus_stack=args.focus_stack.resolve()
    if args.worker:return worker(args)
    rows=[]
    for case in CASES+(['24mp'] if args.large else []):
        pair=[]
        for method in ['baseline','current']+(['external'] if args.focus_stack and case!='24mp' else []):
            command=[sys.executable,__file__,'--output',str(args.output),'--case',case,'--worker',method]
            if args.focus_stack:command+=['--focus-stack',str(args.focus_stack)]
            subprocess.run(command,check=True)
            row=json.loads((args.output/case/method/'summary.json').read_text());pair.append(row);rows.append(row)
        for key in ['input_sha256','report']:assert pair[0][key]==pair[1][key],(case,key)
        for key in ['source','confidence']:assert pair[0]['output_sha256'][key]==pair[1]['output_sha256'][key],(case,key)
        if case=='24mp':(args.output/case/'baseline/result.npy').unlink()
    external=None
    if args.focus_stack:
        run=subprocess.run([str(args.focus_stack),'--version'],capture_output=True,text=True,check=True)
        external={'project':'https://github.com/PetteriAimonen/focus-stack','license':'MIT',
            'version':(run.stdout+run.stderr).splitlines()[:2],'sha256':hashlib.sha256(args.focus_stack.read_bytes()).hexdigest()}
    (args.output/'summary.json').write_text(json.dumps({'baseline_commit':BASELINE,'rows':rows,'external':external,
        'environment':{'platform':platform.platform(),'python':platform.python_version(),'opencv':cv2.__version__,'numpy':np.__version__},
        'new_old_selection_and_confidence_equal':True,'scope':'10 constructed truth cases,3 real stacks,optional generated24MP; not comprehensive optical acceptance'},ensure_ascii=False,indent=2))


if __name__=='__main__':main()
