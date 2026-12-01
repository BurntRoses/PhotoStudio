#!/usr/bin/env python3
"""Measure CPU multi-view depth on an existing, licensed COLMAP text model.

The model supplies poses; this benchmark does not rerun feature matching/SfM.
All photos, full logs and generated point clouds stay in the chosen local output.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import platform
import sys
import threading
import time
from pathlib import Path

import cv2
import numpy as np
import psutil

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'apps/engine'))


def digest(path):
    with path.open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--model',type=Path,required=True,help='COLMAP text model folder')
    parser.add_argument('--images',type=Path,required=True,help='Exact prepared images used for this model')
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--edge',type=int,default=960)
    parser.add_argument('--provenance',type=Path,help='Optional source/author/license JSON')
    args=parser.parse_args();args.output.mkdir(parents=True,exist_ok=True)
    from photorecipelab.reconstruction_model import read_text_reconstruction
    from photorecipelab.reconstruction_dense import reconstruct_dense,read_dense_cloud
    from photorecipelab.cloud_viewer import write_point_viewer
    from photorecipelab.performance import apply_performance_mode
    apply_performance_mode('balanced')
    model=read_text_reconstruction(args.model)
    sources=[args.model/name for name in ['cameras.txt','images.txt','points3D.txt']]
    for image in model['images'].values():
        path=(args.images/image['name']).resolve()
        if not path.is_relative_to(args.images.resolve()):raise ValueError('Source path leaves the image directory')
        sources.append(path)
    before={str(path):digest(path) for path in sources}
    peak=[0];stop=threading.Event();process=psutil.Process()
    def sample():
        while not stop.is_set():
            peak[0]=max(peak[0],process.memory_info().rss);stop.wait(.02)
    monitor=threading.Thread(target=sample);monitor.start();started=time.perf_counter()
    try:outputs,report=reconstruct_dense(args.model,args.images,args.output,args.edge,print)
    finally:elapsed=time.perf_counter()-started;stop.set();monitor.join()
    if report['status']=='completed':
        records=[{'working_name':image['name'],'filename':image['name']} for image in model['images'].values()]
        write_point_viewer(read_dense_cloud(args.output/'dense_cloud.ply'),args.output/'viewer_dense_3d.html',
            images_txt=args.model/'images.txt',records=records,images_dir=args.images,kind='dense')
        outputs.append('viewer_dense_3d.html')
    after={str(path):digest(path) for path in sources}
    if before!=after:raise RuntimeError('Source model or prepared images changed during the benchmark')
    provenance={}
    if args.provenance:
        raw=json.loads(args.provenance.read_text(encoding='utf8'))
        provenance={key:raw[key] for key in ['id','author','source','license','license_url'] if key in raw}
    measurement={'result':'PASS' if report['status']=='completed' else report['status'].upper(),
        'environment':{'platform':platform.platform(),'python':platform.python_version(),'opencv':cv2.__version__,'numpy':np.__version__},
        'source':provenance,'input_views':len(model['images']),'sparse_input_points':len(model['points']),
        'working_pixels':'8-bit sRGB prepared COLMAP image pixels; calibrated remapping at requested edge',
        'source_files_unchanged':True,'source_sha256':before,'seconds':elapsed,'peak_process_rss_mib':peak[0]/2**20,
        'scope':'CPU dense depth, filtering and fusion only; excludes feature matching/SfM, source hashing and viewer generation',
        'dense_status':report['status'],'accepted_points':report['accepted_points'],
        'outputs':[{'file':name,'bytes':(args.output/name).stat().st_size,'sha256':digest(args.output/name)} for name in outputs]}
    (args.output/'measurement.json').write_text(json.dumps(measurement,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    print(json.dumps({key:value for key,value in measurement.items() if key not in ['outputs','source_sha256']},ensure_ascii=False,indent=2))


if __name__=='__main__':main()
