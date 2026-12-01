#!/usr/bin/env python3
"""Compare focus cores on controlled truth and three licensed real stacks.

Original sources, intermediate images and complete timings stay outside Git.
The optional MIT focus-stack executable is a separately invoked comparator;
it is not copied into PhotoStudio or required by the application.
"""
from __future__ import annotations
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import platform
import resource
import subprocess
import sys
import time

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'apps/engine'))


def controlled_cases():
    rng = np.random.default_rng(20261105)
    h, w = 256, 384
    truth = cv2.GaussianBlur(rng.integers(25, 230, (h, w, 3), dtype=np.uint8), (0, 0), .6)
    for i in range(12):
        cv2.line(truth, (20, 15+i*18), (365, 30+i*17), (30+i*13, 220-i*11, 50+i*8), 1)
    yield 'complementary', truth, split_focus(truth)
    blur = cv2.GaussianBlur(truth, (0, 0), 3)
    noisy = np.clip(blur.astype(float)+rng.normal(0, 14, blur.shape), 0, 255).astype(np.uint8)
    yield 'noise_bias', truth, [truth, noisy]
    for sigma, name in [(0, 'dense_white_texture'), (.5, 'dense_fine_texture')]:
        dense = np.random.default_rng(20).integers(40, 220, (h, w, 3), dtype=np.uint8)
        if sigma:
            dense = cv2.GaussianBlur(dense, (0, 0), sigma)
        yield name, dense, [dense, cv2.GaussianBlur(dense, (0, 0), 2)]
    yy, xx = np.mgrid[:h, :w]
    colours = np.uint8([[200, 90, 110], [20, 110, 140]])
    colour = colours[(xx//3+yy//3) % 2]
    colour[:5] = 120; colour[-5:] = 120
    yield 'isoluminant', colour, split_focus(colour)
    flat = np.full((h, w, 3), 125, np.uint8)
    noisy = np.clip(flat.astype(float)+rng.normal(0, 12, flat.shape), 0, 255).astype(np.uint8)
    yield 'flat_noise', flat, [flat, noisy]
    background = cv2.GaussianBlur(rng.integers(20, 230, (h, w, 3), dtype=np.uint8), (0, 0), .8)
    mask = np.zeros((h, w), np.float32)
    cv2.ellipse(mask, (w//2, h//2), (8, 95), 25, 0, 360, 1, -1)
    foreground = np.float32([35, 210, 35])
    truth = np.uint8(background*(1-mask[..., None])+foreground*mask[..., None])
    near = np.uint8(cv2.GaussianBlur(background, (0, 0), 3)*(1-mask[..., None])+foreground*mask[..., None])
    halo = cv2.GaussianBlur(mask, (0, 0), 3)[..., None]
    far = np.uint8(background*(1-halo)+foreground*halo)
    yield 'occlusion', truth, [near, far]


def split_focus(truth):
    blur = cv2.GaussianBlur(truth, (0, 0), 3)
    left, right = blur.copy(), blur.copy()
    mid = truth.shape[1]//2
    left[:, :mid], right[:, mid:] = truth[:, :mid], truth[:, mid:]
    return [left, right]


def layered_cases(seed=610):
    """Opaque layers with separately defocused premultiplied colour/coverage.

    Unlike a left/right blur splice, each focus plane changes both structure
    and occlusion around thin foreground objects. This is a reproducible
    Gaussian layer approximation, not aperture ray tracing or optical truth.
    Noise and +/-5% exposure variants deliberately retain real failure modes.
    """
    h, w = 180, 264
    for kind in ['texture', 'flat']:
        for width in [2, 5, 11]:
            for defocus in [1.5, 3., 5.]:
                for noise, gain in [(0, 0), (3, 0), (0, .05)]:
                    rng = np.random.default_rng(seed)
                    if kind == 'texture':
                        background = cv2.GaussianBlur(
                            rng.uniform(15, 240, (h, w, 3)).astype(np.float32), (0, 0), .8)
                    else:
                        yy, xx = np.mgrid[:h, :w]
                        background = np.repeat((180+20*xx/w+10*yy/h)[..., None],
                                               3, axis=2).astype(np.float32)
                    masks = [np.ones((h, w), np.float32),
                             np.zeros((h, w), np.float32), np.zeros((h, w), np.float32)]
                    cv2.line(masks[1], (25, 160), (220, 10), 1, width)
                    cv2.ellipse(masks[2], (135, 80), (width*2, 43), -15, 0, 360, 1, -1)
                    middle = np.full_like(background, (30, 80, 220))
                    front = np.full_like(background, (60, 150, 50))
                    front += cv2.GaussianBlur(rng.normal(0, 18, front.shape).astype(np.float32),
                                              (0, 0), .6)
                    colours = [background, middle, front]

                    def render(sigmas):
                        output = np.zeros_like(background)
                        for mask, colour, sigma in zip(masks, colours, sigmas):
                            alpha = mask if sigma == 0 else cv2.GaussianBlur(mask, (0, 0), sigma)
                            premultiplied = mask[..., None]*colour
                            if sigma:
                                premultiplied = cv2.GaussianBlur(premultiplied, (0, 0), sigma)
                            output = output*(1-alpha[..., None])+premultiplied
                        return output

                    truth = np.uint8(np.clip(render([0, 0, 0])+.5, 0, 255))
                    images = []
                    for focus in range(3):
                        image = render([abs(focus-depth)*defocus for depth in range(3)])
                        image *= 1+gain*(focus-1)
                        if noise:
                            image += rng.normal(0, noise, image.shape)
                        images.append(np.uint8(np.clip(image+.5, 0, 255)))
                    name = f'layered-{kind}-w{width}-d{defocus:g}-n{noise}-g{gain:g}'
                    yield name, truth, images


def metrics(output, truth, boundary=None):
    a, b = output.astype(np.float64), truth.astype(np.float64)
    mse = float(np.mean((a-b)**2))
    blur = lambda image: cv2.GaussianBlur(image, (11, 11), 1.5)
    am, bm = blur(a), blur(b)
    va, vb, cov = blur(a*a)-am*am, blur(b*b)-bm*bm, blur(a*b)-am*bm
    ssim = ((2*am*bm+6.5025)*(2*cov+58.5225))/((am*am+bm*bm+6.5025)*(va+vb+58.5225))
    result = {'psnr_db': float(10*np.log10(255**2/mse)) if mse else None,
            'exact': mse == 0, 'mae_8bit': float(np.mean(np.abs(a-b))), 'ssim_rgb': float(ssim.mean())}
    if boundary is not None:
        selected = boundary > 0
        if selected.shape != output.shape[:2] or not selected.any():
            raise RuntimeError('Boundary mask must select native output pixels')
        delta = (a-b)[selected]
        result.update(boundary_pixels=int(selected.sum()), boundary_mae_8bit=float(np.abs(delta).mean()),
                      boundary_mse_8bit=float(np.square(delta).mean()))
    return result


def write_image(path, image):
    if not cv2.imwrite(str(path), image): raise RuntimeError('Could not write '+path.name)


def worker(args):
    folder = args.output.resolve()/args.case
    paths = sorted(folder.glob('source-*.png'))
    images = [cv2.imread(str(p)) for p in paths]
    if args.worker == 'external':
        command = [str(args.focus_stack.resolve()), '--no-align', '--no-opencl', '--threads=4',
                   '--output='+str(folder/'external.png'), *map(str, paths)]
        start = time.perf_counter()
        run = subprocess.run(command, capture_output=True, timeout=180)
        (folder/'external.log').write_bytes(run.stdout+run.stderr)
        run.check_returncode()
        elapsed = [time.perf_counter()-start]
        rss = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
        scope = 'native CLI: decode + core + write; one run, default denoise/consistency'
    else:
        if args.worker == 'before':
            # Focus cores import this component lazily. Bind the historical
            # version in this isolated worker, rather than measuring new
            # photometry under an old fusion entry point.
            photometry_path = args.output/'baseline_photometry.py'
            if photometry_path.is_file():
                spec = importlib.util.spec_from_file_location('photorecipelab.focus_photometry', photometry_path)
                photometry = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(photometry)
                sys.modules[spec.name] = photometry
            spec = importlib.util.spec_from_file_location('photorecipelab._focus_before', args.output/'baseline_fusion.py')
            module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
            fusion = module.focus_fusion
        else:
            from photorecipelab.quality_fusion import focus_fusion as fusion
        # Warm up, then record three core timings in an isolated process.
        fusion(images)
        elapsed = []
        for _ in range(3):
            start = time.perf_counter(); output, source, confidence, report = fusion(images)
            elapsed.append(time.perf_counter()-start)
        write_image(folder/(args.worker+'.png'), output)
        write_image(folder/(args.worker+'-map.png'), source)
        write_image(folder/(args.worker+'-confidence.png'), confidence)
        (folder/(args.worker+'-report.json')).write_text(json.dumps(report, indent=2), encoding='utf8')
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        scope = 'warm core: inputs decoded beforehand; median of three; process RSS includes inputs'
    output = cv2.imread(str(folder/(args.worker+'.png')))
    if output.shape != images[0].shape: raise RuntimeError('Comparator changed dimensions')
    result = {'seconds': elapsed, 'median_seconds': float(np.median(elapsed)),
              'peak_rss_mib': rss/(1024**2 if sys.platform == 'darwin' else 1024), 'scope': scope}
    truth_path = folder/'truth.png'
    if truth_path.exists():
        boundary_path = folder/'boundary-mask.png'
        boundary = cv2.imread(str(boundary_path), cv2.IMREAD_GRAYSCALE) if boundary_path.exists() else None
        result.update(metrics(output, cv2.imread(str(truth_path)), boundary))
    (folder/(args.worker+'.json')).write_text(json.dumps(result, indent=2), encoding='utf8')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--sample-root', type=Path, required=True)
    p.add_argument('--baseline-ref', default='b8db2a8')
    p.add_argument('--focus-stack', type=Path)
    p.add_argument('--large', action='store_true', help='Also measure a generated 24MP x 5 scale case (not an optical truth benchmark)')
    p.add_argument('--layered', action='store_true', help='Add 54 Gaussian layer/occlusion/noise/exposure truth cases')
    p.add_argument('--layered-seed', type=int, default=610, help='Repeat the same layer generator with another fixed seed')
    p.add_argument('--aperture', action='store_true', help='Add 54 finite-aperture cases with per-ray occlusion and boundary errors')
    p.add_argument('--aperture-seed', type=int, default=20261107)
    p.add_argument('--worker', choices=['before', 'after', 'external'], help=argparse.SUPPRESS)
    p.add_argument('--case', help=argparse.SUPPRESS)
    args = p.parse_args(); args.output = args.output.resolve(); args.output.mkdir(parents=True, exist_ok=True)
    cv2.setNumThreads(4)
    if args.worker: worker(args); return
    os.environ['PRL_SAMPLE_ROOT'] = str(args.sample_root.resolve())
    from photorecipelab.sample_packs import entry, folder, installed
    from photorecipelab.model_manager import sha256
    from photorecipelab.operations import _load_all
    baseline = subprocess.check_output(['git', 'show', args.baseline_ref+':apps/engine/photorecipelab/quality_fusion.py'], cwd=ROOT)
    (args.output/'baseline_fusion.py').write_bytes(baseline)
    photometry = subprocess.run(['git', 'show', args.baseline_ref+':apps/engine/photorecipelab/focus_photometry.py'],
                               cwd=ROOT, capture_output=True)
    photometry_path = args.output/'baseline_photometry.py'
    if photometry.returncode == 0:
        photometry_path.write_bytes(photometry.stdout)
    else:
        photometry_path.unlink(missing_ok=True)
    cases, provenance = [], []
    def prepare(name, truth, images, labels=None):
        dest = args.output/name; dest.mkdir(parents=True, exist_ok=True)
        if truth is not None: write_image(dest/'truth.png', truth)
        if labels is not None:
            from focus_aperture import boundary_mask
            write_image(dest/'visible-depth-labels.png', labels)
            write_image(dest/'boundary-mask.png', boundary_mask(labels))
        for i, image in enumerate(images): write_image(dest/f'source-{i:03}.png', image)
        cases.append(name)
    for name, truth, images in controlled_cases(): prepare(name, truth, images)
    if args.layered:
        for name, truth, images in layered_cases(args.layered_seed): prepare(name, truth, images)
    if args.aperture:
        from focus_aperture import aperture_cases
        for name, truth, images, labels in aperture_cases(args.aperture_seed): prepare(name, truth, images, labels)
    for pack_id in ['lily-focus', 'devcam-shelf', 'devcam-balcony']:
        pack = entry(pack_id)
        if not installed(pack): raise RuntimeError('Install licensed sample pack: '+pack_id)
        paths = [folder(pack)/f['name'] for f in pack['files']]
        for path, item in zip(paths, pack['files']):
            if sha256(path) != item['sha256']: raise RuntimeError('Source checksum mismatch')
        images, geometry = _load_all(paths, 1600, 'auto', True, True)
        prepare('real-'+pack_id, None, images)
        # An original photograph supplies real colour/texture ground truth for
        # complementary synthetic defocus. It is not an optical depth truth.
        prepare('controlled-'+pack_id, images[0], split_focus(images[0]))
        provenance.append({'pack': pack_id, 'version': pack['version'], 'source': pack['source'],
                           'license': pack['license'], 'files': pack['files'], 'geometry': geometry,
                           'decoder': 'display-referred uint8 BGR, max_edge=1600', 'shape': list(images[0].shape)})
        for path, item in zip(paths, pack['files']):
            if sha256(path) != item['sha256']: raise RuntimeError('Original source changed')
    del images
    if args.large:
        dense = cv2.GaussianBlur(np.random.default_rng(20261105).integers(25, 230, (4000, 6000, 3), dtype=np.uint8),
                                 (0, 0), .6)
        blurred = cv2.GaussianBlur(dense, (0, 0), 3)
        images = []
        for i in range(5):
            image = blurred.copy()
            image[:, i*1200:(i+1)*1200] = dense[:, i*1200:(i+1)*1200]
            images.append(image)
        prepare('scale-24mp-x5', None, images)
        del dense, blurred, images, image
    versions = ['before', 'after']+(['external'] if args.focus_stack else [])
    rows = []
    for case in cases:
        for version in versions:
            command = [sys.executable, str(Path(__file__).resolve()), '--output', str(args.output),
                       '--sample-root', str(args.sample_root), '--worker', version, '--case', case]
            if args.focus_stack: command += ['--focus-stack', str(args.focus_stack)]
            subprocess.run(command, check=True)
            row = json.loads((args.output/case/(version+'.json')).read_text(encoding='utf8'))
            rows.append({'case': case, 'method': version, **row})
            print(case, version, json.dumps(row), flush=True)
    external = None
    if args.focus_stack:
        version_run = subprocess.run([str(args.focus_stack), '--version'], capture_output=True, text=True, check=True)
        version = (version_run.stdout+version_run.stderr).splitlines()[:2]
        external = {'project': 'https://github.com/PetteriAimonen/focus-stack', 'license': 'MIT',
                    'version': version, 'sha256': sha256(args.focus_stack),
                    'alignment': 'disabled; all three methods receive identical registered pixels'}
    report = {'seed': 20261105, 'baseline_ref': args.baseline_ref,
              'baseline_sha256': hashlib.sha256(baseline).hexdigest(),
              'baseline_photometry_sha256': hashlib.sha256(photometry.stdout).hexdigest() if photometry.returncode == 0 else None,
              'scope': '10 base truth cases and 3 real stacks; optional 54 Gaussian layer and 54 finite-aperture cases and generated 24MP scale case; not comprehensive market parity',
              'layered_model': {'enabled': args.layered, 'seed': args.layered_seed,
                                'interpretation': 'premultiplied Gaussian opaque layers, not complete aperture physics'},
              'aperture_model': {'enabled': args.aperture, 'seed': args.aperture_seed, 'rays': 128,
                                'inverse_depths': [-1, 0, 1], 'boundary_band_radius_pixels': 5,
                                'interpretation': 'shared disk quadrature; per-ray opaque visibility and averaging in linear sRGB then display encoding; dimensionless paraxial shifts; noise/gain in display bytes; no diffraction, aberrations or calibrated sensor'},
              'environment': {'python': platform.python_version(), 'os': platform.platform(),
                              'opencv': cv2.__version__, 'numpy': np.__version__, 'opencv_threads': 4},
              'provenance': provenance, 'external': external, 'results': rows}
    (args.output/'summary.json').write_text(json.dumps(report, indent=2), encoding='utf8')


if __name__ == '__main__': main()
