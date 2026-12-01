#!/usr/bin/env python3
"""Install licensed original sequences with the same pipeline as Studio."""
import argparse
from pathlib import Path
import sys
import threading
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'apps'/'engine'))
from photorecipelab.sample_packs import manifest
from photorecipelab.sample_installer import install_pack


def install(pack, output):
    install_pack(pack, output, threading.Event(), lambda **state: None)
    print(pack['id'],len(pack['files']),'original files',pack['original_bytes'],'bytes')


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--pack',default='all')
    parser.add_argument('--method',action='append',help='只下载这些算法的预置示例；可重复使用')
    args=parser.parse_args()
    packs=manifest()['packs']
    selected=packs if args.pack=='all' else [p for p in packs if p['id']==args.pack]
    if args.method:
        from photorecipelab.sample_packs import algorithm_examples
        recipes=algorithm_examples()['items']
        unknown=set(args.method)-{e['method'] for e in recipes}
        if unknown:parser.error('Unknown method: '+', '.join(sorted(unknown)))
        ids={e['pack_id'] for e in recipes if e['method'] in args.method}
        selected=[p for p in selected if p['id'] in ids]
    if not selected:parser.error('Unknown sample pack')
    for pack in selected:install(pack,args.output.resolve())


if __name__=='__main__':main()
