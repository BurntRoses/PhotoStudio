"""Static guard rails for the interactive interface (no browser required)."""
import re
from pathlib import Path
from fastapi.testclient import TestClient
from photorecipelab.app import app

ROOT = Path(__file__).parents[1]
STATIC = ROOT / 'photorecipelab' / 'static'


def test_v3_serves_offline_animation_renderer():
    web = TestClient(app)
    doc = web.get('/legacy').text
    assert 'animations.js' in doc
    assert 'main-animation' in doc
    assert 'animate-progress' in doc
    assert 'animate-toggle' in doc
    assert '载入练习素材' in doc
    assert web.get('/static/animations.js').status_code == 200
    assert web.get('/static/style.css').status_code == 200


def test_each_recipe_has_unique_animation_scene():
    scripts = (STATIC / 'animations.js').read_text(encoding='utf-8')
    catalog = TestClient(app).get('/api/catalog').json()
    assert len(catalog) == 26
    for item in catalog:
        if item['id'] not in {'photo_cull', 'deblur', 'precision_average', 'develop', 'astro_stack', 'super_resolution'}:
            assert re.search(r'\b' + re.escape(item['id']) + r'\b', scripts)
    assert 'prefers-reduced-motion' in scripts
    assert 'IntersectionObserver' in scripts


def test_ui_bindings_and_content_safety():
    html = (STATIC / 'studio.html').read_text(encoding='utf-8')
    script = (STATIC / 'studio.js').read_text(encoding='utf-8')
    ids = set(re.findall(r'\bid="([\w-]+)"', html))
    required = set(re.findall(r"\$\('([\w-]+)'\)", script))
    assert not (required - ids), required - ids
    assert 'esc =' in script
    assert 'main-animation' in html
    assert '参考图库' in html and '/api/materials/search' in script
    assert 'data-scene' in html
    assert not re.search(r'<(?:img|canvas)[^>]*emoji',html)
