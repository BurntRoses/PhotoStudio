"""Studio/engine contract is canonical; UI does not fork bounds and defaults."""
import json
import math
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from photorecipelab.app import app
from photorecipelab.parameters import get_parameter_schema, validate_parameters
from photorecipelab.operations import WORKFLOWS, WorkflowError

ROOT=Path(__file__).resolve().parents[1]


def test_api_schema_matches_backend_and_export():
    r=TestClient(app).get('/api/parameters')
    assert r.status_code==200
    methods=r.json()['methods']
    assert methods==get_parameter_schema()
    assert methods==json.loads((ROOT/'packages/contracts/parameters.json').read_text(encoding='utf8'))['methods']
    assert set(methods)<=set(WORKFLOWS)


def test_default_values_satisfy_same_validation_used_by_engine():
    for mid, specs in get_parameter_schema().items():
        params={s['key']:s['default'] for s in specs}
        assert validate_parameters(mid,params)==params
        for s in specs:
            assert len([x for x in specs if x['key']==s['key']])==1
            if s['type']=='number':
                assert s['min']<=s['default']<=s['max']
                assert s['step']>0
            else:
                assert s['default'] in {v['value'] for v in s['choices']}


@pytest.mark.parametrize('bad',[-1,float('nan'),float('inf'),True,'nope',None])
def test_rejects_bad_numeric_values(bad):
    with pytest.raises(WorkflowError):
        validate_parameters('moon',{'moon_fraction':bad})


def test_unknown_settings_cannot_be_silently_ignored():
    with pytest.raises(WorkflowError):
        validate_parameters('moon',{'surprise':3})


def test_studio_renders_parameters_from_api():
    js=(ROOT/'apps/studio-web/src/app.js').read_text(encoding='utf8')
    assert 'endpoints.parameters()' in js
    assert 'parameterControls(' in js
    for specs in get_parameter_schema().values():
        keys = {spec['key'] for spec in specs}
        for spec in specs:
            assert spec['help']
            if 'depends_on' in spec:
                assert spec['depends_on']['key'] in keys
    assert '/api/parameters' in (ROOT/'apps/studio-web/src/api.js').read_text(encoding='utf8')
    assert 'const CONFIG = {' not in js


def test_studio_media_previews_are_sandboxed():
    html=(ROOT/'apps/studio-web/index.html').read_text(encoding='utf8')
    assert 'id="result-video"' in html
    assert 'id="result-html"' in html
    assert 'sandbox="allow-scripts"' in html
    assert 'allow-same-origin' not in html
