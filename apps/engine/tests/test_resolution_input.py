"""Pre-inference review, real receptive-field crop and float conditioning."""
import importlib
import json
import time

import cv2
import numpy as np
import pytest
import tifffile
from fastapi.testclient import TestClient

from photorecipelab import resolution
from photorecipelab.editing import srgb_profile
from photorecipelab.operations import run_workflow, WorkflowError
from photorecipelab.resolution_input import condition_input, infer_confirmed, PIXELS, OUTPUTS
from photorecipelab.resolution_review import export_confirmed, MODEL, BASELINE
from photorecipelab.task_control import task_context, WorkflowCancelled


def test_float_strips_match_opencv_and_zero_is_exact():
    image = np.random.default_rng(71).random((259, 173, 3), dtype=np.float32)
    original = image.copy()
    assert condition_input(image, 0)[0] is image
    expected = cv2.bilateralFilter(image, 7, 5 * 3 / 255, 2, borderType=cv2.BORDER_REFLECT_101)
    for rows in [17, 128, 400]:
        actual, report = condition_input(image, 5, stripe_rows=rows)
        np.testing.assert_allclose(actual, expected, rtol=1e-6, atol=2e-7)
        assert report['amount_dn'] == 5 and report['working_encoding'] == 'float32 sRGB'
    np.testing.assert_array_equal(image, original)
    constant = np.full((31, 53, 3), [.1, .4, .9], np.float32)
    np.testing.assert_allclose(condition_input(constant, 5)[0], constant, atol=3e-7)
    for invalid in [True, -1, 26, float('nan')]:
        with pytest.raises(WorkflowError): condition_input(image, invalid)
    with task_context(lambda _: (_ for _ in ()).throw(WorkflowCancelled())), pytest.raises(WorkflowCancelled):
        condition_input(image, 5)


def test_striped_nlm16_matches_actual_whole_opencv_without_8bit_roundtrip():
    image = np.random.default_rng(71).uniform(.35, .4, (269, 173, 3)).astype(np.float32)
    encoded = np.uint16(image * 65535 + .5)
    expected = cv2.fastNlMeansDenoising(encoded, [5 * 2 * 257], None, 7, 21, cv2.NORM_L1).astype(np.float32) / 65535
    for rows in [17, 128, 400]:
        actual, report = condition_input(image, 5, method='nlm16', stripe_rows=rows)
        np.testing.assert_array_equal(actual, expected)
        assert report['filter_bit_depth'] == 16 and report['norm'] == 'L1'
        assert np.unique(actual).size > 256
    assert condition_input(image, 0, method='nlm16')[0] is image


@pytest.fixture
def prepared(tmp_path, monkeypatch):
    def forbidden(*a, **kw): raise AssertionError('input preparation must not require torch/weights')
    monkeypatch.setattr(resolution, 'verified_model', forbidden)
    path = tmp_path / 'source.tiff'
    pixels = np.random.default_rng(71).integers(1000, 64000, (139, 181, 3), dtype=np.uint16)
    tifffile.imwrite(path, pixels, photometric='rgb', iccprofile=srgb_profile())
    before = path.read_bytes()
    folder = tmp_path / 'prepared'
    data = run_workflow('super_resolution', [path], folder, 0,
                        parameters={'sr_stage': 'prepare', 'sr_backend': 'cuda', 'sr_denoise': 2})
    assert path.read_bytes() == before
    assert not (folder / 'super_resolution.tiff').exists()
    assert np.load(folder / PIXELS).dtype == np.float32
    assert np.unique(np.load(folder / PIXELS)).size > 256
    path.unlink()
    return folder, data


@pytest.mark.parametrize('scale', [2, 4])
@pytest.mark.parametrize('ensemble', ['single', 'x8'])
def test_confirmed_crop_retains_full_network_and_lanczos_context(prepared, tmp_path, monkeypatch, scale, ensemble):
    torch = pytest.importorskip('torch')
    folder, data = prepared
    torch.manual_seed(71)
    model = resolution.build_edsr(scale).eval().requires_grad_(False)
    monkeypatch.setattr(resolution, 'verified_model', lambda _: (tmp_path / 'fake.pt', resolution.model_entry(scale)))
    monkeypatch.setattr(torch, 'load', lambda *a, **kw: model.state_dict())
    def forbidden(*a, **k): raise AssertionError('must not decode or condition again')
    monkeypatch.setattr('photorecipelab.editing.read_working', forbidden)
    monkeypatch.setattr('photorecipelab.resolution_input.condition_input', forbidden)
    pixels = np.load(folder / PIXELS)
    previous = torch.get_num_threads()
    torch.set_num_threads(2)
    try:
        full = resolution.tiled_inference(pixels, model, scale, 192, 'cpu', ensemble)
        lanczos = cv2.resize(pixels, (181 * scale, 139 * scale), interpolation=cv2.INTER_LANCZOS4)
        # Interior and real outer edge: offsets/phases and padding differ.
        for i, rect in enumerate([[67, 48, 53, 41], [0, 0, 51, 43], [153, 109, 28, 30]]):
            dest = tmp_path / f'crop{i}'
            result = infer_confirmed(folder, data['resolution_input_preparation'], dest, 'parent',
                {'sr_scale': str(scale), 'sr_backend': 'cpu', 'sr_ensemble': ensemble}, rect)
            x, y, w, h = rect
            np.testing.assert_allclose(np.load(dest / MODEL), full[y*scale:(y+h)*scale, x*scale:(x+w)*scale], atol=3e-6, rtol=2e-5)
            np.testing.assert_allclose(np.load(dest / BASELINE), lanczos[y*scale:(y+h)*scale, x*scale:(x+w)*scale], atol=3e-7, rtol=2e-6)
            report = json.loads((dest / 'resolution_report.json').read_text())
            assert report['input_size'] == [w, h] and report['output_size'] == [w*scale, h*scale]
            assert report['input_confirmation']['conditioning_recomputed'] is False
            assert report['inference_input_size'][0] < 181
            final = tmp_path / f'final{i}'
            export_confirmed(dest, result['resolution_preparation'], final, 'candidate')
            assert (final / 'super_resolution.tiff').read_bytes() == (dest / 'super_resolution.tiff').read_bytes()
    finally: torch.set_num_threads(previous)


@pytest.mark.parametrize('name', sorted(OUTPUTS | {PIXELS}))
def test_each_bound_input_or_check_rejects_changes(prepared, tmp_path, name):
    folder, data = prepared
    (folder / name).write_bytes(b'changed')
    with pytest.raises(ValueError, match='已改变'):
        infer_confirmed(folder, data['resolution_input_preparation'], tmp_path / 'bad', 'parent')
    assert not (tmp_path / 'bad').exists()


@pytest.mark.parametrize('params,rect', [({'sr_denoise': 5}, None), ({'sr_scale': '3'}, None),
    ({}, [1.5, 0, 20, 20]), ({}, [0, 0, 182, 139]), ({}, [0, 0, -1, 20])])
def test_frozen_controls_and_invalid_input_crop(prepared, tmp_path, params, rect):
    folder, data = prepared
    with pytest.raises((ValueError, WorkflowError)):
        infer_confirmed(folder, data['resolution_input_preparation'], tmp_path / 'bad', 'parent', params, rect)


def wait(client, job):
    for _ in range(500):
        state = client.get('/api/jobs/' + job).json()
        if state['status'] in {'finished', 'failed', 'cancelled'}: return state
        time.sleep(.01)
    raise AssertionError('not finished')


def test_api_input_to_inference_to_export_restart_retry_and_origin(prepared, tmp_path, monkeypatch):
    api = importlib.import_module('photorecipelab.app')
    folder, data = prepared
    monkeypatch.setattr(api, 'OUTPUTS', tmp_path)
    monkeypatch.setattr(api, 'JOBS', {})
    monkeypatch.setattr(api, 'FUTURES', {})
    static = next(r.app for r in api.app.routes if r.name == 'outputs')
    monkeypatch.setattr(static, 'all_directories', [str(tmp_path)])
    parent = 'e' * 16
    folder.rename(tmp_path / parent)
    (tmp_path / parent / 'job.json').write_text(json.dumps({'id': parent, 'method': 'super_resolution', 'status': 'finished', 'result': data}))
    client = TestClient(api.app)
    url = f'/api/jobs/{parent}/resolution-infer'
    assert client.post(url, json={}, headers={'Origin': 'https://elsewhere.example'}).status_code == 403
    assert client.post(url, json={'rect': [1.5, 0, 20, 20]}).status_code == 422
    assert client.post(url, json={'parameters': {'sr_denoise': 2}}).status_code == 409
    assert client.post(url, json={'rect': [0, 0, 182, 139]}).status_code == 409
    request = {'parameters': {'sr_strength': 0, 'sr_backend': 'cpu', 'sr_scale': '4'}, 'rect': [43, 37, 71, 53]}
    response = client.post(url, json=request)
    assert response.status_code == 200, response.text
    child = response.json()['job_id']
    assert wait(client, child)['status'] == 'finished'
    api.JOBS.clear()
    response = client.post('/api/jobs/' + child + '/retry')
    assert response.status_code == 200, response.text
    assert wait(client, response.json()['job_id'])['status'] == 'finished'
    api.JOBS.clear()
    response = client.post('/api/jobs/' + child + '/resolution-export', json={})
    assert response.status_code == 200, response.text
    finished = wait(client, response.json()['job_id'])
    assert finished['status'] == 'finished'
    for output in finished['result']['outputs']: assert client.get(output['url']).status_code == 200
    for future in list(api.FUTURES.values()): future.result(timeout=10)


def test_prepare_does_not_require_installed_model_in_import_check(tmp_path, monkeypatch):
    api = importlib.import_module('photorecipelab.app')
    path = tmp_path / 'photo.tiff'
    tifffile.imwrite(path, np.full((32, 48, 3), 32000, np.uint16), photometric='rgb')
    monkeypatch.setattr(api, 'SETS', {'e' * 16: {'paths': [path], 'kind': 'upload'}})
    monkeypatch.setattr(resolution, 'model_status', lambda: {'runtime_installed': False, 'items': []})
    client = TestClient(api.app)
    response = client.get('/api/import/' + 'e' * 16 + '/check', params={'method': 'super_resolution', 'parameters': '{"sr_stage":"prepare"}'})
    assert response.status_code == 200, response.text
    assert response.json()['errors'] == []
    from photorecipelab.sample_packs import entry, requirements
    assert requirements(entry('lily-focus'), 'super_resolution', {'sr_stage': 'prepare'}) == []
    assert requirements(entry('lily-focus'), 'super_resolution', {'sr_strength': 0}) == []
    monkeypatch.setattr(resolution, 'model_status', lambda: {'runtime_installed': True, 'items': [
        {'scale': 2, 'installed': True, 'url': 'https://example.org/x2'},
        {'scale': 4, 'installed': False, 'url': 'https://example.org/x4'}]})
    dependencies = requirements(entry('lily-focus'), 'super_resolution', {'sr_scale': '4'})
    assert dependencies[-1]['name'] == 'EDSR 4× 权重' and not dependencies[-1]['available']


def test_cancel_input_freeze_does_not_publish_manifest(tmp_path):
    path = tmp_path / 'photo.tiff'
    tifffile.imwrite(path, np.full((32, 48, 3), 32000, np.uint16), photometric='rgb')
    def cancel(message):
        if message == '保存待确认超分辨率输入': raise WorkflowCancelled()
    with task_context(cancel), pytest.raises(WorkflowCancelled):
        run_workflow('super_resolution', [path], tmp_path / 'out', 0, parameters={'sr_stage': 'prepare'})
    assert not (tmp_path / 'out/manifest.json').exists()
