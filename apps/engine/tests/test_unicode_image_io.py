"""Unicode workspaces must preserve pixels and durable confirmation stages."""
import hashlib
import importlib
import json
import time

import cv2
import numpy as np
import pytest
import tifffile
from fastapi.testclient import TestClient

from photorecipelab.image_io import imread, imwrite
from photorecipelab.operations import WorkflowError, _write


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    from photorecipelab import image_io
    folder = tmp_path / '中文 工作区 é 🌕'
    folder.mkdir()
    # Exercise this even on macOS/Linux, where OpenCV accepts Unicode paths.
    def forbidden(*args, **kwargs):
        pytest.fail('a filename reached OpenCV filesystem I/O')
    monkeypatch.setattr(cv2, 'imread', forbidden)
    monkeypatch.setattr(cv2, 'imwrite', forbidden)
    monkeypatch.setattr(image_io, '_NATIVE_UNICODE_PATHS', False)
    return folder


def test_native_supported_paths_keep_streaming_io(tmp_path, monkeypatch):
    from photorecipelab import image_io
    monkeypatch.setattr(image_io, '_NATIVE_UNICODE_PATHS', True)
    image = np.full((20, 30, 3), (10, 20, 90), np.uint8)
    def no_buffer(*args, **kwargs):
        pytest.fail('native-capable filesystem path should not allocate an encoded buffer')
    monkeypatch.setattr(cv2, 'imencode', no_buffer)
    monkeypatch.setattr(cv2, 'imdecode', no_buffer)
    path = tmp_path / 'native.png'
    assert imwrite(path, image)
    np.testing.assert_array_equal(imread(path), image)


@pytest.mark.parametrize('extension,dtype,channels', [
    ('.PNG', np.uint8, 1), ('.png', np.uint8, 3), ('.png', np.uint8, 4),
    ('.png', np.uint16, 1), ('.png', np.uint16, 3), ('.tiff', np.uint16, 3),
])
def test_lossless_codec_depth_and_channel_order(workspace, extension, dtype, channels):
    shape = (37, 53) if channels == 1 else (37, 53, channels)
    image = np.random.default_rng(95).integers(0, np.iinfo(dtype).max, shape, dtype=dtype)
    source = workspace / ('原片' + extension)
    ok, encoded = cv2.imencode(extension.lower(), image)
    assert ok
    source.write_bytes(encoded.tobytes())
    np.testing.assert_array_equal(imread(source, cv2.IMREAD_UNCHANGED), image)
    output = workspace / ('输出' + extension)
    _write(output, image)
    actual = cv2.imdecode(np.frombuffer(output.read_bytes(), np.uint8), cv2.IMREAD_UNCHANGED)
    assert actual.dtype == dtype
    np.testing.assert_array_equal(actual, image)


def test_jpeg_parameters_and_read_flags(workspace):
    image = np.random.default_rng(96).integers(0, 255, (80, 100, 3), dtype=np.uint8)
    params = [cv2.IMWRITE_JPEG_QUALITY, 85]
    ok, expected = cv2.imencode('.jpg', image, params)
    assert ok
    path = workspace / '预览.jpg'
    assert imwrite(path, image, params)
    assert path.read_bytes() == expected.tobytes()
    np.testing.assert_array_equal(imread(path, cv2.IMREAD_GRAYSCALE),
                                  cv2.imdecode(expected, cv2.IMREAD_GRAYSCALE))


def test_unreadable_inputs_and_output_failure(workspace):
    assert imread(workspace / '没有.png') is None
    path = workspace / '损坏.png'
    for data in [b'', b'not an image']:
        path.write_bytes(data)
        assert imread(path) is None
    # A directory at the requested file path deterministically fails on all OSes.
    directory = workspace / '目录.png'
    directory.mkdir()
    with pytest.raises(WorkflowError, match='无法写入结果'):
        _write(directory, np.zeros((20, 20, 3), np.uint8))


def test_16bit_png_editing_keeps_native_precision(workspace):
    from photorecipelab.editing import read_working, srgb_to_linear
    bgr = np.random.default_rng(97).integers(0, 65535, (32, 40, 3), dtype=np.uint16)
    path = workspace / '高位深.png'
    path.write_bytes(cv2.imencode('.png', bgr)[1].tobytes())
    rgb, meta = read_working(path)
    assert meta['source_bit_depth'] == 16
    np.testing.assert_allclose(rgb, srgb_to_linear(bgr[..., ::-1].astype(np.float32) / 65535), atol=1e-7)


def test_precision_bundle_in_unicode_workspace(workspace):
    from photorecipelab.precision import precision_average
    image = np.random.default_rng(98).integers(0, 65535, (48, 64, 3), dtype=np.uint16)
    paths = []
    for i in range(3):
        path = workspace / f'线性原片-{i}.tiff'
        tifffile.imwrite(path, image[..., ::-1], photometric='rgb')
        paths.append(path)
    output = workspace / '高位深结果'
    precision_average(paths, output, assume_linear_tiff=True)
    actual = tifffile.imread(output / 'linear_average_16bit.tiff')
    np.testing.assert_array_equal(actual, image[..., ::-1])
    manifest = json.loads((output / 'precision_checksums.json').read_text(encoding='utf8'))
    for name, digest in manifest['sha256'].items():
        assert hashlib.sha256((output / name).read_bytes()).hexdigest() == digest


def finished(client, job):
    for _ in range(500):
        state = client.get('/api/jobs/' + job).json()
        if state['status'] in {'finished', 'failed', 'cancelled'}:
            assert state['status'] == 'finished', state
            return state
        time.sleep(.01)
    pytest.fail('Unicode workspace job did not finish')


def test_api_preview_registration_crop_confirm_and_focus(workspace, monkeypatch):
    api = importlib.import_module('photorecipelab.app')
    for name in ('UPLOADED', 'OUTPUTS'):
        directory = workspace / name.lower()
        directory.mkdir()
        monkeypatch.setattr(api, name, directory)
    for name in ('SETS', 'JOBS', 'FUTURES'):
        monkeypatch.setattr(api, name, {})
    batch = '0123456789abcdef'
    source = api.UPLOADED / batch
    source.mkdir()
    base = np.random.default_rng(99).integers(10, 235, (128, 160, 3), dtype=np.uint8)
    paths = []
    for i in range(3):
        path = source / f'原片-{i}.png'
        path.write_bytes(cv2.imencode('.png', base)[1].tobytes())
        paths.append(path)
    hashes = [hashlib.sha256(p.read_bytes()).hexdigest() for p in paths]
    api.SETS[batch] = {'paths': paths, 'kind': 'upload'}
    try:
        with TestClient(api.app) as client:
            response = client.get(f'/api/import/{batch}/preview/0?edge=160')
            assert response.status_code == 200, response.text
            assert cv2.imdecode(np.frombuffer(response.content, np.uint8), cv2.IMREAD_COLOR).shape == base.shape
            response = client.post('/api/reviews', json={'batch_id': batch, 'method': 'focus', 'max_edge': 160})
            assert response.status_code == 200, response.text
            review = response.json()['job_id']
            finished(client, review)
            state = client.get('/api/reviews/' + review).json()
            assert state['stage'] == 'awaiting_registration_confirmation'
            response = client.post(f'/api/reviews/{review}/confirm',
                                   json={'stage': 'registration', 'revision': state['revision']})
            assert response.status_code == 200, response.text
            response = client.post(f'/api/reviews/{review}/crop',
                                   json={'revision': response.json()['revision'], 'rect': [8, 8, 140, 110]})
            assert response.status_code == 200, response.text
            finished(client, review)
            aligned = imread(api.OUTPUTS / review / 'aligned/0000.png')
            cropped = imread(api.OUTPUTS / review / 'cropped/0000.png')
            np.testing.assert_array_equal(cropped, aligned[8:118, 8:148])
            api.JOBS.clear()  # Reload the durable confirmation record.
            state = client.get('/api/reviews/' + review).json()
            response = client.post(f'/api/reviews/{review}/confirm',
                                   json={'stage': 'crop', 'revision': state['revision']})
            assert response.status_code == 200, response.text
            response = client.post('/api/run', json={'batch_id': response.json()['prepared_batch_id'],
                                                     'method': 'focus', 'max_edge': 160})
            assert response.status_code == 200, response.text
            result = finished(client, response.json()['job_id'])['result']
            assert result['auto_align'] is False and result['auto_crop'] is False
            assert result['preparation']['crop_rect'] == [8, 8, 140, 110]
        assert [hashlib.sha256(p.read_bytes()).hexdigest() for p in paths] == hashes
    finally:
        for future in list(api.FUTURES.values()):
            future.result(timeout=10)


def test_panorama_confirmed_crop_in_unicode_workspace(workspace):
    from photorecipelab.panorama_review import preparation_receipt, crop_confirmed
    image = np.random.default_rng(100).integers(0, 255, (80, 120, 3), dtype=np.uint8)
    _write(workspace / 'panorama_full.png', image)
    _write(workspace / 'panorama_valid_mask.png', np.full(image.shape[:2], 255, np.uint8))
    receipt = preparation_receipt(workspace, 'panorama_full.png', image.shape)
    target = workspace / '确认裁切'
    result = crop_confirmed(workspace, receipt, [8, 6, 90, 60], target, 'test')
    np.testing.assert_array_equal(imread(target / 'panorama.png'), image[6:66, 8:98])
    assert result['panorama_crop']['geometry_recomputed'] is False


def test_motion_confirmation_in_unicode_workspace(workspace):
    from photorecipelab.operations import run_workflow
    from photorecipelab.motion_review import composite_confirmed
    paths = []
    for i in range(7):
        image = np.full((80, 180, 3), 75, np.uint8)
        image[20:40, 5+24*i:25+24*i] = (210, 150, 180)
        path = workspace / f'运动-{i}.png'
        path.write_bytes(cv2.imencode('.png', image)[1].tobytes())
        paths.append(path)
    preview = workspace / '主体预览'
    result = run_workflow('motion_trail', paths, preview, auto_align=False, auto_crop=False,
                          parameters={'motion_stage': 'preview'})
    for path in paths:
        path.unlink()
    target = workspace / '已确认主体'
    confirmed = composite_confirmed(preview, result['motion_preparation'], [3], target, 'test')
    image = imread(target / 'motion_composite.png')
    assert np.all(image[25, 10] == 75) and np.any(image[25, 85] > 75)
    assert confirmed['motion_confirmation']['segmentation_recomputed'] is False


def test_channel_plate_extraction_in_unicode_workspace(workspace):
    from photorecipelab.sample_installer import extract_channel_plate
    # Known-value fixture verifies B/G/R panel order and integer cropping.
    panels = [np.full((60, 80), value, np.uint8) for value in (20, 90, 170)]
    source = workspace / '分色扫描.tiff'
    source.write_bytes(cv2.imencode('.tiff', np.concatenate(panels))[1].tobytes())
    extract_channel_plate(source, workspace, {'border': 2, 'output': '示例.png'})
    expected = np.empty((56, 76, 3), np.uint8)
    expected[:] = (20, 90, 170)
    np.testing.assert_array_equal(imread(workspace / '示例.png'), expected)
