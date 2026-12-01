"""Real outputs and API integration for the v0.8 upgrades."""
import io
import time
import zipfile
from pathlib import Path

import cv2
import numpy as np
from fastapi.testclient import TestClient
from photorecipelab.app import app
from photorecipelab.advanced import register_sequence, cull_images, deblur_photo
from photorecipelab.operations import run_workflow, WorkflowError


def seeded_scene(seed=77,shape=(240,320)):
    rng=np.random.default_rng(seed)
    h,w=shape
    # Lots of visual features, plus colored shapes for photographic-ish image data.
    img=rng.integers(70,185,(h,w,3),np.uint8)
    img=cv2.GaussianBlur(img,(3,3),.55)
    for i in range(16):
        x,y=int(rng.integers(22,w-25)),int(rng.integers(22,h-25))
        cv2.circle(img,(x,y),int(rng.integers(4,14)),tuple(int(v) for v in rng.integers(15,255,3)),-1)
    return img


def write_series(tmp_path,count=5):
    base=seeded_scene()
    files=[]
    for i in range(count):
        x=i-2; y=2-i
        m=np.float32([[1,0,x*2],[0,1,y*2]])
        result=cv2.warpAffine(base,m,(base.shape[1],base.shape[0]),borderMode=cv2.BORDER_REFLECT_101)
        out=tmp_path/f'{i:03d}.png'; assert cv2.imwrite(str(out),result)
        files.append(out)
    return files


def poll(client,job):
    for _ in range(160):
        item=client.get('/api/jobs/'+job).json()
        if item['status'] in {'finished','failed'}:return item
        time.sleep(.05)
    raise AssertionError('job did not terminate')


def test_registration_valid_outputs_and_masks(tmp_path):
    files=write_series(tmp_path)
    dest=tmp_path/'registered';dest.mkdir()
    info=register_sequence(files,dest,auto_crop=True)
    assert (dest/'after_overlay.png').exists()
    assert (dest/'difference_heatmap.png').exists()
    assert info['frames'][0]['similarity_after']>.75
    with zipfile.ZipFile(dest/'registered_sequence.zip') as z:
        assert len([name for name in z.namelist() if name.startswith('aligned/')])==5
    a=cv2.imread(str(dest/'aligned/0000.png'))
    b=cv2.imread(str(dest/'aligned/0004.png'))
    assert a.shape==b.shape
    assert np.abs(a.astype(np.float32)-b.astype(np.float32)).mean()<15


def test_register_reports_problem_on_flat_images(tmp_path):
    files=[]
    for i in range(3):
        p=tmp_path/f'{i}.png';cv2.imwrite(str(p),np.full((160,160,3),i*30,np.uint8));files.append(p)
    out=tmp_path/'out';out.mkdir()
    import pytest
    with pytest.raises(WorkflowError):register_sequence(files,out)


def test_culling_delivers_report_and_original_photos(tmp_path):
    files=[]
    scene=seeded_scene()
    for i in range(8):
        im=cv2.GaussianBlur(scene,(0,0),.25+(i%4)*1.15)
        p=tmp_path/f'{i:03}.png';cv2.imwrite(str(p),im);files.append(p)
    out=tmp_path/'out';out.mkdir()
    result=cull_images(files,out,retain=.5)
    assert 'selected_photos.zip' in result['outputs']
    assert 'clipped_fraction' in (out/'selection_report.csv').read_text(encoding='utf-8-sig')
    with zipfile.ZipFile(out/'selected_photos.zip') as z:assert len(z.namelist())==4


def test_deblur_modes_produce_images(tmp_path):
    original=seeded_scene()
    p=tmp_path/'subject.png';cv2.imwrite(str(p),original)
    for mode in ('conservative','motion'):
        out=tmp_path/mode;out.mkdir()
        result=deblur_photo([p],out,mode=mode)
        assert 'deblurred.png' in result['outputs']
        assert cv2.imread(str(out/'before_after.png')).shape[1]==original.shape[1]*2


def test_api_registration_to_standard_workflow(tmp_path):
    client=TestClient(app)
    files=write_series(tmp_path)
    incoming=[('files',(p.name,p.read_bytes(),'image/png')) for p in files]
    imp=client.post('/api/import',files=incoming)
    assert imp.status_code==200,imp.text
    token=imp.json()['batch_id']
    reg=client.post('/api/preprocess',json={'batch_id':token,'max_edge':700})
    assert reg.status_code==200,reg.text
    state=poll(client,reg.json()['job_id'])
    assert state['status']=='finished',state
    prepared=state['result']['prepared_batch_id']
    assert client.get('/api/import/'+prepared+'/preview/0').status_code==200
    assert client.get('/api/import/'+prepared+'/check?method=average').json()['ready']
    r=client.post('/api/run',json={'batch_id':prepared,'method':'average','max_edge':700,'auto_align':False})
    assert r.status_code==200,r.text
    done=poll(client,r.json()['job_id'])
    assert done['status']=='finished',done
    assert client.get(done['result']['outputs'][0]['url']).status_code==200


def test_parameter_validation(tmp_path):
    files=write_series(tmp_path,3)
    import pytest
    with pytest.raises(WorkflowError,match='不支持'):run_workflow('deblur',files,tmp_path/'bad',parameters={'secret':1})
    out=tmp_path/'good';result=run_workflow('photo_cull',files,out,parameters={'retain':.33})
    assert 'selected_photos.zip' in result['outputs']


def test_api_simulate_real_reference_is_explicitly_labelled(tmp_path,monkeypatch):
    import photorecipelab.app as appmodule
    from photorecipelab.app import LIBRARY
    import secrets
    f=LIBRARY/(secrets.token_hex(16)+'.png')
    cv2.imwrite(str(f),seeded_scene())
    def fake_save_reference(ref):return {'url':'/library/'+f.name,'name':ref.title}
    monkeypatch.setattr(appmodule,'save_reference',fake_save_reference)
    client=TestClient(app)
    response=client.post('/api/materials/simulate',json={'title':'CC practice','url':'https://upload.wikimedia.org/wikipedia/commons/f/f2/example.png','page':'https://commons.wikimedia.org/wiki/File:X','license':'CC BY 4.0','author':'Author'})
    assert response.status_code==200,response.text
    data=response.json()
    assert data['count']==5
    assert '模拟' in data['notice']
    assert client.get('/api/import/'+data['batch_id']+'/check?method=average').json()['synthetic']
    f.unlink(missing_ok=True)


def test_orb_translation_alignment(tmp_path):
    files=write_series(tmp_path)
    output=tmp_path/'orb';output.mkdir()
    result=register_sequence(files,output,algorithm='orb')
    assert len(result['frames'])==5
    assert all(r['method'] in {'orb','reference'} for r in result['frames'])
