#!/usr/bin/env python3
"""Compare legacy gamma gain and sRGB-linear deflicker against photometric truth.

Real twilight has no exposure ground truth: its metrics describe behaviour only.
Each performance worker runs separately. Photographs and full results stay local.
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

import cv2
import numpy as np

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'apps/engine'))


def decode(codes):
    v=np.asarray(codes,np.float64)/255
    return np.where(v<=.04045,v/12.92,((v+.055)/1.055)**2.4)


def encode(values):
    v=np.clip(values,0,1)
    return np.uint8(np.clip(np.where(v<=.0031308,v*12.92,1.055*v**(1/2.4)-.055)*255+.5,0,255))


def rss():
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/(1024**2 if sys.platform=='darwin' else 1024)


def worker(args):
    from photorecipelab.temporal_exposure import measure_luminance,correct_exposure,correction_preview
    from photorecipelab.temporal_math import deflicker_curve
    from photorecipelab.operations import read_image
    from photorecipelab.performance import apply_performance_mode
    from photorecipelab.sample_packs import entry,folder,installed
    from photorecipelab.model_manager import sha256
    apply_performance_mode('balanced')
    mode=args.worker
    colour='srgb' if mode=='legacy' else 'linear'
    dest=args.output/args.case/mode;dest.mkdir(parents=True,exist_ok=False)
    if args.case=='24mp':
        image=np.full((4000,6000,3),[30,80,140],np.uint8)
        start=time.perf_counter()
        if mode=='legacy':
            result=np.uint8(np.clip(image.astype(np.float32)*2**.5+.5,0,255))
        else:result=correct_exposure(image,.5)
        elapsed=time.perf_counter()-start
        row={'scope':'single 24MP generated-frame correction, excludes decode/export; RSS includes source',
             'seconds':elapsed,'peak_rss_mib':rss(),'output_sample_bgr':result[0,0].tolist(),
             'photographic_truth':False}
    else:
        if args.case=='controlled':
            base=np.empty((120,192,3),np.float64)
            for i,col in enumerate([[12,40,90],[30,80,120],[80,40,15],[40,120,70]]):
                base[:,i*48:(i+1)*48]=decode(col)
            trend=np.linspace(0,-.8,41)
            flicker=np.resize(np.float64([.25,-.24,0,.32,-.18,.12,-.26]),41)
            images=[encode(base*2**ev) for ev in trend+flicker]
            paths=[];hashes=[];provenance={'kind':'generated-coloured-sRGB-exposure','photographic_truth':True}
        else:
            pack=entry('eso-twilight');assert installed(pack)
            paths=[folder(pack)/f['name'] for f in pack['files']]
            hashes=[sha256(p) for p in paths]
            assert hashes==[f['sha256'] for f in pack['files']]
            images=None
            provenance={k:pack[k] for k in ('id','version','author','source','license')}
        n=len(paths) if images is None else len(images)
        def frame(i):return read_image(paths[i],1600) if images is None else images[i]
        start=time.perf_counter()
        meters=[measure_luminance(frame(i),colour_space=colour) for i in range(n)]
        ev,report=deflicker_curve([v for v,_ in meters],strength=.85,window=7,max_ev=.5,
                                  reliable=[r['reliable'] for _,r in meters] if colour=='linear' else None)
        output_levels=[];linear_sq=[];code_sq=[];chromatic=[];clipped=[]
        for i in range(n):
            image=frame(i);corrected=correct_exposure(image,float(ev[i]),colour_space=colour)
            linear=decode(corrected);y=linear@np.float64([.0722,.7152,.2126])
            output_levels.append(float(np.log2(max(1e-8,np.median(y)))))
            clipped.append(float(np.mean(np.max(corrected,axis=2)==255)))
            if images is not None:
                truth=base*2**trend[i]
                linear_sq.append(float(np.mean((linear-truth)**2)))
                code_sq.append(float(np.mean((corrected.astype(float)-encode(truth).astype(float))**2)))
                chromatic.append(float(np.mean(np.abs(linear/linear.sum(axis=2,keepdims=True)-truth/truth.sum(axis=2,keepdims=True)))))
        elapsed=time.perf_counter()-start
        row={'seconds':elapsed,'peak_rss_mib':rss(),'frames':n,'report':report,
             'source_hashes':hashes,'provenance':provenance,
             'output_linear_luminance_log2':output_levels,
             'actual_median_abs_temporal_second_difference':float(np.median(np.abs(np.diff(output_levels,n=2)))),
             'output_clipped_pixel_fraction_max':max(clipped),
             'scope':'meter, curve and per-frame correction including sequential decode; excludes video/export; RSS includes truth-metric buffers'}
        if images is not None:
            row.update(linear_rmse=float(np.sqrt(np.mean(linear_sq))),
                       encoded_psnr=float(20*np.log10(255/np.sqrt(np.mean(code_sq)))),
                       linear_chromaticity_mae=float(np.mean(chromatic)),
                       output_trend_slope=float(np.polyfit(np.arange(n),output_levels,1)[0]),
                       truth_trend_slope=float(np.polyfit(np.arange(n),trend,1)[0]))
        indices=sorted({0,n-1,int(np.argmin(ev)),int(np.argmax(ev))})
        preview=correction_preview(indices,(frame(i) for i in indices),ev,
                                   region=(.2,.2,.8,.8),colour_space=colour)
        cv2.imwrite(str(dest/'comparison.jpg'),preview)
        if paths:assert [sha256(p) for p in paths]==hashes
    row.update(case=args.case,mode=mode)
    (dest/'report.json').write_text(json.dumps(row,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    print(json.dumps({k:row[k] for k in ('case','mode','seconds','peak_rss_mib','linear_rmse','encoded_psnr','linear_chromaticity_mae') if k in row}),flush=True)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output',required=True,type=Path)
    p.add_argument('--sample-root',required=True,type=Path)
    p.add_argument('--large',action='store_true')
    p.add_argument('--worker',choices=['legacy','linear'],help=argparse.SUPPRESS)
    p.add_argument('--case',choices=['controlled','twilight','24mp'],help=argparse.SUPPRESS)
    args=p.parse_args();args.output=args.output.resolve()
    os.environ['PRL_SAMPLE_ROOT']=str(args.sample_root.resolve())
    if args.worker:worker(args);return
    args.output.mkdir(parents=True,exist_ok=False)
    rows=[]
    for case in ['controlled','twilight']+(['24mp'] if args.large else []):
        for mode in ['legacy','linear']:
            subprocess.run([sys.executable,str(Path(__file__).resolve()),'--output',str(args.output),
                            '--sample-root',str(args.sample_root),'--case',case,'--worker',mode],check=True)
            rows.append(json.loads((args.output/case/mode/'report.json').read_text(encoding='utf8')))
    summary={'environment':{'os':platform.platform(),'python':platform.python_version(),
                            'opencv':cv2.__version__,'numpy':np.__version__},'runs':rows,'scope':__doc__}
    (args.output/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n',encoding='utf8')


if __name__=='__main__':main()
