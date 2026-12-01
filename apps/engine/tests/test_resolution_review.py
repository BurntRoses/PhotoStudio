"""Author x8 equivalence and unrounded, no-inference SR confirmation."""
import importlib
import json
import time
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
import tifffile
from fastapi.testclient import TestClient
from PIL import Image

from photorecipelab import resolution
from photorecipelab.editing import srgb_profile, read_working
from photorecipelab.operations import run_workflow, WorkflowError
from photorecipelab.resolution_review import BASELINE, MODEL, OUTPUTS, export_confirmed, write_outputs
from photorecipelab.task_control import task_context, WorkflowCancelled


def author_x8(torch, tensor, model):
    # Independent NumPy reference to forward_x8 at EDSR-PyTorch commit
    # 8dba5581a7502b92de9641eb431130d6c8ca5d7f, src/model/__init__.py.
    # MIT attribution/license retained in contracts/licenses/EDSR-PyTorch-MIT.txt.
    def transform(v, op):
        a = v.cpu().numpy()
        a = a[:, :, :, ::-1] if op == 'v' else a[:, :, ::-1, :] if op == 'h' else a.transpose(0, 1, 3, 2)
        return torch.tensor(a.copy())
    inputs = [tensor]
    for op in ['v', 'h', 't']:
        inputs.extend([transform(v, op) for v in inputs])
    results = [model(v) for v in inputs]
    for i, result in enumerate(results):
        if i > 3: result = transform(result, 't')
        if i % 4 > 1: result = transform(result, 'h')
        if i % 2: result = transform(result, 'v')
        results[i] = result
    return torch.cat(results).mean(0, keepdim=True)


@pytest.mark.parametrize('scale', [2, 4])
def test_streamed_tiled_x8_matches_author_whole_float_mean(scale):
    torch = pytest.importorskip('torch')
    previous = torch.get_num_threads()
    torch.set_num_threads(2)
    try:
        torch.manual_seed(70)
        model = resolution.build_edsr(scale, cpu_stripe=0).eval()
        rgb = np.random.default_rng(70).random((83, 97, 3), dtype=np.float32)
        original = rgb.copy()
        with torch.inference_mode():
            expected = author_x8(torch, torch.from_numpy(rgb.transpose(2, 0, 1).copy()).unsqueeze(0) * 255, model)
        expected = expected[0].permute(1, 2, 0).numpy() / 255
        actual = resolution.tiled_inference(rgb, model, scale, 48, 'cpu', 'x8')
        np.testing.assert_allclose(actual, expected, rtol=2e-5, atol=2e-6)
        np.testing.assert_array_equal(rgb, original)
        def cancel(message):
            if message and '方向 2/8' in message: raise WorkflowCancelled()
        with task_context(cancel), pytest.raises(WorkflowCancelled):
            resolution.tiled_inference(rgb, model, scale, 48, 'cpu', 'x8')
    finally:
        torch.set_num_threads(previous)


@pytest.fixture
def preview(tmp_path, monkeypatch):
    torch = pytest.importorskip('torch')
    path = tmp_path / 'source.tiff'
    pixels = np.linspace(2000, 64000, 32 * 48 * 3, dtype=np.uint16).reshape(32, 48, 3)
    tifffile.imwrite(path, pixels, photometric='rgb', iccprofile=srgb_profile())
    monkeypatch.setattr(resolution, 'verified_model', lambda _: (path, resolution.model_entry(2)))
    monkeypatch.setattr(resolution, 'build_edsr', lambda _: torch.nn.Identity())
    monkeypatch.setattr(torch, 'load', lambda *a, **k: {})
    def infer(rgb, model, scale, tile, backend, ensemble):
        assert ensemble == 'x8'
        return cv2.resize(rgb, (rgb.shape[1] * scale, rgb.shape[0] * scale), interpolation=cv2.INTER_LANCZOS4) + .07
    monkeypatch.setattr(resolution, 'tiled_inference', infer)
    dest = tmp_path / 'preview'
    data = run_workflow('super_resolution', [path], dest, 0,
                        parameters={'sr_stage': 'preview', 'sr_ensemble': 'x8', 'sr_backend': 'cpu'})
    path.unlink()
    def forbidden(*a, **kw): raise AssertionError('confirmation must not decode or infer')
    monkeypatch.setattr(resolution, 'tiled_inference', forbidden)
    monkeypatch.setattr('photorecipelab.editing.read_working', forbidden)
    return dest, data


def test_unmodified_confirmation_preserves_exact_preview_bytes(preview, tmp_path):
    folder, data = preview
    dest = tmp_path / 'confirmed'
    out = export_confirmed(folder, data['resolution_preparation'], dest, 'parent')
    for name in OUTPUTS - {'resolution_report.json'}:
        assert (dest / name).read_bytes() == (folder / name).read_bytes()
    assert out['resolution_confirmation']['candidate_bytes_identical']


@pytest.mark.parametrize('strength', [0, .45, 1])
def test_float_candidate_mix_integer_crop_icc_and_source_unchanged(preview, tmp_path, strength):
    folder, data = preview
    receipt = data['resolution_preparation']
    original = {n: (folder / n).read_bytes() for n in receipt['hashes']}
    model = np.load(folder / MODEL)
    assert model.max() > 1  # Freeze before clipping or rounding to TIFF16.
    baseline = np.load(folder / BASELINE)
    dest = tmp_path / 'changed'
    out = export_confirmed(folder, receipt, dest, 'parent', strength, [7, 9, 71, 43])
    expected = np.clip(model * strength + baseline * (1 - strength), 0, 1)[9:52, 7:78]
    with tifffile.TiffFile(dest / 'super_resolution.tiff') as tiff:
        assert tiff.pages[0].tags['InterColorProfile'].value == srgb_profile()
        np.testing.assert_array_equal(tiff.asarray(), np.uint16(expected * 65535 + .5))
    report = out['resolution_confirmation']
    assert report['model_recomputed'] is False and report['original_sources_decoded_again'] is False
    assert report['output_size'] == [71, 43] and report['full_output_size'] == [96, 64]
    assert report['strength'] == strength and report['confirmation_inference_seconds'] == 0
    assert original == {n: (folder / n).read_bytes() for n in receipt['hashes']}


@pytest.mark.parametrize('strength', [0, .45, 1])
def test_shared_export_matches_full_float_reference_across_stripes(tmp_path, strength):
    rng = np.random.default_rng(103)
    baseline = rng.uniform(-.1, 1.1, (271, 137, 3)).astype(np.float32)
    model = rng.uniform(-.2, 1.2, baseline.shape).astype(np.float32)
    baseline.setflags(write=False)
    model.setflags(write=False)
    expected = model * strength + baseline * (1 - strength) if strength else baseline.copy()
    delta = np.mean(np.abs(expected - baseline), axis=2)
    clipped = np.count_nonzero(np.any((expected < 0) | (expected > 1), axis=2)) / (271 * 137)
    expected = np.clip(expected, 0, 1)
    stats = write_outputs(tmp_path, model if strength else None, baseline, strength)
    with tifffile.TiffFile(tmp_path / 'super_resolution.tiff') as tiff:
        assert tiff.pages[0].tags['InterColorProfile'].value == srgb_profile()
        np.testing.assert_array_equal(tiff.asarray(), np.uint16(expected * 65535 + .5))
    for name, image in [('super_resolution.png', expected), ('interpolation.png', baseline)]:
        with Image.open(tmp_path / name) as png:
            assert png.info['icc_profile'] == srgb_profile()
            np.testing.assert_array_equal(np.asarray(png), np.uint8(np.clip(image * 255 + .5, 0, 255)))
    with Image.open(tmp_path / 'model_difference.png') as png:
        np.testing.assert_array_equal(np.asarray(png), np.uint8(np.clip(delta * 4 * 255, 0, 255)))
    assert stats['output_clipped_fraction'] == clipped
    assert stats['mean_absolute_difference_to_lanczos'] == float(np.mean(delta, dtype=np.float64))


def test_shared_export_cancels_between_stripes(tmp_path):
    calls = 0
    def cancel(message):
        nonlocal calls
        if message == '导出超分辨率高位深像素':
            calls += 1
            if calls == 2: raise WorkflowCancelled()
    pixels = np.full((271, 137, 3), .5, np.float32)
    with task_context(cancel), pytest.raises(WorkflowCancelled):
        write_outputs(tmp_path, None, pixels, 0)
    assert calls == 2
    assert not (tmp_path / 'super_resolution.png').exists()


@pytest.mark.parametrize('strength,rect', [(float('nan'), None), (1.1, None), (True, None),
    (.5, [0.5, 0, 20, 20]), (.5, [0, 0, 97, 64]), (.5, [0, 0, 0, 20])])
def test_invalid_mix_and_output_crop(preview, tmp_path, strength, rect):
    folder, data = preview
    with pytest.raises(ValueError):
        export_confirmed(folder, data['resolution_preparation'], tmp_path / 'bad', 'parent', strength, rect)
    assert not (tmp_path / 'bad').exists()


@pytest.mark.parametrize('name', sorted(OUTPUTS | {MODEL, BASELINE}))
def test_modified_candidate_or_inspection_is_rejected(preview, tmp_path, name):
    folder, data = preview
    (folder / name).write_bytes(b'changed')
    with pytest.raises(ValueError, match='已改变'):
        export_confirmed(folder, data['resolution_preparation'], tmp_path / 'bad', 'parent')


def test_disk_preflight_before_inference_and_export(preview, tmp_path, monkeypatch):
    from photorecipelab import resolution_review
    monkeypatch.setattr(resolution_review.shutil, 'disk_usage', lambda _: SimpleNamespace(free=1))
    folder, data = preview
    with pytest.raises(WorkflowError, match='磁盘'):
        export_confirmed(folder, data['resolution_preparation'], tmp_path / 'bad', 'parent')
    monkeypatch.setattr('photorecipelab.editing.read_working', read_working)
    path = tmp_path / 'new.tiff'
    tifffile.imwrite(path, np.full((32, 48, 3), 32000, np.uint16), photometric='rgb')
    with pytest.raises(WorkflowError, match='磁盘'):
        resolution.super_resolve(path, tmp_path / 'run', backend='cpu', stage='preview')


def test_zero_strength_preview_needs_no_model_and_cannot_increase_strength(tmp_path, monkeypatch):
    def forbidden(*a, **k): raise AssertionError('no model available')
    monkeypatch.setattr(resolution, 'verified_model', forbidden)
    path = tmp_path / 'source.tiff'
    tifffile.imwrite(path, np.full((32, 48, 3), 32000, np.uint16), photometric='rgb')
    folder = tmp_path / 'zero'
    data = resolution.super_resolve(path, folder, strength=0, stage='preview', ensemble='x8')
    assert not (folder / MODEL).exists()
    with pytest.raises(ValueError, match='没有模型候选'):
        export_confirmed(folder, data['resolution_preparation'], tmp_path / 'bad', 'parent', .1)
    export_confirmed(folder, data['resolution_preparation'], tmp_path / 'good', 'parent', 0, [1, 2, 31, 29])


def wait(client, job):
    for _ in range(300):
        state = client.get('/api/jobs/' + job).json()
        if state['status'] in {'finished', 'failed', 'cancelled'}: return state
        time.sleep(.01)
    raise AssertionError('job not finished')


def test_api_restart_retry_validation_and_origin(preview, tmp_path, monkeypatch):
    api = importlib.import_module('photorecipelab.app')
    folder, data = preview
    monkeypatch.setattr(api, 'OUTPUTS', tmp_path)
    monkeypatch.setattr(api, 'JOBS', {})
    monkeypatch.setattr(api, 'FUTURES', {})
    static = next(route.app for route in api.app.routes if route.name == 'outputs')
    monkeypatch.setattr(static, 'all_directories', [str(tmp_path)])
    parent = 'f' * 16
    folder.rename(tmp_path / parent)
    (tmp_path / parent / 'job.json').write_text(json.dumps({'id': parent, 'method': 'super_resolution', 'status': 'finished', 'result': data}))
    client = TestClient(api.app)
    url = f'/api/jobs/{parent}/resolution-export'
    assert client.post(url, json={}, headers={'Origin': 'https://elsewhere.example'}).status_code == 403
    for invalid in [{'strength': '0.8'}, {'strength': True}, {'rect': [0.5, 0, 20, 20]}]:
        assert client.post(url, json=invalid).status_code == 422
    assert client.post(url, json={'rect': [0, 0, 200, 200]}).status_code == 409
    response = client.post(url, json={'strength': .5, 'rect': [3, 5, 71, 43]})
    assert response.status_code == 200, response.text
    child = response.json()['job_id']
    finished = wait(client, child)
    assert finished['status'] == 'finished', finished
    for output in finished['result']['outputs']:
        assert client.get(output['url']).status_code == 200
    api.JOBS.clear()
    response = client.post('/api/jobs/' + child + '/retry')
    assert response.status_code == 200, response.text
    assert wait(client, response.json()['job_id'])['status'] == 'finished'
    for future in list(api.FUTURES.values()): future.result(timeout=10)


def test_cancel_during_candidate_freeze_does_not_publish_receipt(tmp_path):
    path = tmp_path / 'source.tiff'
    tifffile.imwrite(path, np.full((32, 48, 3), 32000, np.uint16), photometric='rgb')
    def cancel(message):
        if message == '冻结超分辨率浮点候选': raise WorkflowCancelled()
    with task_context(cancel), pytest.raises(WorkflowCancelled):
        run_workflow('super_resolution', [path], tmp_path / 'out', 0,
                     parameters={'sr_strength': 0, 'sr_stage': 'preview'})
    assert not (tmp_path / 'out/manifest.json').exists()
