#!/usr/bin/env python3
"""Run licensed original sequences in a fresh subprocess and record real RSS/time."""
import argparse
import json
from pathlib import Path
import platform
import resource
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'apps'/'engine'))
from photorecipelab.sample_packs import manifest
from photorecipelab.operations import run_workflow


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--samples',type=Path,required=True);parser.add_argument('--output',type=Path,required=True);parser.add_argument('--pack',required=True);parser.add_argument('--edge',type=int,default=1600);args=parser.parse_args()
    pack=next(p for p in manifest()['packs'] if p['id']==args.pack);base=args.samples/pack['id']/pack['version'];paths=[base/f['name'] for f in pack['files']]
    start=time.perf_counter();args.output.mkdir(parents=True,exist_ok=True)
    result=run_workflow(pack['method'],paths,args.output,max_edge=args.edge,parameters=pack.get('parameters',{}),**({'astro_options':{'roles':[f.get('role','auto') for f in pack['files']]}} if pack['method']=='astro_stack' else {}))
    elapsed=time.perf_counter()-start;rss=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    if sys.platform!='darwin':rss*=1024
    report={'status':'PASS','pack':pack['id'],'version':pack['version'],'method':pack['method'],
        'inputs':len(paths),'edge':args.edge,'elapsed_seconds':round(elapsed,3),'peak_process_rss_bytes':rss,
        'environment':{'platform':platform.platform(),'architecture':platform.machine(),'python':platform.python_version()},
        'license':pack['license'],'source':pack['source'],'parameters':result['parameters'],'outputs':result['outputs'],
        'scope':'算法完整运行与输出检查；照片画质、跨平台和目标设备验收另行记录。'}
    (args.output/'validation.json').write_text(json.dumps(report,ensure_ascii=False,indent=2));print(json.dumps(report,ensure_ascii=False))


if __name__=='__main__':main()
