"""Known-displacement geometry and durable RGB crop confirmation."""
import importlib
import json
import time

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from photorecipelab.channel_quality import align_rgb, translation_support
from photorecipelab.channel_review import crop_confirmed
from photorecipelab.image_io import imread, imwrite
from photorecipelab.operations import run_workflow


def texture(h=384, w=512):
    rng = np.random.default_rng(20261105)
    base = cv2.GaussianBlur(rng.uniform(20, 230, (h, w)).astype(np.float32), (0, 0), 2)
    return np.uint8(30+(base-base.min())/(base.max()-base.min())*180)


def offset(image, dx, dy):
    return cv2.warpAffine(image, np.float32([[1, 0, dx], [0, 1, dy]]), image.shape[1::-1],
                          borderMode=cv2.BORDER_REFLECT_101)


@pytest.mark.parametrize('dx,dy', [(3.4, -2.7), (-4.2, 5.65), (.35, -.25), (12.3, -11.4)])
@pytest.mark.parametrize('invert', [False, True])
def test_known_subpixel_and_cross_spectral_polarity(dx, dy, invert):
    base = texture()
    src = 255-base if invert else base
    image = cv2.merge([offset(src, dx, dy), base, base])
    output, _, report, mask = align_rgb(image, return_support=True)
    transform = report['channel_transforms'][0]
    assert np.linalg.norm([transform['dx']-dx, transform['dy']-dy]) < .12
    np.testing.assert_array_equal(output[:, :, 1], base)
    np.testing.assert_array_equal(mask == 255, translation_support(base.shape, transform['dx'], transform['dy']))


def test_zero_shift_different_colour_response_is_identity():
    base = texture()
    blue = np.uint8(255*(base.astype(np.float32)/255)**1.7)
    image = cv2.merge([blue, base, base])
    output, _, report, mask = align_rgb(image, return_support=True)
    np.testing.assert_array_equal(output, image)
    assert all(entry['method'] == 'identity' for entry in report['channel_transforms'])
    assert np.all(mask == 255)


def broad_structure(blur):
    rng = np.random.default_rng(773)
    image = np.zeros((512, 512), np.uint8)
    for _ in range(30):
        x, y = rng.integers(0, 512, 2)
        cv2.circle(image, (int(x), int(y)), int(rng.integers(10, 60)),
                   int(rng.integers(30, 240)), -1)
    return cv2.GaussianBlur(image, (0, 0), blur)


@pytest.mark.parametrize('blur', [2., 5., 10.])
@pytest.mark.parametrize('displacement', [.125, .25, .5, 1.])
def test_small_colour_fringe_is_not_hidden_by_high_feature_similarity(blur, displacement):
    base = broad_structure(blur)
    image = cv2.merge([offset(base, displacement, -displacement), base, base])
    output, _, report = align_rgb(image)
    transform = report['channel_transforms'][0]
    assert np.linalg.norm([transform['dx']-displacement, transform['dy']+displacement]) < .075
    before = np.mean((image[16:-16, 16:-16, 0].astype(np.float64)-base[16:-16, 16:-16])**2)
    after = np.mean((output[16:-16, 16:-16, 0].astype(np.float64)-base[16:-16, 16:-16])**2)
    assert after < before
    np.testing.assert_array_equal(output[:, :, 1:], image[:, :, 1:])


@pytest.mark.parametrize('blur', [2., 5., 10.])
def test_tonal_response_on_broad_edges_keeps_zero_motion_pixels(blur):
    base = broad_structure(blur)
    blue = np.uint8(np.clip(255*(base.astype(np.float64)/255)**1.7+.5, 0, 255))
    image = cv2.merge([blue, base, base])
    output, _, report = align_rgb(image)
    np.testing.assert_array_equal(output, image)
    assert all(transform['method'] == 'identity' for transform in report['channel_transforms'])


@pytest.mark.parametrize('dx,dy', [(0, 0), (.2, -.4), (3.3, 5.6), (-4.8, -7.2), (4., -3.), (39.9, -39.9)])
def test_support_matches_full_bilinear_warp_not_nearest(dx, dy):
    shape = (100, 140)
    matrix = np.float32([[1, 0, -dx], [0, 1, -dy]])
    truth = cv2.warpAffine(np.ones(shape, np.float32), matrix, shape[::-1], flags=cv2.INTER_LINEAR) >= 1-1e-6
    np.testing.assert_array_equal(translation_support(shape, dx, dy), truth)
    if dx == .2:
        nearest = cv2.warpAffine(np.ones(shape, np.uint8), matrix, shape[::-1], flags=cv2.INTER_NEAREST) > 0
        assert np.any(nearest & ~truth)


def test_reference_channel_choice_and_region_coordinates():
    base = texture(900, 1200)
    red = offset(base, 3.4, -2.7)
    # Different local motion outside the explicitly selected stable region.
    red[500:] = offset(base, -8, 6)[500:]
    image = cv2.merge([base, base, red])
    output, _, report = align_rgb(image, reference='blue', region=(.05, .05, .95, .45))
    np.testing.assert_array_equal(output[:, :, 0], base)
    shift = next(e for e in report['channel_transforms'] if e['channel'] == 'red')
    assert np.linalg.norm([shift['dx']-3.4, shift['dy']+2.7]) < .15
    assert report['region_xyxy'] == [60, 45, 1140, 405]
    assert all(x0 >= 60 and y0 >= 45 and x1 <= 1140 and y1 <= 405
               for x0, y0, x1, y1 in report['sampled_rectangles_xyxy'])


def test_large_native_image_has_bounded_estimation_and_correct_displacement(monkeypatch):
    base = texture(1200, 2000)
    original = cv2.findTransformECC
    sizes = []
    def bounded(reference, moving, *args):
        sizes.append(reference.shape)
        assert max(reference.shape) <= 512
        return original(reference, moving, *args)
    monkeypatch.setattr(cv2, 'findTransformECC', bounded)
    output, _, report = align_rgb(cv2.merge([offset(base, 4.35, -3.2), base, base]))
    assert output.shape == (1200, 2000, 3) and sizes
    shift = report['channel_transforms'][0]
    assert shift['consensus_patches'] >= 2
    assert np.linalg.norm([shift['dx']-4.35, shift['dy']+3.2]) < .12


@pytest.mark.parametrize('kwargs', [{'reference': 'none'}, {'feature': 'none'},
    {'region': (0, 0, .01, 1)}, {'region': (.8, 0, .2, 1)}, {'max_shift': float('nan')}])
def test_invalid_settings(kwargs):
    with pytest.raises(ValueError):
        align_rgb(cv2.merge([texture()]*3), **kwargs)


def test_unrelated_noise_is_rejected():
    rng = np.random.default_rng(31)
    with pytest.raises(ValueError, match='置信度|纹理'):
        align_rgb(rng.integers(0, 255, (256, 320, 3), dtype=np.uint8))


def test_inconsistent_local_shifts_require_region_selection():
    base = texture(512, 1536); red = base.copy()
    for x, shift in zip([0, 512, 1024], [-4, 2, 8]):
        red[:, x:x+512] = offset(base[:, x:x+512], shift, 1)
    with pytest.raises(ValueError, match='不同区域位移不一致'):
        align_rgb(cv2.merge([base, base, red]))


@pytest.fixture
def prepared(tmp_path):
    root = tmp_path/'中文 配准'; root.mkdir()
    base = texture(192, 256)
    source = root/'原片.png'
    assert imwrite(source, cv2.merge([offset(base, 3.4, -2.7), base, offset(base, -2.2, 1.3)]))
    folder = root/'preview'
    result = run_workflow('channel_align', [source], folder, max_edge=0)
    return source, folder, result


def test_confirmed_crop_reuses_pixels_after_source_removed(prepared, monkeypatch):
    source, folder, result = prepared
    source.unlink()
    from photorecipelab import channel_quality
    monkeypatch.setattr(channel_quality, 'align_rgb', lambda *a, **k: pytest.fail('no second alignment'))
    receipt = result['channel_preparation']; rect = receipt['suggested_crop_xywh']
    dest = folder.parent/'confirmed'
    confirmed = crop_confirmed(folder, receipt, rect, dest, 'test')
    x, y, w, h = rect
    np.testing.assert_array_equal(imread(dest/'rgb_aligned.png'), imread(folder/'rgb_aligned.png')[y:y+h, x:x+w])
    assert not confirmed['channel_crop']['geometry_recomputed']


@pytest.mark.parametrize('name', ['rgb_aligned.png', 'rgb_valid_mask.png', 'channel_residual.png',
                                  'rgb_crop_preview.jpg', 'rgb_registration_report.json'])
def test_changed_review_rejected(prepared, name):
    _, folder, result = prepared
    with (folder/name).open('ab') as handle: handle.write(b'changed')
    receipt = result['channel_preparation']
    with pytest.raises(ValueError, match='改变'):
        crop_confirmed(folder, receipt, receipt['suggested_crop_xywh'], folder.parent/'bad', 'test')


def done(client, job):
    for _ in range(300):
        state = client.get('/api/jobs/'+job).json()
        if state['status'] in {'finished', 'failed', 'cancelled'}: return state
        time.sleep(.01)
    pytest.fail('RGB crop did not finish')


def test_api_origin_integer_rect_restart_retry_and_bad_crop(prepared, monkeypatch):
    _, folder, result = prepared
    api = importlib.import_module('photorecipelab.app')
    monkeypatch.setattr(api, 'OUTPUTS', folder.parent)
    monkeypatch.setattr(api, 'JOBS', {}); monkeypatch.setattr(api, 'FUTURES', {})
    parent = '0123456789abcdef'; folder.rename(api.OUTPUTS/parent)
    (api.OUTPUTS/parent/'job.json').write_text(json.dumps(
        {'id': parent, 'method': 'channel_align', 'status': 'finished', 'result': result}), encoding='utf8')
    rect = result['channel_preparation']['suggested_crop_xywh']; url = f'/api/jobs/{parent}/channel-crop'
    with TestClient(api.app) as client:
        assert client.post(url, json={'rect': rect}, headers={'Origin': 'https://example.org'}).status_code == 403
        for bad in [[True, 4, 30, 30], [1.5, 4, 30, 30], [1, 2, 3]]:
            assert client.post(url, json={'rect': bad}).status_code == 422
        for bad in [[-1, 4, 30, 30], [0, 0, 256, 192], [8, 8, 10, 10]]:
            assert client.post(url, json={'rect': bad}).status_code == 409
        response = client.post(url, json={'rect': rect}); assert response.status_code == 200, response.text
        job = response.json()['job_id']; state = done(client, job)
        assert state['status'] == 'finished', state
        assert state['result']['channel_crop']['crop_rect'] == rect
        api.JOBS.clear()
        response = client.post(f'/api/jobs/{job}/retry'); assert response.status_code == 200, response.text
        assert done(client, response.json()['job_id'])['status'] == 'finished'
    for future in list(api.FUTURES.values()): future.result(timeout=10)


def test_cancel_does_not_publish_crop(prepared, monkeypatch):
    _, folder, result = prepared
    api = importlib.import_module('photorecipelab.app')
    from photorecipelab import channel_review
    monkeypatch.setattr(api, 'OUTPUTS', folder.parent)
    monkeypatch.setattr(api, 'JOBS', {}); monkeypatch.setattr(api, 'FUTURES', {})
    parent = '0123456789abcdef'; folder.rename(api.OUTPUTS/parent)
    (api.OUTPUTS/parent/'job.json').write_text(json.dumps(
        {'id': parent, 'method': 'channel_align', 'status': 'finished', 'result': result}), encoding='utf8')
    original = channel_review.crop_confirmed
    def cancelled(*args):
        data = original(*args)
        api.JOBS[args[3].name]['cancel_requested'] = True
        return data
    monkeypatch.setattr(channel_review, 'crop_confirmed', cancelled)
    with TestClient(api.app) as client:
        response = client.post(f'/api/jobs/{parent}/channel-crop',
                               json={'rect': result['channel_preparation']['suggested_crop_xywh']})
        assert response.status_code == 200
        child = response.json()['job_id']
        assert done(client, child)['status'] == 'cancelled'
        assert not (api.OUTPUTS/child/'rgb_aligned.png').exists()
        assert not (api.OUTPUTS/child/'manifest.json').exists()


def test_source_changed_during_processing_rejected(prepared, monkeypatch):
    source, folder, _ = prepared
    from photorecipelab import operations
    original = operations.read_image
    def changed(*args, **kwargs):
        image = original(*args, **kwargs)
        with source.open('ab') as handle: handle.write(b'changed')
        return image
    monkeypatch.setattr(operations, 'read_image', changed)
    with pytest.raises(operations.WorkflowError, match='原片已改变'):
        run_workflow('channel_align', [source], folder.parent/'changed', max_edge=0)


def test_queued_crop_rechecks_saved_pixels(prepared, monkeypatch):
    from concurrent.futures import Future
    _, folder, result = prepared
    api = importlib.import_module('photorecipelab.app')
    monkeypatch.setattr(api, 'OUTPUTS', folder.parent)
    monkeypatch.setattr(api, 'JOBS', {}); monkeypatch.setattr(api, 'FUTURES', {})
    parent = '0123456789abcdef'; folder.rename(api.OUTPUTS/parent)
    (api.OUTPUTS/parent/'job.json').write_text(json.dumps(
        {'id': parent, 'method': 'channel_align', 'status': 'finished', 'result': result}), encoding='utf8')
    pending = []
    class Delayed:
        def submit(self, *args): pending.append(args); return Future()
    monkeypatch.setattr(api, 'EXECUTOR', Delayed())
    with TestClient(api.app) as client:
        response = client.post(f'/api/jobs/{parent}/channel-crop',
                               json={'rect': result['channel_preparation']['suggested_crop_xywh']})
        assert response.status_code == 200
        child = response.json()['job_id']
        with (api.OUTPUTS/parent/'rgb_aligned.png').open('ab') as handle: handle.write(b'changed')
        function, *args = pending[0]; function(*args)
        state = client.get('/api/jobs/'+child).json()
        assert state['status'] == 'failed' and '改变' in state['error']
        assert not (api.OUTPUTS/child/'rgb_aligned.png').exists()
