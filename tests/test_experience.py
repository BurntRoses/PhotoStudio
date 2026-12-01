"""Curated examples, truthful progress metadata and managed desktop lifecycle."""
import asyncio
import hashlib
import importlib
import json
import socket
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from photorecipelab.asset_store import AssetStore
from photorecipelab.desktop import EngineProcess
from photorecipelab.progress import progress_detail


def test_example_license_and_bundled_integrity():
    module = importlib.import_module('photorecipelab.app')
    items = module._example_catalog()
    assert len(items) == 4
    for item in items:
        path = module.STUDIO_ROOT / 'assets' / 'examples' / item['file']
        assert hashlib.sha256(path.read_bytes()).hexdigest() == item['sha256']
        assert item['license'] in {'Public domain','CC BY-SA 3.0','CC BY-SA 4.0'}
        assert item['author'] and item['source'].startswith('https://commons.wikimedia.org/')
        assert item['license_url'].startswith('https://')
        assert item['method'] in module.WORKFLOWS
        assert max(item['size']) <= 2400


def test_example_import_idempotency_restore_and_origin(tmp_path, monkeypatch):
    module = importlib.import_module('photorecipelab.app')
    store = AssetStore(tmp_path)
    monkeypatch.setattr(module, 'ASSETS', store)
    uploads=tmp_path/'uploads';uploads.mkdir()
    monkeypatch.setattr(module,'UPLOADED',uploads)
    client = TestClient(module.app)
    catalog = client.get('/api/examples').json()['items']
    assert len(catalog) == 4
    first = client.post('/api/examples/portrait/import').json()
    asset_id = first['item']['id']
    store.trash([asset_id], True)
    again = client.post('/api/examples/portrait/import').json()
    assert again['item']['id'] == asset_id and not again['item']['trashed']
    assert client.get('/api/assets/' + asset_id).json()['attribution']['author'] == first['example']['author']
    assert client.get('/api/assets').json()['total'] == 0
    batch = client.post('/api/assets/batches', json={'asset_ids':[asset_id]}).json()
    assert batch['asset_ids'] == [asset_id]
    assert client.get('/api/import/'+batch['batch_id']+'/preview/0?edge=160').status_code == 200
    assert client.post('/api/examples/not-a-sample/import').status_code == 404
    assert client.post('/api/examples/portrait/import', headers={'origin':'https://example.org'}).status_code == 403
    assert client.get(catalog[0]['download_url']).status_code == 200


@pytest.mark.parametrize('status,message,phase',[
    ('queued','已加入队列','queued'), ('running','读取素材 · portrait.jpg','decode'),
    ('running','解码与合成 2/4','decode'), ('running','配准 3/5','align'),
    ('running','执行图像处理','process'), ('running','写入并校验 16 位输出','write'),
    ('finished','处理完成','finished'), ('cancelled','已取消','cancelled'),
])
def test_progress_phase_and_scope(status,message,phase):
    data=progress_detail(status,message)
    assert data['phase'] == phase
    assert 'percent' not in data and 'eta' not in data
    if '/' in message:
        assert data['scope'] == 'stage' and data['current'] <= data['total']


def test_invalid_progress_counts_are_indeterminate():
    assert 'total' not in progress_detail('running','读取 5/0')
    assert 'total' not in progress_detail('running','读取 8/5')


def test_event_stream_only_emits_changed_public_job_state(monkeypatch):
    module = importlib.import_module('photorecipelab.app')
    job={'id':'a'*16,'revision':1,'status':'running','progress':'执行图像处理','settings':{'private':'not streamed'}}
    monkeypatch.setattr(module,'JOBS',{job['id']:job})
    class Request:
        async def is_disconnected(self): return False
    async def exercise():
        response=await module.job_events(Request())
        iterator=response.body_iterator
        assert 'event: connected' in await anext(iterator)
        payload=await anext(iterator)
        assert 'event: jobs' in payload and 'not streamed' not in payload
        job['revision']=2;job['status']='finished'
        assert 'finished' in await anext(iterator)
        await iterator.aclose()
    asyncio.run(exercise())


def test_desktop_never_reuses_busy_listener(tmp_path):
    with socket.socket() as listener:
        listener.bind(('127.0.0.1',0)); listener.listen()
        engine=EngineProcess(listener.getsockname()[1],tmp_path)
        with pytest.raises(RuntimeError,match='已被占用'): engine.start()
        assert engine.process is None
        assert listener.fileno() >= 0


def test_desktop_engine_lifecycle(tmp_path,monkeypatch):
    monkeypatch.setenv('PRL_WORKSPACE',str(tmp_path/'workspace'))
    monkeypatch.setenv('http_proxy','http://127.0.0.1:9')
    monkeypatch.setenv('HTTP_PROXY','http://127.0.0.1:9')
    monkeypatch.setenv('no_proxy','')
    monkeypatch.setenv('NO_PROXY','')
    with socket.socket() as probe:
        probe.bind(('127.0.0.1',0));port=probe.getsockname()[1]
    engine=EngineProcess(port,tmp_path/'host')
    try:
        engine.start()
        assert engine.read('api/system')['desktop_session'] == engine.session
        assert engine.read('api/catalog')
        assert engine.read('api/examples')['items']
    finally: engine.stop()
    assert engine.process.poll() is not None and engine.log is None


def test_desktop_engine_exits_after_owner_termination(tmp_path):
    import httpx
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0)); port = probe.getsockname()[1]
    source = """
import sys,time
from pathlib import Path
from photorecipelab.desktop import EngineProcess
engine=EngineProcess(int(sys.argv[1]),Path(sys.argv[2]))
engine.start()
print('READY',flush=True)
time.sleep(60)
"""
    process = subprocess.Popen([sys.executable, '-u', '-c', source, str(port), str(tmp_path / 'host')],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        env={**os.environ, 'PRL_WORKSPACE':str(tmp_path / 'workspace')})
    try:
        assert process.stdout.readline().strip() == 'READY'
        with httpx.Client(trust_env=False, timeout=1) as client:
            assert client.get(f'http://127.0.0.1:{port}/api/system').status_code == 200
            process.terminate()
            process.wait(timeout=5)
            deadline = time.monotonic() + 12
            while time.monotonic() < deadline:
                try:
                    client.get(f'http://127.0.0.1:{port}/api/system')
                except httpx.TransportError:
                    break
                time.sleep(.1)
            else:
                pytest.fail('Engine survived its terminated owner')
    finally:
        if process.poll() is None:
            process.kill()
        process.wait(timeout=5)
