import hashlib
import json
from pathlib import Path

import cv2
import numpy as np
import pytest
import tifffile
from fastapi.testclient import TestClient
from PIL import Image

from photorecipelab import resolution
from photorecipelab.operations import WorkflowError, run_workflow
from photorecipelab.task_control import WorkflowCancelled, task_context


def test_fixed_weights_integrity_and_no_network_during_processing(tmp_path, monkeypatch):
    monkeypatch.setenv('PRL_SR_MODEL_ROOT', str(tmp_path))
    item = resolution.model_entry(2)
    with pytest.raises(WorkflowError, match='安装并校验'):
        resolution.verified_model(2)
    # Same length cannot bypass the digest validation.
    (tmp_path / item['name']).write_bytes(b'0' * item['bytes'])
    with pytest.raises(WorkflowError, match='安装并校验'):
        resolution.verified_model(2)
    data = b'fixed test model'
    monkeypatch.setattr(resolution, 'model_entry', lambda _: {
        **item, 'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()})
    (tmp_path / item['name']).write_bytes(data)
    assert resolution.verified_model(2)[0].read_bytes() == data


@pytest.mark.parametrize('scale', [2, 4])
def test_full_context_tiles_match_whole_network_and_cancel(scale):
    torch = pytest.importorskip('torch')
    previous = torch.get_num_threads()
    torch.set_num_threads(2)
    try:
        torch.manual_seed(37)
        model = resolution.build_edsr(scale).eval()
        standard = resolution.build_edsr(scale, cpu_stripe=0).eval()
        standard.load_state_dict(model.state_dict())
        rgb = np.random.default_rng(37).random((137, 149, 3), dtype=np.float32)
        original = rgb.copy()
        with torch.inference_mode():
            full = standard(torch.from_numpy(rgb.transpose(2, 0, 1).copy()).unsqueeze(0) * 255.)
        expected = full[0].permute(1, 2, 0).numpy() / 255.
        tiled = resolution.tiled_inference(rgb, model, scale, 48, 'cpu')
        np.testing.assert_allclose(tiled, expected, atol=2e-6, rtol=2e-5)
        np.testing.assert_array_equal(rgb, original)
        calls = []
        def cancel(message):
            calls.append(message)
            if len(calls) == 2:
                raise WorkflowCancelled('cancel')
        with task_context(cancel), pytest.raises(WorkflowCancelled):
            resolution.tiled_inference(rgb, model, scale, 48, 'cpu')
        assert len(calls) == 2
    finally:
        torch.set_num_threads(previous)


def test_high_bit_depth_export_uses_float_colour_and_preserves_original(tmp_path, monkeypatch):
    torch = pytest.importorskip('torch')
    from photorecipelab.editing import srgb_profile
    source = tmp_path / 'source.tiff'
    a = np.linspace(12000, 13000, 48*64*3, dtype=np.uint16).reshape(48, 64, 3)
    tifffile.imwrite(source, a, photometric='rgb', iccprofile=srgb_profile())
    original = source.read_bytes()
    item = resolution.model_entry(2)
    monkeypatch.setattr(resolution, 'verified_model', lambda _: (tmp_path / 'test.pt', item))
    monkeypatch.setattr(resolution, 'build_edsr', lambda _: torch.nn.Identity())
    monkeypatch.setattr(torch, 'load', lambda *a, **kw: {})
    def infer(rgb, *args):
        # Hundreds of levels within four 8-bit bins must reach inference.
        assert np.unique(rgb).size > 500
        return cv2.resize(rgb, (128, 96), interpolation=cv2.INTER_LANCZOS4) + .02
    monkeypatch.setattr(resolution, 'tiled_inference', infer)
    result = run_workflow('super_resolution', [source], tmp_path / 'out', 0,
                          parameters={'sr_backend': 'cpu'}, auto_align=True, auto_crop=True)
    output = tmp_path / 'out/super_resolution.tiff'
    with tifffile.TiffFile(output) as t:
        assert t.asarray().dtype == np.uint16 and t.asarray().shape == (96, 128, 3)
        assert t.pages[0].tags['InterColorProfile'].value == srgb_profile()
        assert np.unique(t.asarray()).size > 500
        expected = cv2.resize(a.astype(np.float32) / 65535, (128, 96), interpolation=cv2.INTER_LANCZOS4) + .018
        np.testing.assert_allclose(t.asarray().astype(np.float32)/65535, expected, atol=2/65535)
    report = json.loads((tmp_path / 'out/resolution_report.json').read_text(encoding='utf8'))
    assert report['source']['source_bit_depth'] == 16
    assert report['output_size'] == [128, 96] and report['working_bit_depth'] == 32 and report['strength'] == .9
    assert result['auto_align'] is False and result['auto_crop'] is False
    assert source.read_bytes() == original


def test_input_count_budget_and_api_contract(tmp_path, monkeypatch):
    from photorecipelab.app import app
    with pytest.raises(WorkflowError, match='一张'):
        run_workflow('super_resolution', [Path('a.jpg'), Path('b.jpg')], tmp_path)
    with pytest.raises(WorkflowError, match='100 MP'):
        resolution.check_output_budget(5000, 6000, 2, 192)
    monkeypatch.setattr(resolution.psutil, 'virtual_memory', lambda: type('Memory', (), {'available': 1, 'total': 1})())
    with pytest.raises(WorkflowError, match='内存'):
        resolution.check_output_budget(48, 64, 2, 192)
    with pytest.raises(WorkflowError, match='FITS'):
        resolution.super_resolve(Path('raw.fits'), tmp_path)
    client = TestClient(app)
    response = client.get('/api/resolution/models')
    assert response.status_code == 200
    assert {m['scale'] for m in response.json()['items']} == {2, 4}
    assert all(len(m['sha256']) == 64 for m in response.json()['items'])
    catalog = client.get('/api/catalog').json()
    entry = next(m for m in catalog if m['id'] == 'super_resolution')
    assert entry['single_frame'] and not entry['supports_registration']


def test_zero_strength_skips_missing_runtime_weights_and_inference(tmp_path, monkeypatch):
    import builtins
    original_import = builtins.__import__
    def without_torch(name, *args, **kwargs):
        if name == 'torch' or name.startswith('torch.'):
            raise ImportError('no optional runtime')
        return original_import(name, *args, **kwargs)
    def unexpected(*args, **kwargs):
        pytest.fail('Zero strength must not load a model or infer')
    monkeypatch.setattr(builtins, '__import__', without_torch)
    monkeypatch.setattr(resolution, 'verified_model', unexpected)
    monkeypatch.setattr(resolution, 'tiled_inference', unexpected)
    photo = tmp_path/'photo.png'
    rgb = np.random.default_rng(9).integers(30, 180, (48, 64, 3), dtype=np.uint8)
    Image.fromarray(rgb).save(photo)
    result = run_workflow('super_resolution', [photo], tmp_path/'out', 0,
                          parameters={'sr_strength': 0, 'sr_backend': 'cuda'})
    report = json.loads((tmp_path/'out/resolution_report.json').read_text(encoding='utf8'))
    assert report['model_inference'] is False and report['model'] is None and report['torch_version'] is None
    assert report['inference_seconds'] == 0 and report['mean_absolute_difference_to_lanczos'] == 0
    assert result['execution_backend'] == 'OpenCV CPU'
    np.testing.assert_array_equal(np.asarray(Image.open(tmp_path/'out/super_resolution.png')),
                                  np.asarray(Image.open(tmp_path/'out/interpolation.png')))
    expected = cv2.resize(rgb.astype(np.float32)/255, (128, 96), interpolation=cv2.INTER_LANCZOS4)
    np.testing.assert_allclose(tifffile.imread(tmp_path/'out/super_resolution.tiff').astype(np.float32)/65535,
                               np.clip(expected, 0, 1), atol=2/65535)
