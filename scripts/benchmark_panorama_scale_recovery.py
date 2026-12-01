#!/usr/bin/env python3
"""Compare panorama overlap gates on licensed views and known camera geometry."""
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
sys.path.insert(0, str(ROOT / 'apps' / 'engine'))


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def load_baseline(path):
    spec = importlib.util.spec_from_file_location('photorecipelab._frozen_panorama_quality', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.panorama_preflight


def run_case(name, paths, provenance, methods, dest, *, expected):
    from photorecipelab import panorama_quality
    from photorecipelab.operations import run_workflow

    before = [digest(path) for path in paths]
    original = panorama_quality.panorama_preflight
    row = {'case': name, 'inputs': len(paths), 'expected': expected,
           'source': provenance, 'source_hashes': before, 'methods': {}}
    try:
        for label, gate in methods.items():
            target = dest / name / label
            target.mkdir(parents=True, exist_ok=False)
            panorama_quality.panorama_preflight = gate
            cv2.setRNGSeed(237)
            start = time.perf_counter()
            result = {}
            try:
                run = run_workflow('panorama', paths, target, max_edge=1200,
                                   parameters={'pano_confidence': .5, 'pano_min_matches': 12})
                result.update(runtime='PASS', outputs=run['outputs'])
                assert all((target / file).is_file() and (target / file).stat().st_size
                           for file in run['outputs'])
            except Exception as exc:
                result.update(runtime='FAIL', error=str(exc))
            result['seconds'] = time.perf_counter() - start
            report_path = target / 'panorama_report.json'
            if report_path.is_file():
                report = json.loads(report_path.read_text())
                result['overlap'] = {key: report[key] for key in (
                    'connected', 'final_components', 'pairs_evaluated',
                    'orb_components', 'sift_pairs_evaluated', 'valid_overlap_edges') if key in report}
                result['geometry'] = report.get('geometry')
                result['output_size'] = report.get('output_size')
            row['methods'][label] = result
    finally:
        panorama_quality.panorama_preflight = original
    assert [digest(path) for path in paths] == before
    current = row['methods']['current']
    row['current_expected_behavior'] = bool(
        current['runtime'] == 'PASS' if expected == 'stitch' else
        current['runtime'] == 'FAIL' and current.get('overlap', {}).get('connected') is False)
    print(json.dumps({'case': name, 'expected': expected, 'methods': {
        key: {field: value for field, value in data.items()
              if field in ('runtime', 'error', 'seconds', 'output_size')}
        for key, data in row['methods'].items()}}, ensure_ascii=False), flush=True)
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline', required=True, type=Path)
    parser.add_argument('--sample-root', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    dest = args.output.resolve()
    dest.mkdir(parents=True, exist_ok=False)
    os.environ['PRL_SAMPLE_ROOT'] = str(args.sample_root.resolve())
    from photorecipelab.panorama_quality import panorama_preflight
    from photorecipelab.performance import apply_performance_mode
    from photorecipelab.sample_packs import entry, folder, installed

    apply_performance_mode('balanced')
    methods = {'baseline': load_baseline(args.baseline), 'current': panorama_preflight}
    cases = []
    for pack_id in ('hugin-two-photos', 'prague-pan', 'mendeley-arts-panorama', 'geograph-overlap'):
        pack = entry(pack_id)
        assert installed(pack)
        paths = [folder(pack) / file['name'] for file in pack['files']]
        assert [digest(path) for path in paths] == [file['sha256'] for file in pack['files']]
        source = {key: pack[key] for key in ('id', 'version', 'author', 'license', 'source')}
        cases.append(run_case(pack_id, paths, source, methods, dest,
                              expected='reject' if pack_id == 'geograph-overlap' else 'stitch'))

    pack = entry('hugin-two-photos')
    source_path = folder(pack) / pack['files'][0]['name']
    image = cv2.imread(str(source_path))
    h, w = image.shape[:2]
    K = np.float64([[.75 * w, 0, w / 2], [0, .75 * w, h / 2], [0, 0, 1]])
    zoom = K.copy()
    zoom[0, 0] *= 4
    zoom[1, 1] *= 4
    rotation = cv2.Rodrigues(np.float64([0, .04, 0]))[0]
    H = zoom @ rotation @ np.linalg.inv(K)
    generated = dest / 'controlled-inputs'
    generated.mkdir()
    paths = [generated / 'source.png', generated / 'zoom4-yaw004.png']
    assert cv2.imwrite(str(paths[0]), image)
    assert cv2.imwrite(str(paths[1]), cv2.warpPerspective(image, H, (w, h)))
    controlled = run_case('hugin-controlled-zoom4', paths, {
        'photograph_pack': pack['id'], 'photograph_file': source_path.name,
        'photograph_sha256': digest(source_path), 'source': pack['source'], 'license': pack['license'],
        'capture': 'controlled pinhole transformation of one licensed real photograph; not a second real exposure',
        'K': K.tolist(), 'K_zoom': zoom.tolist(), 'rotation': rotation.tolist(), 'H': H.tolist(),
    }, methods, dest, expected='stitch')
    geometry = controlled['methods']['current'].get('geometry')
    if geometry:
        first, second = geometry['cameras']
        k0, k1 = np.array(first['K_full']), np.array(second['K_full'])
        r0, r1 = np.array(first['rotation']), np.array(second['rotation'])
        relative = r1.T @ r0
        recovered = k1 @ relative @ np.linalg.inv(k0)
        x, y = np.meshgrid(np.arange(0, w, 10), np.arange(0, h, 10))
        grid = np.stack([x, y], axis=-1).reshape(-1, 1, 2).astype(np.float64)
        truth = cv2.perspectiveTransform(grid, H)
        visible = ((truth[:, :, 0] >= 0) & (truth[:, :, 0] < w) &
                   (truth[:, :, 1] >= 0) & (truth[:, :, 1] < h)).ravel()
        errors = np.linalg.norm(cv2.perspectiveTransform(grid[visible], recovered) - truth[visible], axis=2)
        controlled['known_pinhole_geometry'] = {
            'test_grid_points_in_overlap': int(visible.sum()),
            'reprojection_median_source_px': float(np.median(errors)),
            'reprojection_p95_source_px': float(np.quantile(errors, .95)),
            'recovered_focal_ratio': float(k1[0, 0] / k0[0, 0]),
            'rotation_error_radians': float(np.linalg.norm(cv2.Rodrigues(relative @ rotation.T)[0])),
        }
    cases.append(controlled)
    report = {
        'seed': 237, 'settings': {'max_edge': 1200, 'pano_confidence': .5, 'pano_min_matches': 12},
        'environment': {'platform': platform.platform(), 'python': platform.python_version(),
                        'opencv': cv2.__version__, 'numpy': np.__version__},
        'baseline_sha256': digest(args.baseline),
        'current_sha256': digest(ROOT / 'apps/engine/photorecipelab/panorama_quality.py'),
        'cases': cases,
    }
    (dest / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    if not all(case['current_expected_behavior'] for case in cases):
        raise SystemExit(1)


if __name__ == '__main__':
    main()
