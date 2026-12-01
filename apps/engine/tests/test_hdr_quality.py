import importlib
import json
import time
import zipfile

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from photorecipelab.hdr_quality import exposure_fusion, prepare_exposure, render_exposure, response_curve
from photorecipelab.hdr_review import fuse_confirmed
from photorecipelab.operations import WorkflowError,run_workflow
from photorecipelab.task_control import task_context,WorkflowCancelled


def bracket(kind='colour'):
    y,x=np.mgrid[:240,:360]
    base=np.repeat((60+100*x/359+8*np.sin(y/11)+5*np.cos(x/13))[...,None],3,2).astype(np.float32)
    images=[];truth=[];union=np.zeros(base.shape[:2],np.uint8)
    for i,factor in enumerate([.6,1.,1.4]):
        for output,position in [(images,i),(truth,1)]:
            data=base.copy();region=np.s_[90:130,30+95*position:70+95*position]
            if kind=='colour':data[region]+=np.float32([80,0,-80*.114/.299])
            else:data[region]=500
            output.append(np.uint8(np.clip(data*factor+.5,0,255)))
        union[90:130,30+95*i:70+95*i]=255
    return images,truth,union


@pytest.mark.parametrize('kind',['colour','clipped'])
def test_colour_and_clipped_motion_against_reference_pose_truth(kind):
    images,truth,union=bracket(kind);original=[im.copy() for im in images]
    result,mask,report=exposure_fusion(images,reference_index=1)
    reference=render_exposure(truth)
    inside=union>0;outside=cv2.dilate(union,np.ones((17,17),np.uint8))==0
    assert np.mean(mask[inside]>0)>.97
    assert np.mean(mask[outside]>0)<.001
    assert np.sqrt(np.mean((result[inside].astype(float)-reference[inside])**2))<6
    assert np.sqrt(np.mean((result[outside].astype(float)-reference[outside])**2))<2
    assert report['reference_index']==1 and report['reference_selection']=='selected'
    for before,after in zip(original,images):np.testing.assert_array_equal(before,after)


def test_static_zero_motion_matches_standard_mertens():
    images,_,_=bracket();static=[np.uint8(np.clip(images[1].astype(float)*v,0,255)) for v in [.7,1,1.3]]
    result,mask,_=exposure_fusion(static,ghost_threshold=.1)
    assert not mask.any()
    assert np.max(np.abs(result.astype(int)-render_exposure(static).astype(int)))<=1


def test_low_overlap_is_reported_and_limited_levels_fit():
    low=np.full((64,80),80,np.uint8)
    curve,info=response_curve(low,low*2)
    assert info['status']=='limited_levels' and curve is not None
    black=np.zeros((64,80,3),np.uint8)
    _,_,report=exposure_fusion([black,black+255])
    assert report['unresolved_comparison_channels']==3 and report['warnings']


def test_clipped_reference_uses_shared_rgb_fallback_without_false_colour():
    images,_,_=bracket('clipped')
    images[1][90:130,125:165]=[240,250,255]
    prepared,mask,report=prepare_exposure(images,ghost_threshold=.1,reference_index=1)
    for image in prepared:np.testing.assert_array_equal(image[100,140],[240,250,255])
    assert mask[100,140] and report['reference_clipped_motion_fraction']>0
    assert report['warnings']


@pytest.mark.parametrize('index',[-2,3,1.5,True,float('nan')])
def test_invalid_reference(index):
    images,_,_=bracket()
    with pytest.raises(ValueError):exposure_fusion(images,reference_index=index)


def test_cancel_before_native_fusion():
    images,_,_=bracket()
    def cancel(message):raise WorkflowCancelled()
    with task_context(cancel),pytest.raises(WorkflowCancelled):prepare_exposure(images)


@pytest.fixture
def preview(tmp_path):
    images,_,_=bracket();paths=[]
    for index,image in enumerate(images):
        path=tmp_path/f'{index}.png';cv2.imwrite(str(path),image);paths.append(path)
    folder=tmp_path/'preview'
    settings={'hdr_stage':'preview','hdr_reference_frame':1,'ghost_threshold':.1}
    result=run_workflow('hdr_fusion',paths,folder,auto_align=False,parameters=settings)
    return paths,folder,result


def test_preview_skips_native_and_confirmation_reuses_exact_pixels(preview,tmp_path,monkeypatch):
    paths,folder,result=preview
    expected,mask,_=exposure_fusion([cv2.imread(str(p)) for p in paths],ghost_threshold=.1,reference_index=1)
    prepared,_,_=prepare_exposure([cv2.imread(str(p)) for p in paths],ghost_threshold=.1,reference_index=1)
    with zipfile.ZipFile(folder/'hdr_inputs.zip') as archive:
        for index,image in enumerate(prepared):
            np.testing.assert_array_equal(image,cv2.imdecode(np.frombuffer(archive.read(f'{index:04d}.png'),np.uint8),cv2.IMREAD_COLOR))
    def forbidden(*args,**kwargs):raise AssertionError('must not recompute')
    monkeypatch.setattr(cv2,'createMergeMertens',forbidden)
    run_workflow('hdr_fusion',paths,tmp_path/'another',auto_align=False,parameters={'hdr_stage':'preview','hdr_reference_frame':1,'ghost_threshold':.1})
    monkeypatch.undo()
    # Destroy original sources; confirmation is based on the inspected archive.
    for p in paths:p.unlink()
    monkeypatch.setattr('photorecipelab.hdr_quality.prepare_exposure',forbidden)
    data=fuse_confirmed(folder,result['hdr_preparation'],tmp_path/'confirmed','test')
    # OpenCV parallel float reduction can differ by one output code on rerun.
    confirmed=cv2.imread(str(tmp_path/'confirmed/fusion.png'))
    assert np.max(np.abs(confirmed.astype(int)-expected.astype(int)))<=1
    np.testing.assert_array_equal(cv2.imread(str(folder/'ghost_mask.png'),0),mask)
    assert data['hdr_confirmation']['motion_recomputed'] is False
    assert 'fusion.png' not in result['outputs']
    (folder/'hdr_reference.png').write_bytes(b'changed')
    with pytest.raises(ValueError,match='已改变'):fuse_confirmed(folder,result['hdr_preparation'],tmp_path/'bad','test')


def test_invalid_reference_rejected_before_decode(tmp_path,monkeypatch):
    def forbidden(*a,**kw):raise AssertionError('must not decode')
    monkeypatch.setattr('photorecipelab.operations._load_all',forbidden)
    for value in [1.5,3]:
        with pytest.raises(WorkflowError,match='参考帧'):
            run_workflow('hdr_fusion',[tmp_path/'a',tmp_path/'b'],tmp_path/'out',parameters={'hdr_reference_frame':value})


def test_native_failure_keeps_workflow_error_contract(preview,tmp_path,monkeypatch):
    paths,_,_=preview
    class BrokenMerge:
        def process(self,images):raise cv2.error('native fusion failed')
    monkeypatch.setattr(cv2,'createMergeMertens',lambda *args:BrokenMerge())
    with pytest.raises(WorkflowError,match='Mertens'):
        run_workflow('hdr_fusion',paths,tmp_path/'failed',auto_align=False)


def wait(client,job):
    for _ in range(200):
        state=client.get('/api/jobs/'+job).json()
        if state['status'] in {'finished','failed','cancelled'}:return state
        time.sleep(.01)
    pytest.fail('HDR confirmation worker did not finish')


def test_api_confirm_restart_retry_and_origin(preview,tmp_path,monkeypatch):
    _,folder,result=preview;api=importlib.import_module('photorecipelab.app')
    monkeypatch.setattr(api,'OUTPUTS',tmp_path)
    monkeypatch.setattr(api,'JOBS',{});monkeypatch.setattr(api,'FUTURES',{})
    parent='0123456789abcdef';folder.rename(tmp_path/parent)
    state={'id':parent,'method':'hdr_fusion','status':'finished','result':result}
    (tmp_path/parent/'job.json').write_text(json.dumps(state))
    client=TestClient(api.app);url=f'/api/jobs/{parent}/hdr-fusion'
    assert client.post(url,json={},headers={'Origin':'https://elsewhere.example'}).status_code==403
    response=client.post(url,json={});assert response.status_code==200,response.text
    job=response.json()['job_id'];state=wait(client,job)
    assert state['status']=='finished',state
    assert state['result']['hdr_confirmation']['reference_index']==1
    api.JOBS.clear()
    retry=client.post(f'/api/jobs/{job}/retry');assert retry.status_code==200,retry.text
    assert wait(client,retry.json()['job_id'])['status']=='finished'
    (tmp_path/parent/'hdr_inputs.zip').write_bytes(b'changed')
    assert client.post(url,json={}).status_code==409
    for future in list(api.FUTURES.values()):future.result(timeout=10)
