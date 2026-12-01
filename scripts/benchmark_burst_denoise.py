#!/usr/bin/env python3
"""Known-pose noise benchmarks and licensed real bursts in isolated workers.

OpenCV multi-frame NLM is an external mature-method comparator. Real scene
measurements describe residuals/detail, not clean pixel truth or HDR+ parity.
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
BASELINE='c542a8805556457cd18eb890dd428f1f748f873b'


def controlled(case,n=7,h=256,w=384):
    rng=np.random.default_rng(20261105)
    y,x=np.mgrid[:h,:w]
    base=np.stack([85+35*np.sin(x*.09)+15*np.cos(y*.04),
        100+18*np.cos(x*.05)+0*y,130+20*np.sin(y*.08)+0*x],axis=2).astype(np.float32)
    base[130:140,30:350]=[30,150,210]
    if case=='detail':
        texture=np.float32(18)*((x%2)*2-1)
        base+=texture[...,None]
    images=[];truth=[];motion=np.zeros((h,w),np.uint8)
    for i in range(n):
        clean=base.copy()
        if case in {'motion','colour','two'}:
            region=np.s_[50:90,15+40*i:43+40*i];motion[region]=255
            if case=='colour':clean[region]+=np.float32([80,0,-80*.114/.299])
            else:clean[region]=[215,170,35]
        truth.append(np.uint8(np.clip(clean+.5,0,255)))
        images.append(np.uint8(np.clip(clean+rng.normal(0,14,base.shape)+.5,0,255)))
    return images,truth[n//2],motion


def legacy():
    source=subprocess.check_output(['git','show',BASELINE+':apps/engine/photorecipelab/burst_quality.py'],cwd=ROOT,text=True)
    namespace={'__name__':'photorecipelab._denoise_baseline','__package__':'photorecipelab'}
    exec(compile(source,'fixed-baseline-burst_quality.py','exec'),namespace)
    return namespace['robust_burst_denoise']


def psnr(image,truth,mask=None):
    delta=image.astype(np.float64)-truth
    if mask is not None:delta=delta[mask]
    mse=float(np.mean(delta*delta))
    return 10*np.log10(255**2/max(mse,1e-10))


def worker(args):
    from photorecipelab.denoise_quality import denoise_burst,nlm_burst
    from photorecipelab.operations import _load_all
    from photorecipelab.performance import apply_performance_mode
    from photorecipelab.sample_packs import entry,folder,installed
    from photorecipelab.model_manager import sha256
    apply_performance_mode('balanced')
    dest=args.output/args.case/args.worker;dest.mkdir(parents=True,exist_ok=False)
    geometry=None;truth=None;motion=None
    if args.case in {'static','motion','colour','detail','two','24mp'}:
        n=2 if args.case=='two' else 5 if args.case=='24mp' else 7
        images,truth,motion=controlled(args.case,n=n,h=4000 if args.case=='24mp' else 256,w=6000 if args.case=='24mp' else 384)
        provenance={'kind':'generated display-domain Gaussian sigma14, seed20261105','true_clean_pixels':True}
    else:
        pack=entry('hdrplus-chair-burst' if args.case=='chair' else 'hdrplus-tree-burst');assert installed(pack)
        paths=[folder(pack)/f['name'] for f in pack['files']]
        assert [sha256(p) for p in paths]==[f['sha256'] for f in pack['files']]
        images,geometry=_load_all(paths,1600,align_mode='auto',auto_crop=True)
        provenance={k:pack[k] for k in ['id','version','author','source','license']}
        provenance['sha256']=[f['sha256'] for f in pack['files']]
    n=len(images);reference=n//2
    if args.worker in {'nlm','nlm_tiled'} and args.case in {'chair','tree'}:
        # NLM is expensive; preserve a native 512px center crop for all metrics
        # in this comparator, explicitly distinct from full-core performance.
        h,w=images[0].shape[:2];y=max(0,h//2-256);x=max(0,w//2-256)
        images=[im[y:y+512,x:x+512].copy() for im in images]
        provenance['native_crop_xywh']=[x,y,512,512]
    run=legacy() if args.worker=='legacy' else nlm_burst if args.worker=='nlm_tiled' else denoise_burst
    start=time.perf_counter()
    if args.worker=='nlm':
        window=min(7,n if n%2 else n-1)
        output=cv2.fastNlMeansDenoisingColoredMulti(images,reference,window,None,10,10,7,21)
        rejected=None;support=None;report={'method':'OpenCV coloured temporal NLM','h':10,'hColor':10,
            'template':7,'search':21,'temporal_window':window,'reference_index':reference}
    else:
        result=run(images);output=result[0];rejected=result[1];report=result[-1]
        support=result[2] if args.worker in {'current','nlm_tiled'} else None
    elapsed=time.perf_counter()-start
    row={'case':args.case,'method':args.worker,'frames':n,'size':list(output.shape[1::-1]),
        'seconds':elapsed,'peak_process_rss_mib':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/(1024**2 if sys.platform=='darwin' else 1024),
        'scope':'core time excludes decode/geometry/export; RSS includes all inputs and metric/truth construction',
        'provenance':provenance,'report':report,'geometry':geometry,
        'environment':{'platform':platform.platform(),'python':platform.python_version(),'opencv':cv2.__version__,'numpy':np.__version__}}
    if truth is not None:
        row.update({'psnr_rgb_db':psnr(output,truth),'reference_psnr_rgb_db':psnr(images[reference],truth)})
        if motion.any():
            inside=motion>0;outside=cv2.dilate(motion,np.ones((13,13),np.uint8))==0
            row.update({'motion_psnr_rgb_db':psnr(output,truth,inside),'static_psnr_rgb_db':psnr(output,truth,outside)})
        cv2.imwrite(str(dest/'truth.png'),truth)
    else:
        row['clean_truth_available']=False
    cv2.imwrite(str(dest/'result.png'),output);cv2.imwrite(str(dest/'reference.png'),images[reference])
    if rejected is not None:cv2.imwrite(str(dest/'rejection.png'),rejected)
    if support is not None:cv2.imwrite(str(dest/'support.tiff'),support)
    (dest/'result.json').write_text(json.dumps(row,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps({k:v for k,v in row.items() if k not in {'report','geometry','provenance','environment'}},ensure_ascii=False),flush=True)


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--case',choices=['static','motion','colour','detail','two','24mp','tree','chair'],default='static')
    parser.add_argument('--worker',choices=['legacy','current','nlm','nlm_tiled'])
    args=parser.parse_args()
    if args.worker:return worker(args)
    for case in ['static','motion','colour','detail','two','tree','chair','24mp']:
        for method in (['legacy','current','nlm','nlm_tiled'] if case in {'static','motion','colour','detail'} else
                       ['legacy','current','nlm','nlm_tiled'] if case in {'tree','chair'} else ['legacy','current']):
            subprocess.run([sys.executable,__file__,'--output',str(args.output),'--case',case,'--worker',method],check=True)


if __name__=='__main__':main()
