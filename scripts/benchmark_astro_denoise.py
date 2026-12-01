#!/usr/bin/env python3
"""Fixed-truth noise/signal metrics, fixed-stretch FITS comparison and isolated RSS.

Inputs, EXIF-bearing artifacts and full logs stay in --output outside Git.
Real-sky residuals are descriptive noise/structure proxies, not ground truth.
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
from photorecipelab.astro_denoise import linear_multiscale_denoise
from photorecipelab.astro_background import neutralize_background
from photorecipelab.editing import read_working,linear_to_srgb,LUMA
from photorecipelab.model_manager import sha256
from photorecipelab.tonal_quality import astro_asinh_linear
from photorecipelab.performance import apply_performance_mode


def controlled():
    y,x=np.mgrid[:384,:512].astype(np.float32)
    truth=np.full((384,512,3),.003,np.float32)
    nebula=np.exp(-((x-340)**2/2400+(y-230)**2/1800))[...,None]*np.float32([.0006,.0002,.0004])
    truth+=nebula
    for cx,cy,scale in [(75,80,1.),(180,75,.3),(180,280,.1)]:
        truth+=np.exp(-((x-cx)**2+(y-cy)**2)/4)[...,None]*np.float32([.04,.025,.015])*scale
    source=truth+np.random.default_rng(194).normal(0,.0005,truth.shape).astype(np.float32)
    result,report=linear_multiscale_denoise(source)
    roi=(slice(60,101),slice(55,96))
    sky=(slice(25,70),slice(280,470))
    region=(slice(210,250),slice(320,360))
    return {'seed':194,'shape':list(truth.shape),'noise_sigma':.0005,
            'rmse_before':float(np.sqrt(np.mean((source-truth)**2))),
            'rmse_after':float(np.sqrt(np.mean((result-truth)**2))),
            'sky_sigma_before':np.std(source[sky]-truth[sky],axis=(0,1)).tolist(),
            'sky_sigma_after':np.std(result[sky]-truth[sky],axis=(0,1)).tolist(),
            'bright_star_aperture_delta_rgb':(result[roi]-source[roi]).sum(axis=(0,1)).tolist(),
            'nebula_mean_bias_rgb':(result[region]-truth[region]).mean(axis=(0,1)).tolist(),
            'algorithm':report}


def sky_residual(rgb,mask):
    h,w=mask.shape;y,x=np.mgrid[:h,:w].astype(np.float32)
    coords=np.stack([np.ones_like(x),x/max(w,1),y/max(h,1)],axis=2)
    coeff=np.linalg.lstsq(coords[mask][::8],rgb[mask][::8],rcond=None)[0]
    residual=rgb[mask]-coords[mask]@coeff
    median=np.median(residual,axis=0)
    return (1.4826022185*np.median(np.abs(residual-median),axis=0)).tolist()


def fixed_display(rgb,black,white):
    image=np.maximum(rgb,0).astype(np.float32)
    lum=image@LUMA
    gain=np.divide(np.maximum(lum-black,0)/max(white-black,1e-6),lum,
                   out=np.zeros_like(lum),where=lum>1e-12)
    image*=gain[...,None]
    out,_,_=astro_asinh_linear(image,strength=12,normalization='off')
    return np.uint8(np.clip(linear_to_srgb(out)[...,::-1]*255+.5,0,255))


def worker(args):
    apply_performance_mode('balanced')
    if args.worker=='24mp':
        # Scale test, not a photographic reference. Add noise in stripes to
        # avoid a large float64 RNG temporary dominating peak RSS.
        rgb=np.empty((4000,6000,3),np.float32);rng=np.random.default_rng(91)
        for start in range(0,len(rgb),192):
            rgb[start:start+192]=rng.normal(.003,.0005,rgb[start:start+192].shape)
        rgb[1800:2200,2800:3200]+=.02
        source_hash=None
    else:
        source_hash=sha256(args.source)
        rgb,_=read_working(args.source,0);rgb,_=neutralize_background(rgb)
    start=time.perf_counter();result,report=linear_multiscale_denoise(rgb);elapsed=time.perf_counter()-start
    rss=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/(1024**2 if sys.platform=='darwin' else 1024)
    row={'case':args.worker,'shape':list(rgb.shape),'core_seconds':elapsed,'peak_rss_mib':rss,
         'rss_scope':'isolated process including input/decode/background, one denoise call; excludes later rendering/export',
         'algorithm':report,'source_sha256':source_hash}
    if args.worker=='real':
        h,w=rgb.shape[:2];y0,y1,x0,x1=round(.06*h),round(.2*h),round(.06*w),round(.2*w)
        before=rgb[y0:y1,x0:x1];after=result[y0:y1,x0:x1]
        lum=before@LUMA;valid=np.any(before!=0,axis=2)
        mask=valid & (lum<=np.quantile(lum[valid],.9))
        row.update(background_region=[.06,.06,.2,.2],background_samples=int(mask.sum()),
                   background_residual_mad_before_rgb=sky_residual(before,mask),
                   background_residual_mad_after_rgb=sky_residual(after,mask))
        black,white=np.quantile(np.maximum(rgb,0)@LUMA,[.001,.9998]);row['shared_display_endpoints']=[float(black),float(white)]
        panels=[]
        for label,image in [('Before',rgb),('After',result)]:
            display=fixed_display(image,black,white)
            cv2.imwrite(str(args.output/(label.lower()+'.jpg')),display,[cv2.IMWRITE_JPEG_QUALITY,94])
            size=(720,round(720*h/w));full=cv2.resize(display,size,interpolation=cv2.INTER_AREA)
            crop=display[y0:y0+360,x0:x0+720]
            canvas=np.zeros((size[1]+400,720,3),np.uint8);canvas[40:40+size[1]]=full
            canvas[40+size[1]:40+size[1]+crop.shape[0],:crop.shape[1]]=crop
            cv2.putText(canvas,label+' / identical stretch / native background crop',(12,27),cv2.FONT_HERSHEY_SIMPLEX,.55,(240,240,240),1,cv2.LINE_AA)
            panels.append(canvas)
        cv2.imwrite(str(args.output/'comparison.jpg'),np.hstack(panels),[cv2.IMWRITE_JPEG_QUALITY,95])
        from astropy.io import fits
        fits.writeto(args.output/'denoised.fits',np.moveaxis(result,-1,0),overwrite=True)
        if sha256(args.source)!=source_hash:raise RuntimeError('Original FITS changed')
    (args.output/(args.worker+'.json')).write_text(json.dumps(row,indent=2)+'\n',encoding='utf8')
    print(json.dumps({k:row[k] for k in ['case','core_seconds','peak_rss_mib']}),flush=True)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--source',required=True,type=Path)
    p.add_argument('--output',required=True,type=Path)
    p.add_argument('--large',action='store_true')
    p.add_argument('--worker',choices=['real','24mp'],help=argparse.SUPPRESS)
    args=p.parse_args();args.source=args.source.resolve();args.output=args.output.resolve()
    if args.worker:worker(args);return
    args.output.mkdir(parents=True,exist_ok=False)
    rows=[]
    for case in ['real']+(['24mp'] if args.large else []):
        subprocess.run([sys.executable,str(Path(__file__).resolve()),'--source',str(args.source),
                        '--output',str(args.output),'--worker',case],check=True)
        rows.append(json.loads((args.output/(case+'.json')).read_text()))
    summary={'environment':{'os':platform.platform(),'machine':platform.machine(),
        'python':platform.python_version(),'opencv':cv2.__version__,'numpy':np.__version__},
        'truth':controlled(),'runs':rows,'scope':__doc__}
    (args.output/'summary.json').write_text(json.dumps(summary,indent=2)+'\n',encoding='utf8')


if __name__=='__main__':main()
