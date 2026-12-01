import io
import time
from pathlib import Path
import pytest
import numpy as np
from PIL import Image
from fastapi.testclient import TestClient
from photorecipelab.app import app


def client():
    return TestClient(app)


def wait_for_job(web, job):
    for _ in range(500):
        data=web.get('/api/jobs/'+job).json()
        if data['status'] in ('finished','failed'):
            return data
        time.sleep(.03)
    pytest.fail('任务未及时结束')


def test_frontend_and_mac_features():
    c=client()
    assert c.get('/').status_code==200
    assert c.get('/static/style.css').status_code==200
    assert 'PhotoRecipe' in c.get('/static/main.js').text or 'Wikimedia Commons' in c.get('/static/main.js').text
    catalog=c.get('/api/catalog').json()
    assert len(catalog)==26
    assert all(len(item['tips'])==3 for item in catalog)
    assert 'colmap' in c.get('/api/system').json()


def test_demo_one_click_workflow():
    c=client()
    demo=c.post('/api/demo/median').json()
    token=demo['batch_id']
    pre=c.get(f'/api/import/{token}/check',params={'method':'median'}).json()
    assert pre['ready'] and pre['synthetic'] and pre['count']==8
    assert c.get(f'/api/import/{token}/preview/0').status_code==200
    job=c.post('/api/run',json={'batch_id':token,'method':'median'}).json()['job_id']
    finished=wait_for_job(c,job)
    assert finished['status']=='finished',finished
    assert c.get(finished['result']['outputs'][0]['url']).status_code==200


def test_multiple_demos_work():
    # Genuine execution, not mock success reports.
    c=client()
    for mode in ['hdr_fusion','moon','timeslice','focus','spin360']:
        token=c.post('/api/demo/'+mode).json()['batch_id']
        job=c.post('/api/run',json={'batch_id':token,'method':mode,'max_edge':900}).json()['job_id']
        result=wait_for_job(c,job)
        assert result['status']=='finished',(mode,result)
        if mode=='spin360':
            assert any(f['name']=='complete_result.zip' for f in result['result']['outputs'])
            assert c.get(next(f['url'] for f in result['result']['outputs'] if f['name']=='complete_result.zip')).status_code==200


def test_import_preflight_and_request_validation():
    c=client()
    photo=[]
    for i in range(2):
        b=io.BytesIO()
        Image.fromarray(np.full((60,70,3),80+i*10,dtype=np.uint8)).save(b,format='PNG')
        photo.append(('files',(f'{i}.png',b.getvalue(),'image/png')))
    token=c.post('/api/import',files=photo).json()['batch_id']
    ready=c.get(f'/api/import/{token}/check',params={'method':'average'}).json()
    assert ready['ready']
    blocked=c.get(f'/api/import/{token}/check',params={'method':'median'}).json()
    assert blocked['ready'] is False
    assert c.post('/api/run',json={'batch_id':token,'method':'median'}).status_code==400
    assert c.get('/api/import/../../check').status_code != 200
    assert c.post('/api/materials/save',json={'url':'https://localhost/private.png','title':'x'}).status_code==400
    assert c.post('/api/demo/colmap3d').status_code==404


def test_material_search_parses_credit(monkeypatch):
    import photorecipelab.app as app_module
    def mock_api(_):
        return {'query':{'pages':{'123':{'title':'File:Example moon.jpg','index':1,
          'imageinfo':[{'url':'https://upload.wikimedia.org/wikipedia/commons/a/a0/Example_moon.jpg',
             'thumburl':'https://upload.wikimedia.org/wikipedia/commons/thumb/a/a0/Example_moon.jpg/480px-Example_moon.jpg',
             'size':1234,'extmetadata':{'Artist':{'value':'<a href="/wiki/User:X">A. Author</a>'},
               'LicenseShortName':{'value':'CC BY-SA 4.0'}}}]}}}}
    monkeypatch.setattr(app_module,'_wikimedia_get',mock_api)
    c=client()
    r=c.get('/api/materials/search',params={'q':'moon'})
    assert r.status_code==200
    assert r.json()['items'][0]['author']=='A. Author'
    assert r.json()['items'][0]['license']=='CC BY-SA 4.0'


def test_source_mac_launcher_and_docs():
    root=Path(__file__).resolve().parents[1]
    assert (root/'启动 PhotoRecipeLab.command').exists()
    assert 'venv --python 3.12' in (root/'启动 PhotoRecipeLab.command').read_text(encoding='utf8')
    assert '3.15' in (root/'启动 PhotoRecipeLab.command').read_text(encoding='utf8')
    assert '3.14' in (root/'启动 PhotoRecipeLab.command').read_text(encoding='utf8')
    assert 'static/*.css' in (root/'pyproject.toml').read_text(encoding='utf8')
