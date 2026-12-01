"""The single frontend, API and module contracts must stay aligned."""
import json
from pathlib import Path

from fastapi.testclient import TestClient
from photorecipelab.app import app
from photorecipelab.catalog import get_catalog

ROOT = Path(__file__).resolve().parents[1]
STUDIO = ROOT / 'apps' / 'studio-web'


def test_single_frontend_and_legacy_compatibility():
    client = TestClient(app)
    assert client.get('/').status_code == 200
    assert '<title>PhotoStudio · 摄影后处理工具箱</title>' in client.get('/').text
    assert client.get('/legacy').status_code == 200
    assert client.get('/studio-assets/src/app.js').status_code == 200
    assert client.get('/studio-assets/src/styles.css').status_code == 200
    assert client.get('/api/catalog').status_code == 200
    assert client.get('/').headers['cache-control'] == 'no-cache'
    assert client.get('/studio-assets/src/professional.css').headers['cache-control'] == 'no-cache'


def test_unique_controls_and_stateful_frontend():
    html=(STUDIO/'index.html').read_text(encoding='utf8')
    js=(STUDIO/'src/app.js').read_text(encoding='utf8')
    import re
    ids=re.findall(r'\bid="([\w-]+)"',html)
    assert len(ids)==len(set(ids))
    used=set(re.findall(r"\$\('([\w-]+)'\)",js))
    assert used <= set(ids), used-set(ids)
    assert 'document.createElement' in js
    assert 'setupPreparation' in js and 'approvedPreparation' in js


def test_module_registry_matches_engine():
    registry=json.loads((ROOT/'packages/contracts/algorithms.json').read_text(encoding='utf8'))
    catalog=get_catalog()
    assert len(catalog)==26
    assert {m['id'] for m in registry['modules']} == {m['id'] for m in catalog}
    for module in registry['modules']:
        assert module['status'] in {'legacy-implemented','external-required'}
        assert module['min_photos']>=1
