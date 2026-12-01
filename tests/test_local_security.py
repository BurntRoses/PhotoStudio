from fastapi.testclient import TestClient
from photorecipelab.app import app


def test_cross_site_form_post_rejected():
    client=TestClient(app)
    r=client.post('/api/demo/moon',headers={'origin':'https://unrelated.example'})
    assert r.status_code==403
    assert '本地服务' in r.json()['detail']


def test_cross_site_fetch_metadata_rejected():
    client=TestClient(app)
    r=client.post('/api/demo/moon',headers={'sec-fetch-site':'cross-site'})
    assert r.status_code==403


def test_local_origin_and_cli_remain_supported():
    client=TestClient(app)
    r=client.post('/api/run',json={'batch_id':'invalid','method':'hdr_fusion'},headers={'origin':'http://127.0.0.1:8765'})
    assert r.status_code!=403
    r=client.post('/api/run',json={'batch_id':'invalid','method':'hdr_fusion'})
    assert r.status_code!=403


def test_disallow_origin_null():
    r=TestClient(app).post('/api/demo/moon',headers={'origin':'null'})
    assert r.status_code==403
