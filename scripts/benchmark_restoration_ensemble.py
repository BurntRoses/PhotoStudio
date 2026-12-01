#!/usr/bin/env python3
"""Pinned real RSBlur pairs: single and optional two-pass Restormer inference.

The six cases are the first pair in the first six distinct scenes of the pinned
official test list. References are used only for the fixed scoring geometry and
metrics; inference receives only each blurred photograph.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import platform
import resource
import subprocess
import sys
import threading
import time
import zipfile

import cv2
import numpy as np
import psutil

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'apps/engine'))
PAIRS = [
    ('0001/000022', '336e2a64a1a911244264a437bae13c39dbdbbdbe83334c7f65fee9d8cd4d55fa', 'cc807d189996a9173b2017d1939c4e4a9ee6a3b3aedfdcb45bd183ed1255fd72'),
    ('0019/003082', 'd704d54b216ec08686d4bb870b785f6d2e7c6a97aaaad89326f17ef2c5bc33e7', 'bf9187a0edeb8c90bf7895ce0bde0c8d0af6508252d7a9c346e0acb187f12393'),
    ('0017/000462', '612a77a5196c925485456acb24d4270dcddec8ae6b7058e50f96b014b78116e3', '7665c5833c8944cbc7ab60ff2d7a5794641dcf61293f10d1686173f2a2e2075a'),
    ('0010/000742', 'e30c4b54262ffaa1c2ebe21194a2d4aef644f26ba98931dcb34b77cf4463861f', '8939e596eb484242573368ec3c488fa05a617a693ead0dd18534d286705b0635'),
    ('0016/000862', 'a4fc581db889a8fff9d3963a711a67c0fbad25bce941020082b480bd26729aad', 'daa3f1953b4ba2a8510c3010b5d70ba7eb503c15560779f091236ed86fb1bfb4'),
    ('0018/001482', '035556e7597e2430fdfaa1b792592995ea976be368782e562452c96dbd9cba82', 'd20c33c154fbc7d45f5f06915c787254a5a46327a2a4fe41e7940c51c76b6540'),
]


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def reference_paths(root, case):
    row = next(row for row in PAIRS if row[0] == case)
    paths = [root / (case.replace('/', '-') + '-' + kind + '.png') for kind in ('sharp', 'blur')]
    assert [digest(path) for path in paths] == list(row[1:])
    return paths


def acquire_references(root, cases):
    """Fetch only missing fixed members, using the existing pinned ZIP reader."""
    from photorecipelab.sample_archive import RemoteZip
    from photorecipelab.sample_packs import entry
    root.mkdir(parents=True, exist_ok=True)
    missing = []
    for case, sharp, blur in PAIRS:
        if case not in cases:
            continue
        for kind, part, checksum in (('sharp', 'gt/gt_sharp.png', sharp),
                                     ('blur', 'real_blur/real_blur.png', blur)):
            path = root / (case.replace('/', '-') + '-' + kind + '.png')
            if not path.is_file() or digest(path) != checksum:
                missing.append(('RSBlur/' + case + '/' + part, path, checksum))
    if not missing:
        return
    archive = entry('rsblur-camera-shake')['source_archive']
    with RemoteZip(archive['url'], archive['bytes'], root.parent / 'rsblur-ranges') as stream, zipfile.ZipFile(stream) as zipped:
        for member, path, checksum in missing:
            data = zipped.read(member)
            if hashlib.sha256(data).hexdigest() != checksum:
                raise ValueError('RSBlur reference SHA-256 mismatch')
            path.write_bytes(data)


def scoring_pose(image, truth):
    """Fit once to the unprocessed input; use exactly this pose for both modes."""
    h, w = image.shape[:2]
    target = truth.astype(np.float32) / 255
    source = image.astype(np.float32) / 255
    gain = float(np.sum(target.astype(np.float64) * source) / np.sum(source.astype(np.float64)**2))
    scale = min(1., 960 / max(h, w))
    size = (round(w * scale), round(h * scale))
    _, warp = cv2.findTransformECC(
        cv2.resize(cv2.cvtColor(target, cv2.COLOR_BGR2GRAY), size),
        cv2.resize(cv2.cvtColor(source, cv2.COLOR_BGR2GRAY), size), np.eye(3, dtype=np.float32),
        cv2.MOTION_HOMOGRAPHY, (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 100, 1e-6), None, 5)
    warp[:2, 2] /= scale
    warp[2, :2] *= scale
    return {'gain': gain, 'homography': warp.tolist()}


def score(output, truth, pose):
    h, w = output.shape[:2]
    warp = np.array(pose['homography'], np.float32)
    flags = cv2.INTER_CUBIC | cv2.WARP_INVERSE_MAP
    aligned = cv2.warpPerspective(output.astype(np.float32) / 255 * pose['gain'], warp, (w, h), flags=flags)
    mask = cv2.warpPerspective(np.ones((h, w), np.uint8), warp, (w, h),
                               flags=cv2.INTER_NEAREST | cv2.WARP_INVERSE_MAP)
    mask = cv2.erode(mask, np.ones((7, 7), np.uint8))
    mask[:32] = mask[-32:] = 0
    mask[:, :32] = mask[:, -32:] = 0
    error = (np.clip(aligned, 0, 1) - truth.astype(np.float32) / 255)[mask > 0]
    mse = float(np.mean(error.astype(np.float64)**2))
    return {'psnr_db': float(10 * np.log10(1 / mse)) if mse else None,
            'rgb_rmse': float(np.sqrt(mse)), 'scoring_pixels': int(np.count_nonzero(mask))}


def worker(args):
    import torch
    from photorecipelab.blind_restoration import restore_blind
    from photorecipelab.performance import apply_performance_mode

    apply_performance_mode('balanced')
    torch.set_num_threads(4)
    sharp, blur = reference_paths(args.reference_root, args.case[0])
    image, truth = cv2.imread(str(blur)), cv2.imread(str(sharp))
    pose = json.loads((args.output / 'scoring.json').read_text())[args.case[0]]
    process = psutil.Process()
    peaks = {'rss_mib': 0., 'mps_active_mib': 0., 'mps_driver_mib': 0.}
    stop = threading.Event()
    def sample():
        while not stop.is_set():
            peaks['rss_mib'] = max(peaks['rss_mib'], process.memory_info().rss / 1024**2)
            if args.backend == 'mps':
                peaks['mps_active_mib'] = max(peaks['mps_active_mib'], torch.mps.current_allocated_memory() / 1024**2)
                peaks['mps_driver_mib'] = max(peaks['mps_driver_mib'], torch.mps.driver_allocated_memory() / 1024**2)
            stop.wait(.02)
    sampler = threading.Thread(target=sample)
    sampler.start()
    try:
        start = time.perf_counter()
        result, _, report, _ = restore_blind(image, strength=.65, tile=args.tile,
                                             backend=args.backend, ensemble=args.worker)
        seconds = time.perf_counter() - start
    finally:
        stop.set()
        sampler.join()
    prefix = args.case[0].replace('/', '-') + '-' + args.worker
    target = args.output / (prefix + '.png')
    assert cv2.imwrite(str(target), result)
    reference_paths(args.reference_root, args.case[0])
    measured = {'case': args.case[0], 'ensemble': args.worker, 'seconds_with_model_load': seconds,
                'inference_seconds': report['inference_seconds'], 'score': score(result, truth, pose),
                'size': list(image.shape[1::-1]), 'report': report, 'sampled_peaks': peaks,
                'process_peak_rss_mib': resource.getrusage(resource.RUSAGE_SELF).ru_maxrss /
                                        (1024**2 if sys.platform == 'darwin' else 1024),
                'output_sha256': digest(target)}
    (args.output / (prefix + '.json')).write_text(json.dumps(measured, indent=2) + '\n')
    print(json.dumps({key: measured[key] for key in ('case', 'ensemble', 'inference_seconds', 'score')}), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--reference-root', required=True, type=Path,
                        help='Directory containing the fixed {scene}-{frame}-{sharp,blur}.png files')
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--backend', choices=('cpu', 'mps', 'cuda'), default='mps')
    parser.add_argument('--tile', type=int, choices=(256, 384, 512), default=512)
    parser.add_argument('--fetch', action='store_true', help='Download only missing fixed reference ZIP members')
    parser.add_argument('--case', action='append', choices=[row[0] for row in PAIRS])
    parser.add_argument('--worker', choices=('single', 'flip2'), help=argparse.SUPPRESS)
    args = parser.parse_args()
    args.reference_root = args.reference_root.resolve()
    args.output = args.output.resolve()
    if args.worker:
        worker(args)
        return
    args.output.mkdir(parents=True, exist_ok=False)
    cases = args.case or [row[0] for row in PAIRS]
    if args.fetch:
        acquire_references(args.reference_root, cases)
    poses, rows = {}, []
    for case in cases:
        sharp, blur = reference_paths(args.reference_root, case)
        image, truth = cv2.imread(str(blur)), cv2.imread(str(sharp))
        poses[case] = scoring_pose(image, truth)
        rows.append({'case': case, 'source_sha256_sharp_blur': [digest(sharp), digest(blur)],
                     'input_score': score(image, truth, poses[case]), 'methods': {}})
    (args.output / 'scoring.json').write_text(json.dumps(poses, indent=2) + '\n')
    # Alternate execution order by case; every version uses a fresh process.
    for index, row in enumerate(rows):
        order = ('single', 'flip2') if index % 2 == 0 else ('flip2', 'single')
        for ensemble in order:
            subprocess.run([sys.executable, str(Path(__file__).resolve()), '--worker', ensemble,
                            '--reference-root', str(args.reference_root), '--output', str(args.output),
                            '--backend', args.backend, '--tile', str(args.tile), '--case', row['case']], check=True)
            report = args.output / (row['case'].replace('/', '-') + '-' + ensemble + '.json')
            row['methods'][ensemble] = json.loads(report.read_text())
    report = {'selection': 'first pair in first six distinct scenes of the pinned official RSBlur test list',
              'test_list': 'https://github.com/rimchang/RSBlur/blob/e6818642f2b4d52764e47f294872fcae931f1531/datalist/RSBlur/RSBlur_real_test.txt',
              'source': 'https://github.com/rimchang/RSBlur/tree/e6818642f2b4d52764e47f294872fcae931f1531',
              'license': 'CC-BY-4.0',
              'scope': 'native real photographs, fixed input-derived pose and gain, common inset32 mask; not official leaderboard scoring',
              'memory_scope': '20ms sampled peaks; MPS active/driver and process RSS overlap and must not be summed',
              'environment': {'platform': platform.platform(), 'python': platform.python_version(),
                              'opencv': cv2.__version__, 'numpy': np.__version__},
              'implementation_sha256': digest(ROOT / 'apps/engine/photorecipelab/blind_restoration.py'),
              'backend': args.backend, 'tile': args.tile, 'cases': rows}
    (args.output / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')


if __name__ == '__main__':
    main()
