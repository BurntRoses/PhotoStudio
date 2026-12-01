"""Preview display parity and cancellable, restorable workstation jobs."""
import io
import threading

import cv2
import numpy as np
import tifffile
from fastapi.testclient import TestClient
from PIL import Image

import photorecipelab.app as engine
from photorecipelab.precision import _linear_to_srgb8
from photorecipelab.task_control import checkpoint


def png(value=80):
    output = io.BytesIO()
    Image.new('RGB', (48, 32), (value, value, value)).save(output, 'PNG')
    return output.getvalue()


def batch(client, count=2):
    response = client.post('/api/import', files=[
        ('files', (f'photo{i}.png', png(), 'image/png')) for i in range(count)])
    assert response.status_code == 200, response.text
    return response.json()['batch_id']


def start(client, token):
    response = client.post('/api/run', json={
        'batch_id': token, 'method': 'max', 'auto_align': False,
        'performance_mode': 'eco'})
    assert response.status_code == 200, response.text
    return response.json()['job_id']


def test_preview_linear_display_matches_result_and_bounds(tmp_path):
    rgb = np.zeros((200, 400, 3), dtype=np.uint16)
    rgb[:, :200] = (4096, 16384, 32768)
    rgb[:, 200:] = (60000, 8000, 1024)
    source = tmp_path / 'linear.tiff'
    tifffile.imwrite(source, rgb, photometric='rgb')
    client = TestClient(engine.app)
    token = client.post('/api/import', files=[
        ('files', ('linear.tiff', source.read_bytes(), 'image/tiff'))]).json()['batch_id']
    url = f'/api/import/{token}/preview/0'
    linear = client.get(url + '?edge=3200&linear=true')
    assert linear.status_code == 200, linear.text
    pixels = cv2.imdecode(np.frombuffer(linear.content, np.uint8), cv2.IMREAD_COLOR)
    reference = _linear_to_srgb8(np.ascontiguousarray(rgb[..., ::-1]))
    # JPEG chroma subsampling affects boundaries; flat interiors retain display values.
    assert np.max(np.abs(pixels[:, 20:180].astype(int) - reference[:, 20:180])) <= 3
    thumb = client.get(url + '?edge=160&linear=true')
    assert cv2.imdecode(np.frombuffer(thumb.content, np.uint8), 1).shape == (80, 160, 3)
    assert client.get(url + '?edge=159').status_code == 400
    assert client.get(url + '?edge=3201').status_code == 400
    assert client.get(f'/api/import/{token}/preview/1').status_code == 404
    assert source.read_bytes() == (engine.UPLOADED / token / '0000_linear.tiff').read_bytes()


def test_restore_batch_and_preview_after_frame_32():
    client = TestClient(engine.app)
    token = batch(client, 33)
    restored = client.get(f'/api/import/{token}').json()
    assert restored['count'] == 33
    assert restored['names'] == [f'photo{i}.png' for i in range(33)]
    assert 'paths' not in restored
    with engine.MUTEX:
        engine.SETS.pop(token)
    assert client.get(f'/api/import/{token}').json() == restored
    assert client.get(f'/api/import/{token}/preview/32?edge=160').status_code == 200
    assert client.get('/api/import/../../etc').status_code == 404


def test_cancel_running_cleans_outputs_and_retry_uses_original_settings(monkeypatch):
    client = TestClient(engine.app)
    entered, release = threading.Event(), threading.Event()

    def workflow(method, paths, dest, **kwargs):
        (dest / 'partial.png').write_bytes(b'incomplete')
        entered.set()
        assert release.wait(5)
        checkpoint()
        return {'outputs': ['partial.png']}

    monkeypatch.setattr(engine, 'run_workflow', workflow)
    token = batch(client)
    job = start(client, token)
    assert entered.wait(5)
    with engine.MUTEX:
        future = engine.FUTURES[job]
    try:
        cancelled = client.post(f'/api/jobs/{job}/cancel')
        assert cancelled.status_code == 200
        assert cancelled.json()['status'] == 'cancelling'
        # A cancel request is pending until the worker finishes its native step.
        assert client.get(f'/api/jobs/{job}').json()['status'] == 'running'
    finally:
        release.set()
    future.result(timeout=5)
    saved = client.get(f'/api/jobs/{job}').json()
    assert saved['status'] == 'cancelled'
    assert saved['result'] is None
    assert sorted(p.name for p in (engine.OUTPUTS / job).iterdir()) == ['job.json', 'process.log']
    assert client.get(f'/api/import/{token}').status_code == 200
    assert client.post(f'/api/jobs/{job}/cancel').status_code == 409
    retried = client.post(f'/api/jobs/{job}/retry').json()['job_id']
    with engine.MUTEX:
        retry_future = engine.FUTURES.get(retried)
    if retry_future:
        retry_future.result(timeout=5)
    result = client.get(f'/api/jobs/{retried}').json()
    assert result['status'] == 'finished'
    assert result['settings']['performance_mode'] == 'eco'
    assert not result.get('cancel_requested')


def test_cancel_queue_does_not_start_worker(monkeypatch):
    client = TestClient(engine.app)
    entered, release = threading.Event(), threading.Event()
    calls = []

    def workflow(method, paths, dest, **kwargs):
        calls.append(dest.name)
        entered.set()
        assert release.wait(5)
        return {'outputs': []}

    monkeypatch.setattr(engine, 'run_workflow', workflow)
    token = batch(client)
    first = start(client, token)
    assert entered.wait(5)
    with engine.MUTEX:
        future = engine.FUTURES[first]
    try:
        second = start(client, token)
        response = client.post(f'/api/jobs/{second}/cancel')
        assert response.status_code == 200
        assert response.json()['status'] == 'cancelled'
    finally:
        release.set()
    future.result(timeout=5)
    assert calls == [first]
    assert client.get(f'/api/jobs/{second}').json()['status'] == 'cancelled'


def test_cancel_preprocess_converts_inflight_error_and_cleans_outputs(monkeypatch):
    from photorecipelab import advanced

    client = TestClient(engine.app)
    entered, release = threading.Event(), threading.Event()

    def registration(paths, destination, **kwargs):
        (destination / 'partial.txt').write_text('partial')
        entered.set()
        assert release.wait(5)
        raise RuntimeError('cancelled native operation')

    monkeypatch.setattr(advanced, 'register_sequence', registration)
    token = batch(client)
    response = client.post('/api/preprocess', json={'batch_id': token})
    assert response.status_code == 200, response.text
    job = response.json()['job_id']
    assert entered.wait(5)
    with engine.MUTEX:
        future = engine.FUTURES[job]
    try:
        cancelled = client.post(f'/api/jobs/{job}/cancel')
        assert cancelled.status_code == 200
        assert cancelled.json()['status'] == 'cancelling'
    finally:
        release.set()
    future.result(timeout=5)

    saved = client.get(f'/api/jobs/{job}').json()
    assert saved['status'] == 'cancelled'
    assert saved['result'] is None
    assert sorted(p.name for p in (engine.OUTPUTS / job).iterdir()) == ['job.json', 'process.log']
