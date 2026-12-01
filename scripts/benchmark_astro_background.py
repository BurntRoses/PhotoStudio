#!/usr/bin/env python3
"""Known-truth additive sky tests, real FITS renders and optional Siril comparison.

Images/logs belong in PRL_WORKSPACE or an external QA folder, never in Git.
Siril's subsky removes a different pedestal; compare gradient residuals after
removing a spatially constant RGB difference, not a claimed colour truth.
"""
from __future__ import annotations
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import platform
import resource
import subprocess
import sys
import time
import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'apps/engine'))
from photorecipelab.astro_background import neutralize_background, background_preview
from photorecipelab.editing import read_working


def controlled(gradient):
    h,w=256,384
    y,x=np.mgrid[:h,:w].astype(np.float32)
    signal=np.zeros((h,w,3),np.float32)
    rng=np.random.default_rng(234)
    for _ in range(45):
        cx,cy=rng.uniform(10,w-10),rng.uniform(10,h-10)
        colour=rng.uniform(.002,.008,3).astype(np.float32)
        signal+=np.exp(-((x-cx)**2+(y-cy)**2)/3)[...,None]*colour
    signal+=np.exp(-((x-200)**2/500+(y-135)**2/250))[...,None]*np.float32([.001,.0004,.0008])
    base=np.float32([.0007,.0012,.0005])
    background=np.broadcast_to(base,signal.shape).copy()
    if gradient:
        background+=(2*x/(w-1)-1)[...,None]*np.float32([.00015,-.00012,.0001])
        background+=(2*y/(h-1)-1)[...,None]*np.float32([.00008,.0001,-.00005])
    noise=rng.normal(0,.000012,signal.shape).astype(np.float32)
    return signal+background+noise,signal,background


def sha(path):
    h=hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024),b''):h.update(block)
    return h.hexdigest()


def truth_result(output,source,signal,background):
    # Ignore only a spatially constant RGB pedestal, not a spatial gradient.
    residual=output-(source-background)
    residual-=np.median(residual,axis=(0,1))
    sky=signal.max(axis=2)<1e-7
    return {'sky_median_rgb':np.median(output[sky],axis=0).tolist(),
            'sky_channel_spread':float(np.ptp(np.median(output[sky],axis=0))),
            'sky_gradient_mae':float(np.abs(residual[sky]).mean()),
            'sky_gradient_rmse':float(np.sqrt(np.mean(residual[sky]**2))),
            'nebula_residual_mae':float(np.abs(residual[signal.max(axis=2)>.0003]).mean())}


def worker(args):
    from photorecipelab.astronomy import save_linear
    folder=args.output/args.worker;folder.mkdir(exist_ok=True)
    if args.worker=='large':
        rgb=np.empty((4000,6000,3),np.float32);rgb[:]=[.0007,.0012,.0005]
        rgb[1800:2200,2800:3200]+=[.002,.001,.003]
        meta={'working_space':'generated linear RGB; scale case, not optical truth'}
        mode='auto'
    else:
        rgb,meta=read_working(args.source,0)
        mode=args.worker
    if mode=='before':
        spec=importlib.util.spec_from_file_location('photorecipelab._astro_before',args.output/'baseline_astronomy.py')
        module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        start=time.perf_counter();module.save_linear(rgb,folder,'deep_sky',{'source':meta})
        times=[time.perf_counter()-start];scope='one render + FITS/PNG/TIFF/report write; baseline'
    else:
        kwargs={'mode':mode,'region':[.06,.06,.2,.2]}
        neutralize_background(rgb,**kwargs)
        times=[]
        for _ in range(3):
            start=time.perf_counter();corrected,report=neutralize_background(rgb,**kwargs);times.append(time.perf_counter()-start)
        scope='warm background core, decoded/generated RGB beforehand, median of 3; RSS includes inputs'
        if args.worker!='large':
            start=time.perf_counter();save_linear(rgb,folder,'deep_sky',{'source':meta,'background':report},display_rgb=corrected)
            render_seconds=time.perf_counter()-start
            cv2.imwrite(str(folder/'samples.png'),background_preview(rgb,report))
        (folder/'background.json').write_text(json.dumps(report,indent=2),encoding='utf8')
    rss=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/(1024**2 if sys.platform=='darwin' else 1024)
    result={'method':args.worker,'median_seconds':float(np.median(times)),'seconds':times,'peak_rss_mib':rss,'scope':scope}
    result['rss_scope']='whole isolated process: inputs, background repeats, render and output; generated large case has no render'
    if args.worker not in {'before','large'}:result['render_and_write_seconds']=render_seconds
    (folder/'timing.json').write_text(json.dumps(result,indent=2),encoding='utf8')
    print(json.dumps(result),flush=True)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--source',type=Path,required=True,help='Previously calibrated RGB linear FITS (original remains read-only)')
    p.add_argument('--baseline-ref',default='fb40d6a')
    p.add_argument('--siril',type=Path)
    p.add_argument('--large',action='store_true')
    p.add_argument('--worker',choices=['before','off','auto','region','gradient','large'],help=argparse.SUPPRESS)
    args=p.parse_args();args.output=args.output.resolve();args.output.mkdir(parents=True,exist_ok=True)
    cv2.setNumThreads(4)
    if args.worker:worker(args);return
    original_sha=sha(args.source)
    baseline=subprocess.check_output(['git','show',args.baseline_ref+':apps/engine/photorecipelab/astronomy.py'],cwd=ROOT)
    (args.output/'baseline_astronomy.py').write_bytes(baseline)
    methods=['before','off','auto','region','gradient']+(['large'] if args.large else [])
    timings=[]
    for method in methods:
        subprocess.run([sys.executable,str(Path(__file__).resolve()),'--output',str(args.output),'--source',str(args.source),'--worker',method],check=True)
        timings.append(json.loads((args.output/method/'timing.json').read_text()))
    from astropy.io import fits
    controlled_rows=[]
    for name,gradient in [('constant',False),('gradient',True)]:
        source,signal,background=controlled(gradient)
        folder=args.output/('controlled-'+name);folder.mkdir(exist_ok=True)
        fits.writeto(folder/'input.fits',np.moveaxis(source,-1,0),overwrite=True)
        for mode in ['off','auto','gradient']:
            result,report=neutralize_background(source,mode=mode)
            fits.writeto(folder/(mode+'.fits'),np.moveaxis(result,-1,0),overwrite=True)
            controlled_rows.append({'case':name,'method':mode,**truth_result(result,source,signal,background)})
        if args.siril:
            script=folder/'compare.ssf'
            script.write_text('requires 1.4.4\nset32bits\nload input.fits\nsubsky 1 -samples=16 -tolerance=1.0\nsave siril\nclose\n')
            start=time.perf_counter()
            run=subprocess.run([str(args.siril.resolve()),'-d',str(folder),'-s',str(script)],capture_output=True,timeout=120)
            elapsed=time.perf_counter()-start
            (folder/'siril.log').write_bytes(run.stdout+run.stderr);run.check_returncode()
            result,_=read_working(folder/'siril.fit')
            controlled_rows.append({'case':name,'method':'siril-subsky-1','cli_seconds':elapsed,**truth_result(result,source,signal,background)})
    external=None
    if args.siril:
        version=subprocess.run([str(args.siril.resolve()),'--version'],capture_output=True,text=True,check=True)
        external={'project':'https://siril.org/','license':'GPL-3.0-or-later; external unbundled CLI',
                  'version':version.stdout+version.stderr,'sha256':sha(args.siril)}
    assert original_sha==sha(args.source),'Source changed'
    real,_=read_working(args.source)
    h,w=real.shape[:2]
    x,y,x2,y2=round(.06*w),round(.06*h),round(.2*w),round(.2*h)
    valid=np.any(real[y:y2,x:x2]!=0,axis=2)
    references=[]
    for mode in ['off','auto','region','gradient']:
        out,_=neutralize_background(real,mode=mode,region=[.06,.06,.2,.2])
        med=np.median(out[y:y2,x:x2][valid],axis=0)
        references.append({'mode':mode,'reference_roi':[.06,.06,.2,.2],
                           'valid_nonzero_pixels':int(valid.sum()),'median_rgb':med.tolist(),'channel_spread':float(np.ptp(med))})
    summary={'seed':234,'baseline_ref':args.baseline_ref,'baseline_sha256':hashlib.sha256(baseline).hexdigest(),
             'source_sha256':original_sha,'environment':{'python':platform.python_version(),'os':platform.platform(),
             'opencv':cv2.__version__,'numpy':np.__version__,'opencv_threads':4},'external':external,'timings':timings,'controlled':controlled_rows,
             'real_background_reference':references,
             'scope':'2 known additive truth cases, one real source render; scale case generated. No photometric colour truth, extended full-frame nebulosity remains ambiguous.'}
    (args.output/'summary.json').write_text(json.dumps(summary,indent=2),encoding='utf8')
    print(json.dumps(controlled_rows,indent=2))


if __name__=='__main__':main()
