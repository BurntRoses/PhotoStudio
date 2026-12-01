#!/usr/bin/env python3
"""On-device acceptance harness: private RAW files never leave this computer.

On a Mac:
  PYTHONPATH=apps/engine python scripts/mac_acceptance.py --input-dir ~/Pictures/NEF-test --strict
Tests real Nikon RAW decode and optional linear stacking when photos are provided.
Results contain basenames, hashes and hardware data, not original photo bytes.
"""
from __future__ import annotations

import argparse
import json
import platform
import sys
import tempfile
from pathlib import Path
from time import perf_counter

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'apps/engine'))
from photorecipelab.performance import device_capabilities
from photorecipelab.precision_product import sha256_file


def run(paths, *, max_edge=0, align='off'):
    paths=[Path(p).expanduser() for p in paths]
    summary={
      'protocol':'PhotoStudio Stage11 real-device RAW acceptance v1',
      'host':device_capabilities(),
      'python':sys.version.split()[0],
      'input_count':len(paths),
      'raw_files_present':len(paths)>=2,
      'result':'NOT_RUN',
      'notes':['The test uses original NEF data only on the local filesystem.',
               'A successful RAW decode does not establish DCP/ICC calibrated colour accuracy.',
               'No Metal GPU path is present. Hardware profile is CPU-only.'],
    }
    try:
        import rawpy
        summary['rawpy_version']=getattr(rawpy,'__version__','unknown')
    except ImportError:
        summary['rawpy_version']=None
    if len(paths)<2:
        summary['result']='SKIPPED_NO_RAW_SEQUENCE'
        return summary
    allowed={'.nef','.nrw','.dng','.cr2','.cr3','.arw','.raf','.rw2'}
    for p in paths:
        if not p.is_file() or p.suffix.lower() not in allowed:
            raise ValueError(f'无法访问 RAW 源文件或扩展名不受支持：{p.name}')
    from photorecipelab.precision import precision_average
    start=perf_counter()
    original_hashes={p.name:sha256_file(p) for p in paths}
    with tempfile.TemporaryDirectory(prefix='photostudio-device-acceptance-') as tmp:
        result=precision_average(paths,Path(tmp)/'output',max_edge=max_edge,
            registration=align,temporal_reject='mad' if len(paths)>=5 else 'off',
            cache_dir=Path(tmp)/'cache')
        manifest=json.loads((Path(tmp)/'output'/'precision_checksums.json').read_text(encoding='utf8'))
        checked={name:sha256_file(Path(tmp)/'output'/name)==digest for name,digest in manifest['sha256'].items()}
        if not all(checked.values()):
            raise RuntimeError('输出文件 SHA-256 校验失败')
        report=result['precision']
        summary.update({'result':'PASS','elapsed_seconds':round(perf_counter()-start,3),
            'algorithm':report['algorithm'],
            'height':report['image_size'][1],'width':report['image_size'][0],
            'temporal_rejection':report['temporal_rejection'],
            'alignment':align,
            'output_sha256':manifest['sha256'],
            'inputs_unchanged':all(sha256_file(p)==digest for p,digest in zip(paths,original_hashes.values())),
            'decode_provenance':report['input_provenance'],
            'warnings':report['warnings']})
    return summary


def main():
    parser=argparse.ArgumentParser(description='PhotoStudio 真实 Mac/Nikon RAW 现场验收（本地计算，不上传图片）')
    parser.add_argument('--input-dir',type=Path,default=None)
    parser.add_argument('--raw',type=Path,nargs='*',default=[])
    parser.add_argument('--max-edge',type=int,default=0)
    parser.add_argument('--align',choices=['off','translation'],default='off')
    parser.add_argument('--strict',action='store_true',help='非 Mac 或缺少 RAW 序列时返回非零退出码')
    parser.add_argument('--report',type=Path,default=Path('PhotoStudio_Mac_Acceptance.json'))
    args=parser.parse_args()
    paths=list(args.raw)
    if args.input_dir:
        paths += sorted([p for p in args.input_dir.expanduser().iterdir() if p.suffix.lower() in {'.nef','.nrw','.dng'}])
    try:
        result=run(paths,max_edge=args.max_edge,align=args.align)
    except Exception as error:
        result={'result':'FAIL','error_type':type(error).__name__,
                'message':str(error),'host':device_capabilities(),'input_count':len(paths)}
    result['real_mac_verified']=platform.system()=='Darwin' and result['result']=='PASS'
    args.report.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps(result,ensure_ascii=False,indent=2))
    if result['result']=='FAIL' or args.strict and not result['real_mac_verified']:
        return 2
    return 0

if __name__=='__main__':
    raise SystemExit(main())
