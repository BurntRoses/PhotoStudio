#!/usr/bin/env python3
"""Native OpenCV reference versus inspectable panorama composition/cropping.

Each version runs in a fresh process with the same OpenCV RNG seed, decoded
inputs and thread count. Native reference uses the same camera/seam/blender
family; it is not a comparison against commercial panorama software.
"""
from __future__ import annotations
import argparse
import importlib.util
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


def worker(args):
    from photorecipelab.operations import read_image
    from photorecipelab.panorama_geometry import estimate_cameras,compose_panorama
    from photorecipelab.panorama_quality import panorama_preflight,trim_stitcher_border,largest_valid_rectangle
    from photorecipelab.panorama_review import crop_preview
    from photorecipelab.performance import apply_performance_mode
    from photorecipelab.model_manager import sha256
    from photorecipelab.sample_packs import entry,folder,installed
    apply_performance_mode('balanced');cv2.setRNGSeed(772)
    paths=[];hashes=[];provenance={'kind':'generated-scale-test','photographic_truth':False}
    if args.case=='mask-24mp':
        mask=np.zeros((4000,6000),np.uint8)
        mask[50:3950,100:5900]=255;mask[1700:2200,100:190]=0
        start=time.perf_counter();rect=largest_valid_rectangle(mask);elapsed=time.perf_counter()-start
        row={'case':args.case,'mode':args.worker,'core_seconds':elapsed,'rect':rect,
             'valid':bool(mask[rect[1]:rect[1]+rect[3],rect[0]:rect[0]+rect[2]].all()),
             'expected_area':(5900-190)*(3950-50),'area':rect[2]*rect[3]}
    else:
        if args.case=='controlled':
            rng=np.random.default_rng(772)
            mosaic=rng.integers(10,240,(360,1000,3),dtype=np.uint8)
            mosaic[80:280,:180]=0  # Known genuine black photographic content.
            images=[mosaic[:,x:x+520].copy() for x in (0,240,480)]
            provenance={'kind':'generated-overlap','seed':772,'shape':list(mosaic.shape)}
        else:
            pack=entry('prague-pan')
            if not installed(pack):raise RuntimeError('Install prague-pan sample pack')
            paths=[folder(pack)/f['name'] for f in pack['files']]
            hashes=[sha256(p) for p in paths]
            if hashes!=[f['sha256'] for f in pack['files']]:raise RuntimeError('Sample SHA mismatch')
            images=[read_image(p,1600) for p in paths]
            provenance={k:pack[k] for k in ['id','version','author','source','license']}
        start=time.perf_counter()
        preflight=panorama_preflight(images)
        if not preflight['connected']:raise RuntimeError('Disconnected input')
        confidence=.5 if args.case=='controlled' else 1.
        if args.worker=='native':
            stitcher=cv2.Stitcher_create(cv2.Stitcher_PANORAMA);stitcher.setPanoConfidenceThresh(confidence)
            status,image=stitcher.stitch(images)
            if status:raise RuntimeError('Native Stitcher failed '+str(status))
            spec=importlib.util.spec_from_file_location('baseline_quality',args.output/'baseline_quality.py')
            baseline=importlib.util.module_from_spec(spec);spec.loader.exec_module(baseline)
            trimmed,crop=baseline.trim_stitcher_border(image)
            mask=None;geometry={}
        else:
            stitcher,cameras,component,scale=estimate_cameras(images,confidence);del stitcher
            image,mask,geometry=compose_panorama([images[i] for i in component],cameras,scale)
            trimmed,crop=trim_stitcher_border(image,mask)
        elapsed=time.perf_counter()-start
        row={'case':args.case,'mode':args.worker,'core_seconds':elapsed,'shape':list(image.shape),
             'crop':crop,'preflight':preflight,'geometry':geometry}
        # Capture core RSS before output encoding or comparison artifacts.
        row['peak_rss_mib']=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/(1024**2 if sys.platform=='darwin' else 1024)
        dest=args.output/args.case/args.worker;dest.mkdir(parents=True,exist_ok=False)
        cv2.imwrite(str(dest/'full.png'),image);cv2.imwrite(str(dest/'cropped.png'),trimmed)
        if mask is not None:
            cv2.imwrite(str(dest/'mask.png'),mask)
            cv2.imwrite(str(dest/'preview.jpg'),crop_preview(image,mask,crop.get('proposed_rect')))
        if paths and [sha256(p) for p in paths]!=hashes:raise RuntimeError('Sources changed')
    row.setdefault('peak_rss_mib',resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/(1024**2 if sys.platform=='darwin' else 1024))
    row.update(provenance=provenance,source_hashes=hashes,
               scope='one core including preflight/cameras/composition/crop, excludes decode/export; RSS includes decoded inputs')
    dest=args.output/args.case/args.worker;dest.mkdir(parents=True,exist_ok=True)
    (dest/'report.json').write_text(json.dumps(row,indent=2)+'\n',encoding='utf8')
    print(json.dumps({k:row[k] for k in ['case','mode','core_seconds','peak_rss_mib']}),flush=True)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output',required=True,type=Path)
    p.add_argument('--sample-root',required=True,type=Path)
    p.add_argument('--baseline-ref',default='bd293b9')
    p.add_argument('--large',action='store_true')
    p.add_argument('--worker',choices=['native','after'],help=argparse.SUPPRESS)
    p.add_argument('--case',choices=['controlled','prague','mask-24mp'],help=argparse.SUPPRESS)
    args=p.parse_args();args.output=args.output.resolve();os.environ['PRL_SAMPLE_ROOT']=str(args.sample_root.resolve())
    if args.worker:worker(args);return
    args.output.mkdir(parents=True,exist_ok=False)
    baseline=subprocess.check_output(['git','show',args.baseline_ref+':apps/engine/photorecipelab/panorama_quality.py'],cwd=ROOT)
    (args.output/'baseline_quality.py').write_bytes(baseline)
    rows=[];comparisons=[]
    for case in ['controlled','prague']+(['mask-24mp'] if args.large else []):
        for mode in (['after'] if case=='mask-24mp' else ['native','after']):
            subprocess.run([sys.executable,str(Path(__file__).resolve()),'--output',str(args.output),
                '--sample-root',str(args.sample_root),'--worker',mode,'--case',case],check=True)
            rows.append(json.loads((args.output/case/mode/'report.json').read_text()))
        if case=='mask-24mp':continue
        a=cv2.imread(str(args.output/case/'native/full.png'));b=cv2.imread(str(args.output/case/'after/full.png'))
        mask=cv2.imread(str(args.output/case/'after/mask.png'),cv2.IMREAD_GRAYSCALE)
        roi=rows[-1]['crop'].get('proposed_rect');x,y,w,h=roi
        error=np.abs(a.astype(np.float32)-b.astype(np.float32));pixels=error[mask>0]
        comparisons.append({'case':case,'full_shapes_equal':a.shape==b.shape,'valid_pixel_mae':float(pixels.mean()),
            'valid_pixel_psnr':float(20*np.log10(255/max(float(np.sqrt(np.mean(pixels**2))),1e-12))),
            'valid_pixel_fraction_with_difference_gt3':float(np.mean(np.max(pixels,axis=1)>3)),
            'proposed_crop_all_valid':bool(mask[y:y+h,x:x+w].all()),
            'black_valid_pixels_full':int(np.count_nonzero((b.max(axis=2)==0)&(mask>0))),
            'black_pixels_proposed_crop':int(np.count_nonzero(b[y:y+h,x:x+w].max(axis=2)==0))})
        panels=[]
        preview_size=(720,round(720*b.shape[0]/b.shape[1]))
        for mode in ['native','after']:
            path=args.output/case/mode/('full.png' if mode=='native' else 'preview.jpg')
            im=cv2.imread(str(path));im=cv2.resize(im,preview_size,interpolation=cv2.INTER_AREA)
            panel=np.zeros((im.shape[0]+35,720,3),np.uint8);panel[35:]=im
            cv2.putText(panel,mode+' / full panorama; green=proposal, red=invalid',(10,24),cv2.FONT_HERSHEY_SIMPLEX,.48,(230,230,230),1,cv2.LINE_AA)
            panels.append(panel)
        cv2.imwrite(str(args.output/case/'comparison.jpg'),np.hstack(panels))
    summary={'baseline_ref':args.baseline_ref,'environment':{'os':platform.platform(),'python':platform.python_version(),
        'opencv':cv2.__version__,'numpy':np.__version__},'runs':rows,'comparisons':comparisons,'scope':__doc__}
    (args.output/'summary.json').write_text(json.dumps(summary,indent=2)+'\n',encoding='utf8')


if __name__=='__main__':main()
