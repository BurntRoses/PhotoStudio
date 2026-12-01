#!/usr/bin/env python3
"""Measure precision preview conversion in a fresh process with fixed pixels.

PYTHONPATH=apps/engine python scripts/benchmark_precision_preview.py
Run the same command before and after a change; stdout is a shareable JSON summary.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import platform
import resource
from statistics import median
from time import perf_counter

import numpy as np

from photorecipelab.precision import _linear_to_srgb8


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--height', type=int, default=4032)
    parser.add_argument('--width', type=int, default=6032)
    parser.add_argument('--repeats', type=int, default=3)
    args = parser.parse_args()
    if not (1 <= args.height <= 10000 and 1 <= args.width <= 10000
            and args.height * args.width <= 64_000_000 and 1 <= args.repeats <= 100):
        parser.error('使用 1–64MP、每边不超过 10000 px 的图像和 1–100 次重复')
    pixels = np.arange(args.height * args.width * 3, dtype=np.uint16).reshape(
        args.height, args.width, 3)
    times = []
    for _ in range(args.repeats):
        started = perf_counter()
        result = _linear_to_srgb8(pixels)
        times.append(round(perf_counter() - started, 6))
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    # Darwin reports bytes; Linux reports KiB.
    if platform.system() != 'Darwin':
        peak *= 1024
    print(json.dumps({'shape': list(pixels.shape), 'times_seconds': times,
                      'median_seconds': median(times), 'peak_rss_bytes': peak,
                      'image_sha256': hashlib.sha256(result.tobytes()).hexdigest()}, indent=2))


if __name__ == '__main__':
    main()
