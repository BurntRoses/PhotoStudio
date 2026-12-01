#!/usr/bin/env python3
"""Isolated codec/path I/O comparison; large products stay outside the repo."""
from __future__ import annotations

import argparse
import hashlib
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
sys.path.insert(0, str(ROOT / 'apps/engine'))


def worker(args):
    from photorecipelab import image_io
    cv2.setNumThreads(4)
    dtype = np.uint8 if args.extension == '.png' else np.uint16
    image = np.random.default_rng(20261105).integers(
        0, np.iinfo(dtype).max, (args.height, args.width, 3), dtype=dtype)
    # Native case needs an ASCII path for an honest Windows comparison.
    path = args.output / (args.worker + ('-中文' if args.worker != 'native' else '') + args.extension)
    if args.worker == 'fallback':
        image_io._NATIVE_UNICODE_PATHS = False
    write = cv2.imwrite if args.worker == 'native' else image_io.imwrite
    read = cv2.imread if args.worker == 'native' else image_io.imread
    start = time.perf_counter()
    assert write(str(path), image)
    write_seconds = time.perf_counter() - start
    start = time.perf_counter()
    decoded = read(str(path), cv2.IMREAD_UNCHANGED)
    read_seconds = time.perf_counter() - start
    assert np.array_equal(decoded, image)
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    print(json.dumps({'worker': args.worker, 'extension': args.extension,
        'dtype': str(image.dtype), 'size': [args.width, args.height],
        'write_seconds': write_seconds, 'read_seconds': read_seconds,
        'peak_rss_mib': rss / (1024**2 if sys.platform == 'darwin' else 1024),
        'pixel_sha256': hashlib.sha256(memoryview(decoded)).hexdigest(),
        'file_bytes': path.stat().st_size, 'lossless_pixels': True}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--width', type=int, default=6000)
    parser.add_argument('--height', type=int, default=4000)
    parser.add_argument('--worker', choices=['native', 'auto', 'fallback'])
    parser.add_argument('--extension', choices=['.png', '.tiff'], default='.png')
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    if args.worker:
        worker(args)
        return
    rows = []
    for extension in ('.png', '.tiff'):
        for method in ('native', 'auto', 'fallback'):
            row = json.loads(subprocess.check_output([sys.executable, __file__,
                '--output', str(args.output), '--width', str(args.width),
                '--height', str(args.height), '--extension', extension,
                '--worker', method], text=True, cwd=ROOT))
            rows.append(row)
            print(json.dumps(row), flush=True)
    for start in (0, 3):
        assert len({row['pixel_sha256'] for row in rows[start:start+3]}) == 1
    (args.output / 'image-io.json').write_text(json.dumps({
        'environment': {'platform': platform.platform(), 'python': platform.python_version(),
                        'opencv': cv2.__version__, 'numpy': np.__version__},
        'seed': 20261105, 'results': rows}, indent=2), encoding='utf8')


if __name__ == '__main__':
    main()
