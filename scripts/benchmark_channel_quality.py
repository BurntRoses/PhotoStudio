#!/usr/bin/env python3
"""Fixed-displacement RGB registration comparisons and isolated performance."""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import platform
import resource
import subprocess
import sys
import time

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]; sys.path.insert(0, str(ROOT/'apps/engine'))
BASELINE = '3f2e350298b5982b945d1b78b45b57f7b1369a79'


def baseline():
    space = {'__name__': 'photorecipelab._channel_baseline', '__package__': 'photorecipelab'}
    source = subprocess.check_output(['git', 'show', BASELINE+':apps/engine/photorecipelab/channel_quality.py'], cwd=ROOT, text=True)
    exec(compile(source, 'channel-baseline.py', 'exec'), space)
    return space['align_rgb']


def texture(h=384, w=512):
    rng = np.random.default_rng(20261105)
    image = cv2.GaussianBlur(rng.uniform(20, 230, (h, w)).astype(np.float32), (0, 0), 2)
    return np.uint8(30+(image-image.min())/(image.max()-image.min())*180)


def shifted(image, dx, dy):
    return cv2.warpAffine(image, np.float32([[1, 0, dx], [0, 1, dy]]), image.shape[1::-1],
                          borderMode=cv2.BORDER_REFLECT_101)


def cases():
    base = texture(); rows = []
    for name, transforms, variant in [
        ('subpixel', [(3.4, -2.7), (-4.2, 5.65)], 'normal'),
        ('small', [(.35, -.25), (-.65, .4)], 'normal'),
        ('large', [(12.3, -11.4), (-14.1, 9.25)], 'normal'),
        ('inverted', [(3.4, -2.7), (-4.2, 5.65)], 'inverse'),
        ('nonlinear-identity', [(0., 0.), (0., 0.)], 'gamma'),
        ('noise', [(3.4, -2.7), (-4.2, 5.65)], 'noise')]:
        channels = []
        rng = np.random.default_rng(20261105)
        for i, (dx, dy) in enumerate(transforms):
            src = base
            if variant == 'inverse': src = 255-base
            elif variant == 'gamma': src = np.uint8(255*(base.astype(np.float32)/255)**(1.7 if i == 0 else .65))
            src = shifted(src, dx, dy)
            if variant == 'noise': src = np.uint8(np.clip(src.astype(np.float32)+rng.normal(0, 2, src.shape), 0, 255))
            channels.append(src)
        rows.append((name, cv2.merge([channels[0], base, channels[1]]), transforms))
    return rows


def native(image, method):
    channels = cv2.split(image); ref = channels[1].astype(np.float32)
    if method == 'phase-ecc-edges':
        ref = cv2.GaussianBlur(ref, (0, 0), .7)
        ref = cv2.magnitude(cv2.Sobel(ref, -1, 1, 0), cv2.Sobel(ref, -1, 0, 1))
    else: ref -= cv2.GaussianBlur(ref, (0, 0), 2.2)
    output = []
    for channel in [channels[0], channels[2]]:
        mov = channel.astype(np.float32)
        if method == 'phase-ecc-edges':
            mov = cv2.GaussianBlur(mov, (0, 0), .7)
            mov = cv2.magnitude(cv2.Sobel(mov, -1, 1, 0), cv2.Sobel(mov, -1, 0, 1))
        else: mov -= cv2.GaussianBlur(mov, (0, 0), 2.2)
        phase, _ = cv2.phaseCorrelate(ref.copy(), mov.copy(), cv2.createHanningWindow(ref.shape[::-1], cv2.CV_32F))
        if method == 'phase':
            shift = phase
        else:
            matrix = np.eye(2, 3, dtype=np.float32)
            if method in {'phase-ecc', 'phase-ecc-edges'}: matrix[:, 2] = phase
            _, matrix = cv2.findTransformECC(ref, mov, matrix, cv2.MOTION_TRANSLATION,
                (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 50, 1e-5), None, 3)
            shift = matrix[:, 2]
        output.append(list(map(float, shift)))
    return output


def controlled(output):
    from photorecipelab.channel_quality import align_rgb
    old = baseline(); rows = []
    for name, image, truth in cases():
        row = {'case': name, 'truth_blue_red': truth, 'methods': {}}
        for method, function in [('old', old), ('current', align_rgb),
                                  ('opencv-phase-highpass', 'phase'), ('opencv-phase-ecc-highpass', 'phase-ecc'),
                                  ('opencv-phase-ecc-edges', 'phase-ecc-edges'),
                                  ('opencv-ecc-highpass-identity', 'ecc')]:
            start = time.perf_counter()
            try:
                if isinstance(function, str): shifts = native(image, function)
                else:
                    _, _, report = function(image)
                    shifts = [[e['dx'], e['dy']] for e in report['channel_transforms']]
                errors = [float(np.linalg.norm(np.array(s)-t)) for s, t in zip(shifts, truth)]
                value = {'shifts': shifts, 'errors_px': errors, 'within_0_15px': sum(e <= .15 for e in errors)}
            except (ValueError, cv2.error) as exc:
                value = {'failure': str(exc).split('\n')[0], 'within_0_15px': 0}
            value['seconds'] = time.perf_counter()-start
            row['methods'][method] = value
        rows.append(row); print(json.dumps(row), flush=True)
    totals = {key: sum(r['methods'][key]['within_0_15px'] for r in rows) for key in rows[0]['methods']}
    (output/'controlled.json').write_text(json.dumps({'seed': 20261105, 'baseline': BASELINE,
        'cases': rows, 'correct_shifts_out_of_12': totals,
        'truth_scope': 'known synthetic displacements; no real photographic geometric ground truth'}, indent=2), encoding='utf8')
    print(json.dumps(totals), flush=True)


def worker(args):
    from photorecipelab.channel_quality import align_rgb
    from photorecipelab.sample_packs import entry, folder
    from photorecipelab.operations import read_image
    from photorecipelab.performance import apply_performance_mode
    apply_performance_mode('balanced')
    if args.case == '24mp':
        # Generation stays out of the measured interval; image is generated,
        # not a camera photograph. Repeated cells give exact local shifts.
        tile = texture(500, 600)
        base = np.tile(tile, (8, 10))
        image = cv2.merge([shifted(base, 3.4, -2.7), base, shifted(base, -2.2, 1.3)])
        del base
    else:
        pack = entry('prokudin-emir'); image = read_image(folder(pack)/pack['files'][0]['name'], 0)
    fn = baseline() if args.worker == 'old' else align_rgb
    start = time.perf_counter(); _, _, report = fn(image); seconds = time.perf_counter()-start
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/(1024**2 if sys.platform == 'darwin' else 1024)
    print(json.dumps({'case': args.case, 'worker': args.worker, 'seconds': seconds, 'peak_rss_mib': rss,
                      'image_size': list(image.shape[1::-1]), 'report': report}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--worker', choices=['old', 'current'])
    parser.add_argument('--case', choices=['24mp', 'emir'], default='emir')
    args = parser.parse_args(); args.output.mkdir(parents=True, exist_ok=True)
    if args.worker: worker(args); return
    controlled(args.output); rows = []
    for case in ['emir', '24mp']:
        for method in ['old', 'current']:
            value = json.loads(subprocess.check_output([sys.executable, __file__, '--output', str(args.output),
                '--case', case, '--worker', method], text=True, cwd=ROOT))
            rows.append(value); print(json.dumps({k:v for k,v in value.items() if k != 'report'}), flush=True)
    (args.output/'performance.json').write_text(json.dumps({'platform': platform.platform(),
        'python': platform.python_version(), 'opencv': cv2.__version__, 'numpy': np.__version__, 'runs': rows}, indent=2), encoding='utf8')


if __name__ == '__main__': main()
