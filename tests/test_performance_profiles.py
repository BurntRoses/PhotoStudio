from fastapi.testclient import TestClient
import pytest
from photorecipelab.app import app
from photorecipelab.performance import PROFILES, device_capabilities, thread_count, apply_performance_mode


def test_capability_api_reports_actual_cpu_backend():
    r=TestClient(app).get('/api/performance')
    assert r.status_code==200
    data=r.json()
    assert data['gpu_acceleration'] is False
    assert data['backend']=='OpenCV CPU'
    assert data['logical_cpu_count'] >= 1
    assert set(data['profiles']) == set(PROFILES)
    assert all(1 <= v['threads'] <= data['logical_cpu_count'] for v in data['profiles'].values())


def test_resource_aware_thread_budget():
    assert thread_count('eco', 16, 32) == 2
    assert thread_count('balanced', 16, 32) == 4
    assert thread_count('performance', 16, 32) == 8
    assert thread_count('auto', 8, 6) == 2
    assert thread_count('performance', 8, 6) == 4
    assert thread_count('performance', 1, None) == 1
    with pytest.raises(ValueError): thread_count('CUDA',8,16)


def test_gcd_capabilities_use_system_thread_scheduling(monkeypatch):
    import cv2
    monkeypatch.setattr(cv2, 'getBuildInformation', lambda: '  Parallel framework: GCD\n')
    caps = device_capabilities.__wrapped__()
    assert caps['parallel_framework'] == 'GCD'
    assert caps['thread_control_supported'] is False


def test_ignored_thread_request_reports_backend_value(monkeypatch):
    import cv2
    import photorecipelab.performance as performance
    monkeypatch.setattr(performance, 'device_capabilities', lambda: {
        'logical_cpu_count': 10, 'memory_gb': 24,
        'parallel_framework': 'GCD', 'thread_control_supported': False,
    })
    monkeypatch.setattr(cv2, 'setNumThreads', lambda count: None)
    monkeypatch.setattr(cv2, 'getNumThreads', lambda: 10)
    result = apply_performance_mode('eco')
    assert result['requested_threads'] == 2
    assert result['threads'] == 10
    assert result['thread_limit_applied'] is False
    assert result['parallel_framework'] == 'GCD'


def test_performance_mode_applied_to_opencv_threads():
    import cv2
    original=cv2.getNumThreads()
    try:
        result=apply_performance_mode('eco')
        assert result['mode']=='eco'
        assert result['threads']==cv2.getNumThreads()
        assert result['backend']=='OpenCV CPU'
    finally:
        cv2.setNumThreads(original)


def test_unknown_policy_rejected_before_job_creation():
    from photorecipelab.app import _start
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as exc:
        _start('hdr_fusion',[],3200,24,performance_mode='unknown')
    assert exc.value.status_code==400


def test_themes_are_assets_not_fake_photo_outputs():
    from pathlib import Path
    root=Path(__file__).resolve().parents[1] / 'apps/studio-web'
    html=(root/'index.html').read_text(encoding='utf8')
    js=(root/'src/app.js').read_text(encoding='utf8')
    css=(root/'src/styles.css').read_text(encoding='utf8')
    assert 'id="focus-button"' not in html
    assert 'focus-mode' not in css
    assert 'id="theme-select"' in html
    assert 'value="system"' in html and 'value="light"' in html and 'value="dark"' in html
    assert 'photostudio.theme' in js
    assert 'performance_mode' in js
    assert 'inspector-open' in css
    assert '/studio-assets/assets/app-icon.svg' in html
    assert '<symbol id="aperture"' in html
    assert (root/'assets/app-icon.svg').exists()


def test_cpu_policy_survives_complete_api_job(tmp_path):
    import io, time
    from PIL import Image
    client=TestClient(app)
    image=Image.new('RGB', (112, 96), (90, 120, 140))
    buf=io.BytesIO(); image.save(buf, 'PNG')
    item=client.post('/api/import',files=[('files',('test.png',buf.getvalue(),'image/png'))])
    assert item.status_code==200,item.text
    batch=item.json()['batch_id']
    job=client.post('/api/run',json={
        'batch_id':batch,'method':'clahe','max_edge':1600,
        'performance_mode':'eco',
    })
    assert job.status_code==200,job.text
    id=job.json()['job_id']
    for _ in range(120):
        result=client.get(f'/api/jobs/{id}').json()
        if result['status'] in ('finished','failed'):break
        time.sleep(.05)
    assert result['status']=='finished',result
    assert result['result']['device_execution']['mode']=='eco'
    execution = result['result']['device_execution']
    assert execution['requested_threads'] <= 2
    assert execution['threads'] >= 1
    if execution['thread_limit_applied']:
        assert execution['threads'] <= 2
    assert any(f['url'].startswith('/outputs/') for f in result['result']['outputs'])
