#!/usr/bin/env python3
"""Licensed-photo controlled warps; optical clean-pair quality is not claimed."""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import resource
import sys
import time

import cv2
import numpy as np

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'apps/engine'))


def psnr(image,truth,mask=None):
    delta=image[8:-8,8:-8].astype(np.float64)-truth[8:-8,8:-8]
    if mask is not None:delta=delta[mask[8:-8,8:-8]]
    return float(10*np.log10(255**2/max(1e-9,float(np.mean(delta*delta)))))


def evaluate(truth,sigma,amplitude,kind='iid'):
    from photorecipelab.burst_registration import refine_pair
    from photorecipelab.denoise_quality import denoise_burst
    h,w=truth.shape[:2];y,x=np.mgrid[:h,:w].astype(np.float32)
    rng=np.random.default_rng(20261107);images=[];oracle=[];truths=[];moving=np.zeros((h,w),bool)
    shared=rng.normal(0,1,(1,w,3)).astype(np.float32) if kind=='fixed_pattern' else None
    if kind=='isoluminant':
        gray=cv2.normalize(cv2.cvtColor(truth,cv2.COLOR_BGR2GRAY),None,90,150,cv2.NORM_MINMAX)
        truth=np.repeat(gray[...,None],3,axis=2)
    for i in range(7):
        clean=truth.copy()
        if kind in {'moving','colour','isoluminant'}:
            region=np.s_[60:100,25+35*i:53+35*i];moving[region]=True
            if kind=='isoluminant':clean[region]=np.uint8(clean[region].astype(np.float32)+[80,0,-80*.114/.299]+.5)
            else:clean[region]=[220,160,40] if kind=='moving' else [220,70,137]
        truths.append(clean)
        dx=(i-3)/3*amplitude*np.sin(y/53)
        clean=cv2.remap(clean,x-dx,y,cv2.INTER_LINEAR,borderMode=cv2.BORDER_REFLECT_101)
        noise=rng.normal(0,1,clean.shape).astype(np.float32)
        if kind=='correlated':
            noise=cv2.GaussianBlur(noise,(5,5),.8);noise/=np.std(noise)
        elif kind=='fixed_pattern':noise=.8*shared+.6*noise
        im=np.uint8(np.clip(clean.astype(np.float32)+noise*sigma+.5,0,255))
        images.append(im);oracle.append(cv2.remap(im,x+dx,y,cv2.INTER_LINEAR,borderMode=cv2.BORDER_REFLECT_101))
    expected=truths[3];mask=np.full((h,w),255,np.uint8);refined=[];valid=[];reports=[]
    start=time.perf_counter()
    for i,im in enumerate(images):
        out,support,report=refine_pair(images[3],im,im,mask,{'transform':[[1,0,0],[0,1,0]],'transform_inverse':False})
        refined.append(out);valid.append(support);reports.append(report)
    seconds=time.perf_counter()-start
    base=denoise_burst(images)[0];output=denoise_burst(refined,valid_masks=valid)[0]
    row={'sigma':sigma,'amplitude_native':amplitude,'kind':kind,'reference_psnr':psnr(images[3],expected),
         'global_only_psnr':psnr(base,expected),'local_psnr':psnr(output,expected),
         'known_field_resampling_psnr':psnr(denoise_burst(oracle)[0],expected),
         'registration_seconds':seconds,'local_reports':reports}
    if moving.any():
        row['moving_psnr_before']=psnr(base,expected,moving)
        row['moving_psnr_after']=psnr(output,expected,moving)
    if sigma==14 and amplitude==3 and kind=='iid':
        row['opencv_nlm_h10_psnr']=psnr(cv2.fastNlMeansDenoisingColoredMulti(images,3,7,None,10,10,7,21),expected)
    return row,images[3],base,output,expected


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--large',action='store_true',help='one generated 24MP pair, not camera truth')
    parser.add_argument('--stress-only',action='store_true',help='only shared fixed-pattern noise and near-isoluminant motion')
    args=parser.parse_args();args.output.mkdir(parents=True,exist_ok=True);cv2.setNumThreads(4)
    if args.large:
        from photorecipelab.burst_registration import refine_pair
        rng=np.random.default_rng(20261107);h,w=4000,6000
        small=rng.integers(30,225,(1000,1500,3),dtype=np.uint8)
        reference=cv2.resize(small,(w,h),interpolation=cv2.INTER_LINEAR);del small
        source=np.roll(reference,2,axis=1);mask=np.full((h,w),255,np.uint8)
        start=time.perf_counter();_,_,report=refine_pair(reference,source,source,mask,
            {'transform':[[1,0,0],[0,1,0]],'transform_inverse':False})
        row={'size':[w,h],'seconds':time.perf_counter()-start,'report':report,
             'peak_process_rss_mib':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/(1024**2 if sys.platform=='darwin' else 1024),
             'scope':'generated 24MP pair, sources/output/support/guides included; excludes decoding/export'}
        (args.output/'large.json').write_text(json.dumps(row,indent=2));print(json.dumps(row));return
    from photorecipelab.sample_packs import entry,folder
    from photorecipelab.operations import read_image
    from photorecipelab.model_manager import sha256
    rows=[]
    for pack_id,box in [('devcam-shelf',(1152,128)),('lily-focus',(192,128)),('hdrplus-tree-burst',(192,768))]:
        pack=entry(pack_id);path=folder(pack)/pack['files'][3]['name'];before=sha256(path)
        photo=read_image(path,1600);x,y=box;truth=photo[y:y+256,x:x+384].copy();del photo
        for sigma in ([] if args.stress_only else [0,5,14]):
            for amplitude in [0,.4,1.2,3]:
                row,*_=evaluate(truth,sigma,amplitude)
                row.update(pack=pack_id,file=path.name,source_sha256=before,license=pack['license'],crop=[x,y,384,256])
                rows.append(row);print(json.dumps({k:v for k,v in row.items() if k!='local_reports'}),flush=True)
        for kind in (['fixed_pattern','isoluminant'] if args.stress_only else ['correlated','moving','colour','fixed_pattern','isoluminant']):
            row,reference,base,output,expected=evaluate(truth,14,3 if kind in {'correlated','fixed_pattern'} else 0,kind)
            row.update(pack=pack_id,source_sha256=before,license=pack['license'],crop=[x,y,384,256]);rows.append(row)
            cv2.imwrite(str(args.output/f'{pack_id}-{kind}.png'),np.hstack([expected,reference,base,output]))
        assert sha256(path)==before
    (args.output/'results.json').write_text(json.dumps({'seed':20261107,'rows':rows,
        'meaning':'8-bit working photographic crops as controlled truth; generated row displacement and added noise, not optical clean pairs',
        'opencv':cv2.__version__,'numpy':np.__version__},indent=2))


if __name__=='__main__':main()
