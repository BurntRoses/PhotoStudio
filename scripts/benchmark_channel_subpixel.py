#!/usr/bin/env python3
"""Known small RGB translations on generated structure and licensed photographs."""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import platform
import sys
import time

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'apps/engine'))


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def load_baseline(path):
    spec = importlib.util.spec_from_file_location('photorecipelab._frozen_channel_quality', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.align_rgb


def sources():
    from photorecipelab.sample_packs import entry, folder, installed

    rng = np.random.default_rng(773)
    generated = np.zeros((384, 512), np.uint8)
    for _ in range(30):
        x, y = rng.integers([0, 0], [512, 384])
        cv2.circle(generated, (int(x), int(y)), int(rng.integers(10, 60)),
                   int(rng.integers(30, 240)), -1)
    items = [('generated-circles', generated, {'capture': 'generated structure; seed 773'})]
    for pack_id in ('hugin-two-photos', 'lily-focus'):
        pack = entry(pack_id)
        assert installed(pack)
        record = pack['files'][0]
        path = folder(pack) / record['name']
        assert digest(path) == record['sha256']
        image = cv2.imread(str(path))
        h, w = image.shape[:2]
        assert h >= 384 and w >= 512
        top, left = (h - 384) // 2, (w - 512) // 2
        gray = cv2.cvtColor(image[top:top + 384, left:left + 512], cv2.COLOR_BGR2GRAY)
        items.append((pack_id, gray, {
            **{key: pack[key] for key in ('id', 'version', 'author', 'license', 'source')},
            'path': path, 'sha256': record['sha256'], 'native_crop_xywh': [left, top, 512, 384],
        }))
    return items


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline', required=True, type=Path)
    parser.add_argument('--sample-root', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    dest = args.output.resolve()
    dest.mkdir(parents=True, exist_ok=False)
    os.environ['PRL_SAMPLE_ROOT'] = str(args.sample_root.resolve())
    from photorecipelab.channel_quality import align_rgb
    from photorecipelab.performance import apply_performance_mode

    apply_performance_mode('balanced')
    methods = {'baseline': load_baseline(args.baseline), 'current': align_rgb}
    items = sources()
    rows = []
    rng = np.random.default_rng(20261116)
    shifts = [(0., 0.), (.125, -.125), (.25, -.25), (.5, -.5), (1., -1.), (-.5, .25)]
    for name, image, provenance in items:
        for blur in (0., 2., 5., 10.):
            base = cv2.GaussianBlur(image, (0, 0), blur) if blur else image
            for response in ('same', 'gamma', 'inverted'):
                moving = (np.uint8(np.clip(255 * (base.astype(np.float64) / 255)**1.7 + .5, 0, 255))
                          if response == 'gamma' else 255 - base if response == 'inverted' else base)
                for sigma in (0., 1.):
                    for dx, dy in shifts:
                        shifted = cv2.warpAffine(moving, np.float32([[1, 0, dx], [0, 1, dy]]),
                                                base.shape[::-1], borderMode=cv2.BORDER_REFLECT_101)
                        ref = np.uint8(np.clip(base.astype(np.float64) + rng.normal(0, sigma, base.shape) + .5, 0, 255))
                        blue = np.uint8(np.clip(shifted.astype(np.float64) + rng.normal(0, sigma, base.shape) + .5, 0, 255))
                        rgb = cv2.merge([blue, ref, ref])
                        row = {'source': name, 'blur_sigma': blur, 'channel_response': response,
                               'noise_sigma': sigma, 'truth_shift_px': [dx, dy], 'methods': {}}
                        for label, method in methods.items():
                            cv2.setRNGSeed(237)
                            start = time.perf_counter()
                            try:
                                output, _, report = method(rgb)
                                transform = report['channel_transforms'][0]
                                estimate = [transform['dx'], transform['dy']]
                                error = float(np.linalg.norm(np.array(estimate) - [dx, dy]))
                                result = {'accepted': True, 'shift_px': estimate,
                                          'displacement_error_px': error, 'truth_pass': error <= .12,
                                          'identity': transform['method'] == 'identity',
                                          'reference_unchanged': bool(np.array_equal(output[:, :, 1], ref))}
                            except ValueError as exc:
                                result = {'accepted': False, 'truth_pass': False, 'error': str(exc)}
                            result['seconds'] = time.perf_counter() - start
                            row['methods'][label] = result
                        rows.append(row)
        print(json.dumps({'source': name, 'finished_cases': sum(r['source'] == name for r in rows)}), flush=True)
    for _, _, provenance in items:
        if provenance.get('path'):
            assert digest(provenance['path']) == provenance['sha256']
    summary = {}
    for name in methods:
        tested = [row for row in rows if row['truth_shift_px'] != [0., 0.]]
        zero = [row for row in rows if row['truth_shift_px'] == [0., 0.]]
        errors = [row['methods'][name]['displacement_error_px'] for row in rows if row['methods'][name]['accepted']]
        summary[name] = {
            'cases': len(rows), 'truth_pass': sum(row['methods'][name]['truth_pass'] for row in rows),
            'translated_cases': len(tested), 'translated_truth_pass': sum(row['methods'][name]['truth_pass'] for row in tested),
            'zero_shift_cases': len(zero), 'zero_shift_truth_pass': sum(row['methods'][name]['truth_pass'] for row in zero),
            'zero_shift_resampled': sum(row['methods'][name]['accepted'] and not row['methods'][name]['identity'] for row in zero),
            'accepted_displacement_error_mean_px': float(np.mean(errors)),
            'rejected': sum(not row['methods'][name]['accepted'] for row in rows),
        }
    report = {
        'seed': 20261116, 'sources': [{key: str(value) if isinstance(value, Path) else value
                                     for key, value in item[2].items() if key != 'path'} for item in items],
        'environment': {'platform': platform.platform(), 'python': platform.python_version(),
                        'opencv': cv2.__version__, 'numpy': np.__version__},
        'baseline_sha256': digest(args.baseline),
        'current_sha256': digest(ROOT / 'apps/engine/photorecipelab/channel_quality.py'),
        'scope': 'known generated channel translations, response curves and noise; not captured chromatic-aberration truth',
        'pass_threshold_displacement_px': .12, 'summary': summary, 'cases': rows,
    }
    (dest / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps(summary, indent=2), flush=True)


if __name__ == '__main__':
    main()
