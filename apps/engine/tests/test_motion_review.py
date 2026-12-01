"""Persisted motion preview -> selective confirmation, without repeated inference."""
import importlib
import json
import time

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from photorecipelab.motion_review import composite_confirmed
from photorecipelab.operations import run_workflow


@pytest.fixture
def preview(tmp_path):
    paths=[]
    rng=np.random.default_rng(303)
    for i in range(7):
        im=np.full((80,180,3),75,np.uint8)
        im[20:40,5+24*i:25+24*i]=rng.integers(140,255,(20,20,3),dtype=np.uint8)
        path=tmp_path/f'{i}.png';cv2.imwrite(str(path),im);paths.append(path)
    dest=tmp_path/'preview'
    result=run_workflow('motion_trail',paths,dest,auto_align=False,auto_crop=False,
                        parameters={'motion_stage':'preview'})
    return paths,dest,result


@pytest.mark.parametrize('colour',['linear','srgb'])
@pytest.mark.parametrize('decay',[0,.65,1])
def test_saved_layers_match_direct_composite(preview,tmp_path,colour,decay):
    paths,folder,_=preview
    settings={'motion_colour':colour,'trail_decay':decay}
    result=run_workflow('motion_trail',paths,folder,auto_align=False,parameters={**settings,'motion_stage':'preview'})
    run_workflow('motion_trail',paths,tmp_path/'direct',auto_align=False,parameters=settings)
    composite_confirmed(folder,result['motion_preparation'],None,tmp_path/'confirmed','test')
    for name in ['motion_composite.png','motion_mask.png']:
        np.testing.assert_array_equal(cv2.imread(str(tmp_path/'direct'/name)),cv2.imread(str(tmp_path/'confirmed'/name)))


def test_selected_frames_only_and_sources_not_needed_again(preview,tmp_path,monkeypatch):
    paths,folder,result=preview
    for p in paths:p.unlink()
    import photorecipelab.operations as ops
    monkeypatch.setattr(ops,'_load_all',lambda *a,**k:pytest.fail('must not decode original again'))
    confirmed=composite_confirmed(folder,result['motion_preparation'],[3],tmp_path/'confirmed','test')
    image=cv2.imread(str(tmp_path/'confirmed'/'motion_composite.png'))
    assert np.all(image[25,10]==75) and np.any(image[25,85]>75)
    assert confirmed['motion_confirmation']['excluded_frames']==[0,1,2,4,5,6]
    assert not confirmed['motion_confirmation']['segmentation_recomputed']


@pytest.mark.parametrize('keep',[[],[3,3],[7],[-1],[True]])
def test_invalid_frame_selection(preview,tmp_path,keep):
    _,folder,result=preview
    with pytest.raises(ValueError,match='保留至少'):
        composite_confirmed(folder,result['motion_preparation'],keep,tmp_path/'bad','test')


@pytest.mark.parametrize('name',['background.png','motion_layers.zip','motion_review.json',
                               'motion_masks.zip','motion_preview.jpg','motion_report.json'])
def test_changed_review_cannot_be_confirmed(preview,tmp_path,name):
    _,folder,result=preview
    with (folder/name).open('ab') as out:out.write(b'changed')
    with pytest.raises(ValueError,match='已改变'):
        composite_confirmed(folder,result['motion_preparation'],None,tmp_path/'bad','test')


def wait(client,job):
    for _ in range(200):
        state=client.get('/api/jobs/'+job).json()
        if state['status'] in {'finished','failed','cancelled'}:return state
        time.sleep(.01)
    pytest.fail('confirmation worker did not finish')


def test_api_confirm_restart_retry_and_origin(preview,tmp_path,monkeypatch):
    _,folder,result=preview
    api=importlib.import_module('photorecipelab.app')
    monkeypatch.setattr(api,'OUTPUTS',tmp_path)
    monkeypatch.setattr(api,'JOBS',{});monkeypatch.setattr(api,'FUTURES',{})
    parent='0123456789abcdef';folder.rename(tmp_path/parent)
    state={'id':parent,'method':'motion_trail','status':'finished','result':result}
    (tmp_path/parent/'job.json').write_text(json.dumps(state))
    client=TestClient(api.app)
    url=f'/api/jobs/{parent}/motion-composite'
    assert client.post(url,json={'keep_frames':[3]},headers={'Origin':'https://elsewhere.example'}).status_code==403
    for bad in [[True],[1.5],[],[-1]]:
        assert client.post(url,json={'keep_frames':bad}).status_code==422
    assert client.post(url,json={'keep_frames':[3,3]}).status_code==409
    response=client.post(url,json={'keep_frames':[3]});assert response.status_code==200,response.text
    job=response.json()['job_id'];state=wait(client,job)
    assert state['status']=='finished',state
    assert state['result']['motion_confirmation']['kept_frames']==[3]
    api.JOBS.clear()
    retry=client.post(f'/api/jobs/{job}/retry');assert retry.status_code==200,retry.text
    assert wait(client,retry.json()['job_id'])['status']=='finished'
    with (tmp_path/parent/'background.png').open('ab') as out:out.write(b'changed')
    assert client.post(url,json={}).status_code==409
    for future in list(api.FUTURES.values()):future.result(timeout=10)
