"""V0.9 Studio UI contract and workflow affordances."""
from pathlib import Path
import re
from fastapi.testclient import TestClient
from photorecipelab.app import app

ASSETS=Path(__file__).parents[1]/'photorecipelab'/'static'


def test_studio_has_distinct_workflow_panels():
    page=TestClient(app).get('/legacy')
    assert page.status_code==200
    text=page.text
    for item in ('panel-capture','panel-preprocess','panel-params','panel-output','work-progress','console-dock','empty-import'):
        assert f'id="{item}"' in text
    assert text.count('id="registration-section"')==1
    assert 'class="console-dock collapsed"' in text
    assert 'canvas-rulers' not in text


def test_workstation_controls_have_real_handlers():
    html=(ASSETS/'studio.html').read_text(encoding='utf-8')
    script=(ASSETS/'studio.js').read_text(encoding='utf-8')
    ids=set(re.findall(r'\bid="([\w-]+)"',html))
    ref=set(re.findall(r"\$\('([\w-]+)'\)",script))
    assert ref <= ids, ref-ids
    assert 'configureResizers' in script
    assert 'setFocusMode' in script
    assert 'setDockOpen' in script
    assert 'setResponsivePanels' in script
    assert "canvas.addEventListener('drop'" in script
    assert "k==='compare'?comparable" in script


def test_accessibility_and_mobile_layout_contract():
    html=(ASSETS/'studio.html').read_text(encoding='utf-8')
    css=(ASSETS/'studio.css').read_text(encoding='utf-8')
    assert 'aria-label="调整左侧面板宽度"' in html
    assert 'aria-label="调整右侧面板宽度"' in html
    assert 'aria-expanded="false"' in html
    assert ':focus-visible' in css
    assert '@media(max-width:640px)' in css
    assert 'prefers-reduced-motion' in css
    assert 'studio.css' in html and 'studio.js' in html


def test_backend_module_count_unchanged():
    client=TestClient(app)
    assert len(client.get('/api/catalog').json())==26
    assert client.get('/static/studio.js').status_code==200
    assert client.get('/static/studio.css').status_code==200
