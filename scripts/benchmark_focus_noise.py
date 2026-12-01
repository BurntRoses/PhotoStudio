#!/usr/bin/env python3
"""Compare focus texture/noise bounds; JSON stdout, no persistent run files.

Optional external comparison uses temporary PNGs removed immediately. The
24MP workers generate arrays only in memory and run serially in new processes.
"""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import resource
import subprocess
import sys
import tempfile
import time
import types
from unittest.mock import patch

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'apps/engine'))
BASELINE = '3cae65629edf38cadbea8dd19117e1bfb2e5fb6c'


def shared_cases():
    """135 known display-code truths; no optical camera calibration claim."""
    h, w = 192, 288
    for seed in [711, 221, 5109]:
        for kind in ['white', 'checker', 'fine']:
            for overlap in [.3, .6, .8]:
                for noise in ['off', 'independent3', 'independent12', 'correlated3', 'one-noisy12']:
                    rng = np.random.default_rng(seed)
                    truth = rng.integers(40, 220, (h, w, 3), dtype=np.uint8)
                    if kind == 'checker':
                        y, x = np.indices((h, w))
                        truth = np.repeat(np.where((x+y) % 2, 60, 190)[..., None], 3, axis=2).astype(np.uint8)
                    elif kind == 'fine':
                        truth = cv2.GaussianBlur(truth, (0, 0), .4)
                    blur = cv2.GaussianBlur(truth, (0, 0), 2)
                    first, second = blur.copy(), blur.copy()
                    left, right = round(w*(.5+overlap/2)), round(w*(.5-overlap/2))
                    first[:, :left], second[:, right:] = truth[:, :left], truth[:, right:]
                    common = rng.normal(0, 3, truth.shape) if noise == 'correlated3' else 0
                    images = []
                    for index, image in enumerate([first, second]):
                        sigma = (3 if noise == 'independent3' else 12
                                 if noise == 'independent12' or noise == 'one-noisy12' and index else 0)
                        images.append(np.uint8(np.clip(image.astype(float)+common+
                            rng.normal(0, sigma, image.shape)+.5, 0, 255)))
                    yield f'{seed}-{kind}-{overlap}-{noise}', truth, images


def periodic_cases(seeds=(682, 5901), shape=(192, 288)):
    """240 clean display-code truths plus spatial/signal-dependent noise.

    The patterns and native-sampling chirp expose phase aliasing, and the
    noise maps challenge a single global white-noise estimate. These are
    stress controls, not camera calibration or real optical ground truth.
    """
    h, w = shape
    y, x = np.indices((h, w))
    noise_modes = ['off', 'independent3', 'independent12', 'left20', 'right20',
                   'rows20', 'spot24', 'photon', 'shared3', 'one-noisy12']
    for seed in seeds:
        for kind in ['checker1', 'checker2', 'checker3', 'sine', 'textile', 'chirp']:
            rng = np.random.default_rng(seed)
            if kind.startswith('checker') or kind == 'textile':
                size = 2 if kind == 'textile' else int(kind[-1])
                value = np.where((x//size+y//size) % 2, 60., 190.)
                if kind == 'textile':
                    value += cv2.GaussianBlur(rng.normal(0, 14, (h, w)), (0, 0), 2)
            elif kind == 'sine':
                value = 125+55*np.sin(2*np.pi*x/4)*np.sin(2*np.pi*y/4)
            else:
                value = 125+60*np.sin(2*np.pi*(x/4+(x/w)**2*3))*np.sin(2*np.pi*y/4)
            truth = np.uint8(np.repeat(np.clip(value+.5, 0, 255)[..., None], 3, axis=2))
            for overlap in [.3, .6]:
                for noise in noise_modes:
                    rng = np.random.default_rng(seed)
                    blur = cv2.GaussianBlur(truth, (0, 0), 2)
                    images = [blur.copy(), blur.copy()]
                    left, right = round(w*(.5+overlap/2)), round(w*(.5-overlap/2))
                    images[0][:, :left], images[1][:, right:] = truth[:, :left], truth[:, right:]
                    common = rng.normal(0, 3, truth.shape) if noise == 'shared3' else 0
                    observed = []
                    for index, image in enumerate(images):
                        sigma = np.zeros((h, w), float)
                        if noise in ['independent3', 'independent12']:
                            sigma[:] = 3 if noise == 'independent3' else 12
                        elif noise == 'one-noisy12' and index:
                            sigma[:] = 12
                        elif noise in ['left20', 'right20', 'rows20', 'spot24']:
                            sigma[:] = 2
                            if noise == 'left20': sigma[:, :w//2] = 20
                            elif noise == 'right20': sigma[:, w//2:] = 20
                            elif noise == 'rows20': sigma[::4] = 20
                            else: sigma[(x-w/2)**2+(y-h/2)**2 < (min(h, w)*40/192)**2] = 24
                        deviation = np.sqrt(image.astype(float)*.5) if noise == 'photon' else sigma[..., None]
                        observed.append(np.uint8(np.clip(image.astype(float)+common+
                            rng.normal(0, 1, image.shape)*deviation+.5, 0, 255)))
                    yield f'{seed}-{kind}-{overlap}-{noise}', truth, observed


def regional_cases():
    """48 additional odd-size fields with boundaries off the estimator grid."""
    h, w = 213, 329
    y, x = np.indices((h, w))
    for seed in [1731, 815]:
        for kind in ['checker1', 'checker2', 'sine', 'chirp']:
            if kind.startswith('checker'):
                size = int(kind[-1])
                signal = np.where((x//size+y//size) % 2, 60., 190.)
            elif kind == 'sine':
                signal = 125+55*np.sin(2*np.pi*x/4)*np.sin(2*np.pi*y/4)
            else:
                signal = 125+60*np.sin(2*np.pi*(x/4+3*(x/w)**2))*np.sin(2*np.pi*y/4)
            truth = np.uint8(np.repeat(np.clip(signal+.5, 0, 255)[..., None], 3, axis=2))
            for geometry in ['diagonal', 'ellipse', 'offset-bands']:
                if geometry == 'diagonal':
                    noisy = x/w+y/h > .93
                elif geometry == 'ellipse':
                    noisy = ((x-.42*w)/(.36*w))**2+((y-.57*h)/(.42*h))**2 < 1
                else:
                    noisy = (x+.31*y+19) % 137 < 61
                sigma = np.where(noisy, 18., 2.)[..., None]
                for overlap in [.25, .55]:
                    images = [cv2.GaussianBlur(truth, (0, 0), 2) for _ in range(2)]
                    left, right = round(w*(.5+overlap/2)), round(w*(.5-overlap/2))
                    images[0][:, :left], images[1][:, right:] = truth[:, :left], truth[:, right:]
                    rng = np.random.default_rng(seed)
                    images = [np.uint8(np.clip(image.astype(float)+rng.normal(0, 1, image.shape)*sigma+.5, 0, 255))
                              for image in images]
                    yield f'{seed}-{kind}-{geometry}-{overlap}', truth, images


def previous(ref):
    scope = {'__name__': 'photorecipelab._focus_noise_baseline', '__package__': 'photorecipelab'}
    code = subprocess.check_output(['git', 'show', ref+':apps/engine/photorecipelab/quality_fusion.py'], cwd=ROOT, text=True)
    exec(compile(code, 'baseline-focus.py', 'exec'), scope)
    dependencies = {}
    # The old core imports these lazily. Freeze historical dependencies too,
    # rather than accidentally evaluating the old entry point with new noise.
    for name in ['focus_noise', 'focus_photometry', 'focus_local_noise']:
        result = subprocess.run(['git', 'show', ref+':apps/engine/photorecipelab/'+name+'.py'],
                                cwd=ROOT, capture_output=True, text=True)
        if result.returncode == 0:
            module = types.ModuleType('photorecipelab.'+name)
            module.__package__ = 'photorecipelab'
            with patch.dict(sys.modules, dependencies):
                exec(compile(result.stdout, 'baseline-'+name+'.py', 'exec'), module.__dict__)
            dependencies[module.__name__] = module
    def run(*args, **kwargs):
        with patch.dict(sys.modules, dependencies):
            return scope['focus_fusion'](*args, **kwargs)
    return run


def digest(image):
    return hashlib.sha256(memoryview(np.ascontiguousarray(image))).hexdigest()


def external(executable, images):
    with tempfile.TemporaryDirectory(prefix='photostudio-focus-comparator-') as folder:
        folder = Path(folder)
        paths = [folder/f'{index:03d}.png' for index in range(len(images))]
        for path, image in zip(paths, images):
            if not cv2.imwrite(str(path), image):
                raise RuntimeError('Could not stage comparator input')
        subprocess.run([str(executable), '--no-align', '--no-opencl', '--threads=4',
            '--output='+str(folder/'output.png'), *map(str, paths)], capture_output=True, check=True, timeout=180)
        image = cv2.imread(str(folder/'output.png'))
        if image is None or image.shape != images[0].shape:
            raise RuntimeError('Comparator changed output dimensions')
        return image


def comparisons(args):
    from photorecipelab.quality_fusion import focus_fusion
    from benchmark_focus_suite import controlled_cases, layered_cases, metrics
    from focus_aperture import aperture_cases
    old = previous(args.baseline_ref)
    rows = []
    groups = [('existing', controlled_cases()), ('existing', layered_cases()),
              ('existing', layered_cases(1117)), ('existing', aperture_cases()), ('shared', shared_cases()),
              ('periodic', periodic_cases()), ('regional', regional_cases())]
    if args.holdout:
        groups.append(('holdout', periodic_cases(seeds=(9341, 71009), shape=(201, 319))))
    for group, cases in groups:
        if group not in args.groups and not (args.holdout and group == 'holdout'):
            continue
        for case in cases:
            name, truth, images = case[:3]
            before, after = old(images, source_indices=True), focus_fusion(images, source_indices=True)
            row = {'group': group, 'case': name, 'before': metrics(before[0], truth),
                   'after': metrics(after[0], truth), 'capped': after[3]['noise_estimation']['capped_frames'],
                   'same_pixels_sources_confidence': all(np.array_equal(a, b) for a, b in zip(before[:3], after[:3])),
                   'local_noise_capped_frames': [i for i, r in enumerate(after[3].get('local_noise_estimation', {}).get('frames', []))
                                                if any(r['capped_cells_bgr'])]}
            if args.external and group in ['shared', 'periodic', 'regional']:
                row['external'] = metrics(external(args.external, images), truth)
            rows.append(row)
    summary = {}
    for group in [*args.groups, *(['holdout'] if args.holdout else [])]:
        selected = [row for row in rows if row['group'] == group]
        summary[group] = {'cases': len(selected), 'identical': sum(r['same_pixels_sources_confidence'] for r in selected)}
        for key in ['mae_8bit', 'ssim_rgb']:
            sign = 1 if key == 'mae_8bit' else -1
            differences = [sign*(r['after'][key]-r['before'][key]) for r in selected]
            summary[group][key] = {'improved': sum(d < 0 for d in differences), 'same': sum(d == 0 for d in differences),
                                  'worse': sum(d > 0 for d in differences)}
    if args.external:
        selected = [r for r in rows if 'external' in r]
        summary['external'] = {'executable_sha256': hashlib.sha256(args.external.read_bytes()).hexdigest()}
        for key in ['mae_8bit', 'ssim_rgb']:
            sign = 1 if key == 'mae_8bit' else -1
            diff = [sign*(r['after'][key]-r['external'][key]) for r in selected]
            summary['external'][key] = {'better': sum(d < 0 for d in diff), 'same': sum(d == 0 for d in diff), 'worse': sum(d > 0 for d in diff)}
    print(json.dumps({'baseline': args.baseline_ref, 'summary': summary, 'rows': rows if args.details else None}), flush=True)


def real_regression(args):
    from photorecipelab.operations import _load_all
    from photorecipelab.sample_packs import entry, folder, installed
    from photorecipelab.model_manager import sha256
    from photorecipelab.quality_fusion import focus_fusion
    old, rows = previous(args.baseline_ref), []
    for id in ['lily-focus', 'devcam-shelf', 'devcam-balcony']:
        pack = entry(id)
        if not installed(pack):
            raise RuntimeError('Install the licensed sample pack or set PRL_SAMPLE_ROOT: '+id)
        paths = [folder(pack)/f['name'] for f in pack['files']]
        hashes = [f['sha256'] for f in pack['files']]
        if [sha256(p) for p in paths] != hashes:
            raise RuntimeError('Original sample SHA mismatch: '+id)
        for reference in [0, len(paths)//2]:
            for crop in [False, True]:
                images, geometry, masks = _load_all(paths, 1600, 'auto', crop, True,
                    reference_index=reference, with_masks=True)
                kwargs = {'reference_index': reference, 'valid_masks': masks, 'source_indices': True}
                before, after = old(images, **kwargs), focus_fusion(images, **kwargs)
                rows.append({'pack': id, 'reference': reference, 'crop': crop,
                    'shape': list(images[0].shape), 'same_pixels_sources_confidence':
                    [np.array_equal(a, b) for a, b in zip(before[:3], after[:3])],
                    'capped_frames': after[3]['noise_estimation']['capped_frames'],
                    'periodic_capped_frames': sorted({r['frame'] for r in after[3]['noise_estimation']['periodic']
                                                    if r['capped_channels_bgr']}),
                    'local_noise_capped_frames': [i for i, r in enumerate(after[3].get('local_noise_estimation', {}).get('frames', []))
                                                if any(r['capped_cells_bgr'])]})
        if [sha256(p) for p in paths] != hashes:
            raise RuntimeError('Original sample changed during processing: '+id)
    print(json.dumps({'baseline': args.baseline_ref, 'scope': 'uint8 BGR, max_edge1600, native sample sizes when smaller; auto alignment; source SHA checked before/after',
                      'rows': rows}), flush=True)


def worker(args):
    from photorecipelab.quality_fusion import focus_fusion
    if args.case in ['dense24', 'smooth24', 'periodic24', 'regional24']:
        block = np.random.default_rng(711).integers(40, 220, (500, 600, 3), dtype=np.uint8)
        if args.case in ['periodic24', 'regional24']:
            y, x = np.indices(block.shape[:2])
            size = 2 if args.case == 'regional24' else 1
            block = np.repeat(np.where((x//size+y//size) % 2, 60, 190)[..., None], 3, axis=2).astype(np.uint8)
        truth = np.tile(block, (8, 10, 1))
        if args.case == 'smooth24':
            truth = cv2.GaussianBlur(truth, (0, 0), .6)
        blur = cv2.GaussianBlur(truth, (0, 0), 2)
        images = [blur.copy(), blur.copy()]
        left, right = (3900, 2100) if args.case in ['periodic24', 'regional24'] else (4800, 1200)
        images[0][:, :left], images[1][:, right:] = truth[:, :left], truth[:, right:]
        kwargs = {}
        del blur, truth
        if args.case == 'regional24':
            rng = np.random.default_rng(711)
            sigma = np.repeat(np.where(np.arange(6000) < 3000, 2., 20.)[None, :, None], 3, axis=2)
            for image in images:
                for y in range(0, image.shape[0], 128):
                    part = image[y:y+128]
                    image[y:y+128] = np.uint8(np.clip(part.astype(float)+rng.normal(0, 1, part.shape)*sigma+.5, 0, 255))
    else:
        from photorecipelab.operations import _load_all
        from photorecipelab.sample_packs import entry, folder, installed
        from photorecipelab.model_manager import sha256
        pack = entry(args.case)
        assert installed(pack)
        paths = [folder(pack)/f['name'] for f in pack['files']]
        hashes = [f['sha256'] for f in pack['files']]
        assert [sha256(p) for p in paths] == hashes
        images, geometry, masks = _load_all(paths, 1600, 'auto', True, True, reference_index=0, with_masks=True)
        assert [sha256(p) for p in paths] == hashes
        kwargs = {'reference_index': 0, 'valid_masks': masks}
    fn = previous(args.baseline_ref) if args.worker == 'baseline' else focus_fusion
    started = time.perf_counter()
    result = fn(images, source_indices=True, **kwargs)
    seconds = time.perf_counter()-started
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/(2**20 if sys.platform == 'darwin' else 1024)
    print(json.dumps({'case': args.case, 'version': args.worker, 'seconds': seconds, 'peak_rss_mib': rss,
        'output_sha256': [digest(image) for image in result[:3]],
        'active_pyramid_sources': result[3]['active_pyramid_sources'],
        'pyramid_storage': result[3]['pyramid_storage'],
        'local_noise_capped_frames': [i for i, r in enumerate(result[3].get('local_noise_estimation', {}).get('frames', []))
                                     if any(r['capped_cells_bgr'])],
        'scope': 'one core call per isolated process; decoded/prepared inputs, no export; RSS includes input preparation history'}), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline-ref', default=BASELINE)
    parser.add_argument('--external', type=Path)
    parser.add_argument('--details', action='store_true')
    parser.add_argument('--groups', nargs='+', choices=['existing', 'shared', 'periodic', 'regional'],
                        default=['existing', 'shared', 'periodic', 'regional'])
    parser.add_argument('--performance', action='store_true')
    parser.add_argument('--real-regression', action='store_true')
    parser.add_argument('--holdout', action='store_true',
                        help='Also compare two held-out seeds at a different, odd native size')
    parser.add_argument('--worker', choices=['baseline', 'current'], help=argparse.SUPPRESS)
    parser.add_argument('--case', choices=['dense24', 'smooth24', 'periodic24', 'regional24', 'lily-focus', 'devcam-shelf', 'devcam-balcony'], default='dense24', help=argparse.SUPPRESS)
    args = parser.parse_args()
    cv2.setNumThreads(4)
    if args.worker:
        return worker(args)
    if args.real_regression:
        return real_regression(args)
    if args.external:
        args.external = args.external.resolve()
    if not args.performance:
        return comparisons(args)
    rows = []
    for case in ['dense24', 'smooth24', 'periodic24', 'regional24', 'lily-focus', 'devcam-shelf', 'devcam-balcony']:
        for repeat in range(3):
            for version in ['baseline', 'current']:
                value = json.loads(subprocess.check_output([sys.executable, str(Path(__file__).resolve()),
                    '--worker', version, '--case', case, '--baseline-ref', args.baseline_ref], text=True))
                value['repeat'] = repeat
                rows.append(value)
    print(json.dumps({'baseline': args.baseline_ref, 'rows': rows}), flush=True)


if __name__ == '__main__':
    main()
