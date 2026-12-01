#!/usr/bin/env python3
"""Exercise a frozen engine on the build OS; does not certify WebView UI."""
import argparse
import io
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import time

import httpx
import imagecodecs
import numpy as np
from PIL import Image
import tifffile
from astropy.io import fits


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--executable', required=True, type=Path)
    parser.add_argument('--report', required=True, type=Path)
    args = parser.parse_args()
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        port = probe.getsockname()[1]
    base = f'http://127.0.0.1:{port}'
    report = {'status': 'FAIL', 'scope': 'frozen engine HTTP; native window NOT TESTED', 'inputs': []}
    args.report.parent.mkdir(parents=True, exist_ok=True)
    process = None
    try:
        with tempfile.TemporaryDirectory(prefix='photostudio-smoke-') as folder:
            workspace = Path(folder)
            data = np.linspace(0, 65535, 64 * 96, dtype=np.uint16).reshape(64, 96)
            display = Image.fromarray((data // 256).astype('uint8')).convert('RGB')
            display.save(workspace / 'gradient.png')
            display.save(workspace / 'gradient.jpg', quality=95)
            tifffile.imwrite(workspace / 'gradient.tiff', np.repeat(data[..., None], 3, axis=2), photometric='rgb')
            profile = imagecodecs.cms_profile('rgb', whitepoint=(.3127, .329, 1.),
                primaries=(.64, .33, .3, .6, .15, .06), gamma=1.)
            tifffile.imwrite(workspace / 'profiled.tiff', np.repeat(data[..., None], 3, axis=2),
                photometric='rgb', iccprofile=profile)
            fits.writeto(workspace / 'gradient.fits', data, overwrite=True)
            with (workspace / 'engine.log').open('w', encoding='utf8') as log:
                process = subprocess.Popen([str(args.executable.resolve()), '--engine', '--port', str(port),
                    '--owner-pid', str(os.getpid())], stdout=log, stderr=log,
                    env={**os.environ, 'PRL_WORKSPACE': str(workspace / 'workspace')})
                try:
                    with httpx.Client(base_url=base, headers={'Origin': base}, timeout=60, trust_env=False) as client:
                        deadline = time.monotonic() + 90
                        while True:
                            if process.poll() is not None:
                                raise RuntimeError('Frozen engine exited during startup')
                            try:
                                system = client.get('/api/system').raise_for_status().json()
                                break
                            except httpx.TransportError:
                                if time.monotonic() >= deadline:
                                    raise TimeoutError('Frozen engine startup timed out')
                                time.sleep(.2)
                        report['system'] = system
                        assert system['raw'], 'RAW runtime missing'
                        page = client.get('/').raise_for_status().text
                        assert 'sidebar-collapse' in page
                        assert 'CURVE_GAP' in client.get('/studio-assets/src/curve-editor.js').raise_for_status().text
                        for name in ('gradient.jpg', 'gradient.png', 'gradient.tiff', 'gradient.fits', 'profiled.tiff'):
                            path = workspace / name
                            asset = client.post('/api/assets/import', files={'files': (name, path.read_bytes())}).raise_for_status().json()['items'][0]
                            recipe = {'version': 1, 'adjustments': {'exposure': .25},
                                      'curves': {'rgb': [[.05, .02], [.95, .98]]}, 'format': 'tiff'}
                            preview = client.post('/api/edit/preview', json={'asset_id': asset['id'], 'recipe': recipe,
                                'edge': 640, 'task_id': 'desktop-smoke', 'revision': len(report['inputs']) + 1}).raise_for_status()
                            assert Image.open(io.BytesIO(preview.content)).size == (96, 64)
                            batch = client.post('/api/assets/batches', json={'asset_ids': [asset['id']]}).raise_for_status().json()
                            job = client.post('/api/run', json={'method': 'develop', 'batch_id': batch['batch_id'],
                                'edit_recipe': recipe, 'max_edge': 0}).raise_for_status().json()['job_id']
                            deadline = time.monotonic() + 60
                            while True:
                                record = client.get('/api/jobs/' + job).raise_for_status().json()
                                if record['status'] not in {'queued', 'running'}:
                                    break
                                if time.monotonic() >= deadline:
                                    raise TimeoutError('Develop run timed out')
                                time.sleep(.15)
                            assert record['status'] == 'finished', record
                            output = next(o for o in record['result']['outputs'] if o['name'] == 'develop.tiff')
                            decoded = tifffile.imread(io.BytesIO(client.get(output['url']).raise_for_status().content))
                            assert decoded.dtype == np.uint16 and decoded.shape == (64, 96, 3)
                            report['inputs'].append({'name': name, 'status': 'PASS', 'preview_bytes': len(preview.content),
                                                     'output_dtype': str(decoded.dtype), 'output_shape': list(decoded.shape)})
                        report['status'] = 'PASS'
                finally:
                    process.terminate()
                    try:
                        process.wait(timeout=12)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=5)
                    if report['status'] != 'PASS':
                        report['engine_log'] = (workspace / 'engine.log').read_text(errors='replace', encoding='utf8')[-8000:]
    finally:
        args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf8')
    print(json.dumps(report, ensure_ascii=False))


if __name__ == '__main__':
    main()
