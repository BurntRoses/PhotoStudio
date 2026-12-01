#!/usr/bin/env python3
"""Known affine controls for high-correlation registration; JSON stdout only.

The optional historical source is loaded locally from Git. Native OpenCV ECC
is a geometric comparator, not a separate commercial application or truth.
No input photos, image outputs or persistent benchmark workspace are created.
"""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import subprocess
import sys

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'apps/engine'))
from photorecipelab.advanced import _align_pair
from photorecipelab.operations import _estimate_ecc_motion, _warp_with_mask


def controls(seeds=(711, 1563, 7199), shape=(512, 768)):
    h, w = shape
    y, x = np.indices(shape)
    for seed in seeds:
        for contrast in (4, 8, 16):
            value = (70+110*x/w+20*np.sin(y/130)).astype(np.float32)
            value += cv2.GaussianBlur(np.random.default_rng(seed).normal(0, contrast, shape).astype(np.float32),
                                       (0, 0), 1)
            reference = np.repeat(np.uint8(np.clip(value+.5, 0, 255))[..., None], 3, axis=2)
            for index in range(15):
                xx, yy = w//2-84+index % 5*15, h//2-76+index//5*20
                cv2.line(reference, (xx, yy), (xx+8, yy+10), (50, 110, 155), 1)
            for kind in ('integer', 'subpixel', 'rotation', 'scale', 'skew', 'brightness', 'clip'):
                matrix = np.eye(2, 3, dtype=np.float32)
                if kind == 'integer': matrix[:, 2] = [2, 1]
                elif kind == 'subpixel': matrix[:, 2] = [.5, .4]
                elif kind in ('rotation', 'scale'):
                    matrix = cv2.getRotationMatrix2D((w/2, h/2), .12 if kind == 'rotation' else 0,
                                                     1.003 if kind == 'scale' else 1)
                elif kind == 'skew': matrix[0, 1], matrix[0, 2] = .002, -.002*h/2
                current = cv2.warpAffine(reference, matrix, (w, h), borderMode=cv2.BORDER_REFLECT_101)
                if kind == 'brightness': current = np.uint8(np.clip(current.astype(float)*1.12+3+.5, 0, 255))
                elif kind == 'clip': current = np.uint8(np.clip(current.astype(float)*2.1+.5, 0, 255))
                yield f'{seed}-{contrast}-{h}x{w}-{kind}', kind, reference, current, matrix


def historic(ref):
    scope = {'__name__': 'photorecipelab._registration_baseline', '__package__': 'photorecipelab'}
    source = subprocess.check_output(['git', 'show', ref+':apps/engine/photorecipelab/advanced.py'], cwd=ROOT, text=True)
    exec(compile(source, 'baseline-registration.py', 'exec'), scope)
    return scope['_align_pair']


def native_ecc(reference, current, method):
    matrix = _estimate_ecc_motion(reference, current)
    output, mask = _warp_with_mask(current, matrix, reference.shape[1::-1], inverse=True)
    return output, mask, {'transform': matrix.tolist(), 'transform_inverse': True, 'method': 'OpenCV raw-luminance rigid ECC'}


def evaluate(fn, reference, current, truth):
    output, mask, report = fn(reference, current, 'auto')
    matrix = np.vstack([report['transform'], [0, 0, 1]])
    if not report['transform_inverse']: matrix = np.linalg.inv(matrix)
    h, w = reference.shape[:2]
    points = np.float64([(x, y) for y in (30, h/2, h-31) for x in (30, w/2, w-31)])
    errors = np.linalg.norm(points@(matrix[:2, :2]-truth[:2, :2]).T+matrix[:2, 2]-truth[:2, 2], axis=1)
    region = np.s_[h//2-86:h//2-1, w//2-94:w//2-4]
    return {'method': report['method'], 'mean_point_error_px': float(errors.mean()),
            'max_point_error_px': float(errors.max()),
            'local_mae_display_code': float(np.abs(output[region].astype(float)-reference[region]).mean()),
            'source_bytes_identical': bool(np.array_equal(output, current)),
            'coverage': float(np.count_nonzero(mask)/mask.size)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline-ref', default='d0c07b6')
    parser.add_argument('--holdout', action='store_true')
    parser.add_argument('--details', action='store_true')
    args = parser.parse_args()
    cv2.setNumThreads(4)
    methods = {'baseline': historic(args.baseline_ref), 'current': _align_pair, 'native_ecc': native_ecc}
    groups = [('fixed', controls())]
    if args.holdout:
        groups += [('holdout401', controls((1079,), (401, 603))), ('holdout577', controls((9089,), (577, 863)))]
    rows = []
    for group, cases in groups:
        for name, kind, reference, current, matrix in cases:
            row = {'group': group, 'name': name, 'kind': kind}
            for method, fn in methods.items():
                try: row[method] = evaluate(fn, reference, current, matrix)
                except (ValueError, RuntimeError, cv2.error) as exc: row[method] = {'error': str(exc)}
            rows.append(row)
    summary = {}
    for group, _ in groups:
        summary[group] = {}
        for method in methods:
            selected = [r[method] for r in rows if r['group'] == group]
            valid = [r for r in selected if 'error' not in r]
            summary[group][method] = {'cases': len(selected), 'failures': len(selected)-len(valid),
                'mean_point_error_px': float(np.mean([r['mean_point_error_px'] for r in valid])) if valid else None,
                'max_point_error_px': max((r['max_point_error_px'] for r in valid), default=None)}
    print(json.dumps({'baseline': args.baseline_ref, 'scope': 'deterministic display-code geometry controls; no camera calibration or all-focus optical truth',
                      'summary': summary, 'rows': rows if args.details else None}))


if __name__ == '__main__':
    main()
