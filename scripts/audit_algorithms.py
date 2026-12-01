#!/usr/bin/env python3
"""Run each licensed real example in a fresh process, preserving originals.

Runtime checks are recorded separately from visual/photographic acceptance.
Outputs, EXIF-bearing images and full error logs remain in --output locally.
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

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'apps'/'engine'))


def worker(args):
    from photorecipelab.sample_packs import algorithm_examples, entry, folder, installed
    from photorecipelab.model_manager import sha256
    from photorecipelab.operations import run_workflow
    from photorecipelab.performance import apply_performance_mode
    example=next(e for e in algorithm_examples()['items'] if e['method']==args.worker)
    pack=entry(example['pack_id'])
    dest=args.output/args.worker;dest.mkdir(parents=True,exist_ok=False)
    report={'method':args.worker,'pack_id':pack['id'],'pack_version':pack['version'],
            'source':pack['source'],'license':pack['license'],'settings':example['settings'],
            'runtime':'NOT TESTED','visual_acceptance':'NOT TESTED'}
    import cv2
    import numpy as np
    report['environment']={'os':platform.platform(),'architecture':platform.machine(),
                           'python':platform.python_version(),'opencv':cv2.__version__,'numpy':np.__version__}
    report['rss_scope']='Python worker only; external Siril/COLMAP child processes are excluded'
    start=time.perf_counter()
    try:
        if not installed(pack):
            raise RuntimeError('样片未安装或收据与固定索引不一致')
        paths=[folder(pack)/name for name in example['files']]
        declared={f['name']:f['sha256'] for f in pack['files']}
        before=[sha256(p) for p in paths]
        if before!=[declared[p.name] for p in paths]:
            raise RuntimeError('输入 SHA-256 与发布索引不符')
        report['device_execution']=apply_performance_mode('balanced')
        result=run_workflow(args.worker,paths,dest,**example['settings'])
        if [sha256(p) for p in paths]!=before:
            raise RuntimeError('原始文件发生变化')
        if any(not (dest/name).is_file() or not (dest/name).stat().st_size for name in result['outputs']):
            raise RuntimeError('输出不存在或为空')
        report.update(runtime='PASS',inputs=len(paths),outputs=result['outputs'],source_hashes=before)
        report['detail']=result['detail']
    except Exception as exc:
        report.update(runtime='FAIL',error=str(exc))
    report['elapsed_seconds']=round(time.perf_counter()-start,3)
    rss=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    report['peak_rss_mb']=round(rss/(1024**2 if sys.platform=='darwin' else 1024),2)
    (dest/'audit.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps({k:report[k] for k in ('method','runtime','elapsed_seconds','peak_rss_mb')}),flush=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',required=True,type=Path)
    parser.add_argument('--sample-root',type=Path)
    parser.add_argument('--method',action='append',help='Repeat to limit workflows; default all 26')
    parser.add_argument('--worker',help=argparse.SUPPRESS)
    args=parser.parse_args();args.output=args.output.resolve();args.output.mkdir(parents=True,exist_ok=True)
    if args.sample_root:os.environ['PRL_SAMPLE_ROOT']=str(args.sample_root.resolve())
    if args.worker:
        worker(args);return
    from photorecipelab.sample_packs import algorithm_examples
    methods=[e['method'] for e in algorithm_examples()['items']]
    if args.method:
        if set(args.method)-set(methods):parser.error('Unknown method')
        methods=args.method
    if any((args.output/m).exists() for m in methods):
        parser.error('Use an empty output directory for the selected methods; existing runs are preserved to avoid stale COLMAP/Siril artifacts')
    for method in methods:
        subprocess.run([sys.executable,str(Path(__file__).resolve()),'--output',str(args.output),'--worker',method],check=True)
    reports=[json.loads((args.output/m/'audit.json').read_text()) for m in methods]
    (args.output/'summary.json').write_text(json.dumps(reports,ensure_ascii=False,indent=2)+'\n')
    if any(r['runtime']!='PASS' for r in reports):
        raise SystemExit(1)


if __name__=='__main__':main()
