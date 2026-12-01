#!/usr/bin/env python3
"""Additional fixed dense-texture cases and isolated active-rescue24MP runs."""
import argparse,json,resource,subprocess,sys,time
from pathlib import Path
import cv2
import numpy as np
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'apps/engine'))
BASELINE='7e9ddec5d3757d503ad87d7fb994d8792a09e78f'


def core(version):
    from photorecipelab.quality_fusion import focus_fusion
    if version=='current':return focus_fusion
    code=subprocess.check_output(['git','show',BASELINE+':apps/engine/photorecipelab/quality_fusion.py'],text=True,cwd=ROOT)
    scope={'__name__':'photorecipelab._previous_focus','__package__':'photorecipelab'};exec(code,scope);return scope['focus_fusion']


def controls(output):
    fn=core('current');records=[]
    for seed in range(20):
        for sigma in [0,.5]:
            sharp=np.random.default_rng(seed).integers(40,220,(128,192,3),dtype=np.uint8)
            if sigma:sharp=cv2.GaussianBlur(sharp,(0,0),sigma)
            result,winner,_,_=fn([sharp,cv2.GaussianBlur(sharp,(0,0),2)],source_indices=True)
            records.append({'seed':seed,'texture_sigma':sigma,'wrong_source_pixels':int(np.count_nonzero(winner)),
                'mae':float(np.abs(result.astype(float)-sharp).mean())})
    (output/'dense-controls.json').write_text(json.dumps(records,indent=2),encoding='utf8')
    print(json.dumps({'cases':len(records),'maximum_wrong_sources':max(r['wrong_source_pixels'] for r in records)}),flush=True)


def worker(version):
    cv2.setNumThreads(4)
    sharp=np.tile(np.random.default_rng(20261107).integers(40,220,(400,600,3),dtype=np.uint8),(10,10,1))
    images=[sharp,cv2.GaussianBlur(sharp,(0,0),2)];fn=core(version);times=[]
    for _ in range(3):
        start=time.perf_counter();out,winner,_,_=fn(images,source_indices=True);times.append(time.perf_counter()-start)
    return {'version':version,'seconds':times,'median_seconds':float(np.median(times)),
        'process_peak_rss_mib':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/(2**20 if sys.platform=='darwin' else 1024),
        'wrong_source_pixels':int(np.count_nonzero(winner)),'mae':float(np.abs(out.astype(np.int16)-sharp.astype(np.int16)).mean()),
        'scope':'generated tiled24MPx2, dense rescue active; RSS includes inputs/outputs and repeat history, not real photography'}


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',type=Path,required=True);p.add_argument('--dense24',action='store_true')
    p.add_argument('--worker',choices=['previous','current']);args=p.parse_args();args.output.mkdir(parents=True,exist_ok=True)
    if args.worker:print(json.dumps(worker(args.worker)),flush=True)
    elif args.dense24:
        records=[]
        for version in ['previous','current']:
            text=subprocess.check_output([sys.executable,__file__,'--output',str(args.output),'--worker',version],text=True)
            records.append(json.loads(text));print(text,flush=True)
        (args.output/'dense24.json').write_text(json.dumps(records,indent=2),encoding='utf8')
    else:controls(args.output)
