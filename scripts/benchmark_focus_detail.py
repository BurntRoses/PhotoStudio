#!/usr/bin/env python3
"""Compare source-consistent focus reconstruction with a pinned Git baseline.

Controlled inputs reuse the existing Gaussian-layer and finite-aperture suites.
Optional real inputs are frozen registered arrays plus geometry.json; originals,
full images, metrics and timings remain outside Git.
"""
from __future__ import annotations

import argparse
import importlib.util
import itertools
import json
from pathlib import Path
import subprocess
import sys
import time

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'apps/engine'))
from benchmark_focus_suite import controlled_cases, layered_cases, metrics
from focus_aperture import aperture_cases, boundary_mask


def summarize(records):
    summary = {}
    for prefix in ('all', 'basic', 'layered', 'aperture'):
        selected = [r for r in records if prefix == 'all' or
                    (not r['name'].startswith(('layered', 'aperture')) if prefix == 'basic'
                     else r['name'].startswith(prefix))]
        delta = np.array([r['after']['mae_8bit']-r['before']['mae_8bit'] for r in selected])
        similarity = np.array([r['after']['ssim_rgb']-r['before']['ssim_rgb'] for r in selected])
        summary[prefix] = {'cases': len(selected), 'mae_improved': int((delta < 0).sum()),
                           'mae_same': int((delta == 0).sum()), 'mae_worse': int((delta > 0).sum()),
                           'mean_mae_delta': float(delta.mean()), 'maximum_mae_regression': float(delta.max()),
                           'ssim_improved': int((similarity > 0).sum()),
                           'ssim_same': int((similarity == 0).sum()), 'ssim_worse': int((similarity < 0).sum())}
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline-ref', default='84c1049')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--real-root', type=Path, help='Frozen stack folders with registered.npz and geometry.json')
    args = parser.parse_args()
    output = args.output.resolve()
    if output.is_relative_to(ROOT):
        parser.error('--output must be outside the repository')
    output.mkdir(parents=True, exist_ok=True)
    cv2.setNumThreads(4)
    baseline_file = output/'baseline_fusion.py'
    baseline_file.write_bytes(subprocess.check_output([
        'git', 'show', args.baseline_ref+':apps/engine/photorecipelab/quality_fusion.py'], cwd=ROOT))
    spec = importlib.util.spec_from_file_location('photorecipelab._focus_detail_baseline', baseline_file)
    baseline = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(baseline)
    from photorecipelab.quality_fusion import focus_fusion
    records = []
    basic = ((*case, None) for case in itertools.chain(controlled_cases(), layered_cases()))
    aperture = ((name, truth, images, boundary_mask(labels))
                for name, truth, images, labels in aperture_cases())
    for name, truth, images, boundary in itertools.chain(basic, aperture):
        before = baseline.focus_fusion(images)[0]
        after = focus_fusion(images)[0]
        records.append({'name': name, 'before': metrics(before, truth, boundary),
                        'after': metrics(after, truth, boundary)})
    report = {'baseline_ref': args.baseline_ref, 'controls': summarize(records), 'cases': records,
              'real': [], 'metric_scope': 'Known synthetic all-focus truth; actual native registered real sources. '
              'Real source similarity and detail energy are diagnostics, not all-focus optical ground truth.'}
    if args.real_root:
        for folder in sorted(args.real_root.resolve().iterdir()):
            if not (folder/'registered.npz').is_file():
                continue
            geometry = json.loads((folder/'geometry.json').read_text())
            with np.load(folder/'registered.npz') as arrays:
                images = [arrays[key] for key in arrays.files]
            reference = int(geometry['reference_index'])
            dest = output/folder.name
            dest.mkdir(exist_ok=True)
            runs = {}
            for name, function in (('before', baseline.focus_fusion), ('after', focus_fusion)):
                start = time.perf_counter()
                result, indices, confidence, diagnostics = function(images, source_indices=True,
                                                                     reference_index=reference)
                elapsed = time.perf_counter()-start
                cv2.imwrite(str(dest/(name+'.png')), result)
                cv2.imwrite(str(dest/(name+'-sources.tiff')), indices)
                cv2.imwrite(str(dest/(name+'-confidence.png')), confidence)
                runs[name] = {'seconds': elapsed, 'diagnostics': diagnostics}
                if folder.name == 'lily-focus':
                    cv2.imwrite(str(dest/(name+'-native-pistil.png')), result[110:200, 260:350])
                    area = np.s_[133:166, 290:330]
                    runs[name]['pistil_mae_to_each_source'] = [
                        float(np.abs(result[area].astype(np.float32)-image[area]).mean()) for image in images]
            if folder.name == 'lily-focus':
                from PIL import Image, ImageDraw
                contact = Image.new('RGB', (720, 800), '#eee')
                draw = ImageDraw.Draw(contact)
                for index, image in enumerate(images):
                    crop = Image.fromarray(image[110:200, 260:350, ::-1])
                    crop.save(dest/f'source-{index:02d}-native-pistil.png')
                    contact.paste(crop.resize((180, 180), Image.Resampling.NEAREST),
                                  (180*(index % 4), 200*(index//4)+20))
                    draw.text((180*(index % 4)+4, 200*(index//4)+4), str(index), fill='#111')
                contact.save(dest/'all-source-pistils.png')
            report['real'].append({'stack': folder.name, 'shape': list(images[0].shape),
                                    'frames': len(images), 'reference_index': reference, 'runs': runs})
    (output/'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n')
    print(json.dumps(report['controls'], indent=2))
    for item in report['real']:
        print(item['stack'], {name: round(run['seconds'], 3) for name, run in item['runs'].items()})


if __name__ == '__main__':
    main()
