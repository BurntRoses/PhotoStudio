"""Production-like tests for v0.5 persistence, parameter validation, matching, previews."""
from pathlib import Path
from time import sleep
import io
import cv2
import numpy as np
from PIL import Image
from fastapi.testclient import TestClient
from photorecipelab.app import app
from photorecipelab.operations import run_workflow, WorkflowError, validate_parameters


def _img(value: int, size=(100, 150)) -> bytes:
    a=np.zeros((size[0],size[1],3), dtype=np.uint8)
    a[:,:,:]=value
    buff=io.BytesIO();Image.fromarray(a).save(buff,format='PNG');return buff.getvalue()


def _wait(c: TestClient, job: str):
    for _ in range(240):
        state=c.get(f'/api/jobs/{job}').json()
        if state.get('status') in ('finished','failed'):
            return state
        sleep(.025)
    raise AssertionError('Job did not finish')


def test_dimension_matching_and_rejection(tmp_path):
    files=[]
    for i,(h,w) in enumerate([(200,300),(180,270),(190,285)]):
        a=np.full((h,w,3), i*30+40, np.uint8)
        file=tmp_path / f'{i}.png';cv2.imwrite(str(file),a);files.append(file)
    result=run_workflow('max',files,tmp_path/'ok',size_match=True)
    output=cv2.imread(str(tmp_path/'ok'/'result.png'))
    assert 'result.png' in result['outputs']
    assert output.shape==(180,270,3)
    try:run_workflow('max',files,tmp_path/'failed',size_match=False)
    except WorkflowError as e:assert '尺寸' in str(e) or '宽高' in str(e)
    else:raise AssertionError('size mismatch was ignored')
    bad=tmp_path/'bad.png';cv2.imwrite(str(bad),np.zeros((200,100,3),np.uint8))
    try:run_workflow('max',[files[0],bad],tmp_path/'badout',size_match=True)
    except WorkflowError as e:assert '长宽比' in str(e)
    else:raise AssertionError('large aspect drift not rejected')


def test_algorithm_parameters_strict_validation():
    assert validate_parameters('moon',{'moon_fraction':.25})['moon_fraction']==.25
    assert validate_parameters('colmap3d',{'matcher':'sequential'})['matcher']=='sequential'
    for method,params in [('moon',{'moon_fraction':0}),('focus',{'focus_smooth':100}),('colmap3d',{'matcher':'magic'}),('hdr_fusion',{'matcher':'exhaustive'})]:
        try:validate_parameters(method,params)
        except WorkflowError:pass
        else:raise AssertionError((method,params))


def test_history_and_logs_and_retry(tmp_path):
    c=TestClient(app)
    original=c.post('/api/import',files=[('files',(f'photo{i}.png',_img(40+i*30),'image/png')) for i in range(3)])
    assert original.status_code==200, original.text
    batch=original.json()['batch_id']
    queued=c.post('/api/run',json={'batch_id':batch,'method':'max','auto_align':False,'size_match':True,'parameters':{}})
    assert queued.status_code==200, queued.text
    job=queued.json()['job_id']
    done=_wait(c,job)
    assert done['status']=='finished',done
    assert done['batch_id']==batch
    assert done['settings']['size_match'] is True
    assert c.get(f'/api/jobs/{job}/log').status_code==200
    assert any('处理完成' in s for s in c.get(f'/api/jobs/{job}/log').json()['lines'])
    listed=c.get('/api/jobs?limit=200').json()['items']
    assert job in [it['id'] for it in listed]
    # Simulate restart by dropping the in-memory job record, disk must restore.
    import photorecipelab.app as module
    with module.MUTEX: saved=module.JOBS.pop(job,None)
    assert c.get(f'/api/jobs/{job}').json()['status']=='finished'
    retried=c.post(f'/api/jobs/{job}/retry')
    assert retried.status_code==200, retried.text
    rejob=retried.json()['job_id']; assert _wait(c,rejob)['status']=='finished'
    assert c.delete(f'/api/jobs/{job}').status_code==200
    assert c.get(f'/api/jobs/{job}').status_code==404
    assert c.get(f'/api/import/{batch}/preview/0').status_code==200


def test_advanced_workflow_params_are_wired(tmp_path):
    rng=np.random.default_rng(33)
    base=rng.integers(30,150,(90,120,3),dtype=np.uint8)
    base=cv2.GaussianBlur(base,(0,0),1.1)
    files=[]
    for i in range(8):
        p=tmp_path/f'{i:03}.png';cv2.imwrite(str(p),base);files.append(p)
    data=run_workflow('moon',files,tmp_path/'moon',auto_align=False,auto_crop=False,parameters={'moon_fraction':.25})
    assert '3/8' in data['detail'] # three frames minimum
    assert data['parameters']['moon_fraction']==.25


def test_frontend_project_controls_and_svg():
    c=TestClient(app)
    doc=c.get('/legacy').text
    for name in ['module-sidebar','main-animation','filmstrip-items','drawer-content','setting-match','special-controls','stage-image']:
        assert name in doc
    js=c.get('/static/studio.js').text
    assert 'openDrawer' in js and '/api/jobs' in js and 'readParams' in js
    anim=c.get('/static/animations.js').text
    assert 'frameInterval' in anim and 'document.createElementNS' in anim


def test_rotated_valid_region_is_fully_cropped():
    from photorecipelab.operations import _crop_to_intersection
    src=np.full((170,240,3),180,np.uint8)
    mask=np.full((170,240),255,np.uint8)
    rotation=cv2.getRotationMatrix2D((120,85),5,1.)
    image=cv2.warpAffine(src,rotation,(240,170),borderValue=(0,0,0))
    valid=cv2.warpAffine(mask,rotation,(240,170),flags=cv2.INTER_NEAREST,borderValue=0)
    aligned, bounds=_crop_to_intersection([src,image],[mask,valid])
    x,y,w,h=bounds
    assert w<240 and h<170
    assert np.all(valid[y:y+h,x:x+w]>0)
    assert aligned[0].shape==aligned[1].shape
