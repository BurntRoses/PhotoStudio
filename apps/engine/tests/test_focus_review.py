"""RGB covariance halos and explicit source corrections of frozen focus pixels."""
import importlib,json,time
import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient
from photorecipelab.quality_fusion import _focus_shared_rgb
from photorecipelab.focus_review import CORE,export_confirmed
from photorecipelab.operations import run_workflow
from photorecipelab.image_io import imread,imwrite
from photorecipelab.task_control import task_context,WorkflowCancelled


@pytest.mark.parametrize('sigma',[3.,8.])
def test_rgb_covariance_halo_matches_independent_full_image_opencv(sigma):
    rng=np.random.default_rng(20261107);a=rng.integers(10,230,(190,257,3),dtype=np.uint8);b=cv2.GaussianBlur(a,(0,0),2)
    derivative=np.float32([1,-2,1]);unit=np.float32([1]);shared=np.zeros(a.shape[:2],np.float32)
    for channel in range(3):
        x=cv2.GaussianBlur(a[...,channel].astype(np.float32)/255,(5,5),.55)
        y=cv2.GaussianBlur(b[...,channel].astype(np.float32)/255,(5,5),.55)
        shared+=cv2.sepFilter2D(x,-1,derivative,unit)*cv2.sepFilter2D(y,-1,derivative,unit)+cv2.sepFilter2D(x,-1,unit,derivative)*cv2.sepFilter2D(y,-1,unit,derivative)
    reference=cv2.GaussianBlur(shared/3,(0,0),sigma)
    for rows in [17,128,1024]:np.testing.assert_allclose(_focus_shared_rgb(a,b,sigma,stripe_rows=rows),reference,rtol=2e-6,atol=2e-10)


@pytest.fixture
def preview(tmp_path):
    rng=np.random.default_rng(71);sharp=rng.integers(30,220,(96,128,3),dtype=np.uint8);blur=cv2.GaussianBlur(sharp,(0,0),2)
    paths=[]
    for i in range(3):
        image=blur.copy();image[:,i*40:(i+1)*40]=sharp[:,i*40:(i+1)*40]
        path=tmp_path/f'焦点{i}.png';assert imwrite(path,image);paths.append(path)
    dest=tmp_path/'预览';data=run_workflow('focus',paths,dest,0,auto_align=False,auto_crop=False,parameters={'focus_stage':'preview'})
    assert not (dest/'focus_stack.png').exists()
    for i,p in enumerate(paths):np.testing.assert_array_equal(imread(p),imread(dest/f'focus_frames/{i:04d}.png'))
    return paths,dest,data


@pytest.mark.parametrize('feather',[0,6])
def test_manual_source_is_exact_and_feather_weights_reproduce_blend(preview,tmp_path,monkeypatch,feather):
    from photorecipelab.editing import srgb_to_linear,linear_to_srgb
    paths,folder,data=preview
    for path in paths:path.unlink()
    def forbidden(*a,**kw):raise AssertionError('must not read originals or repeat geometry/fusion')
    monkeypatch.setattr('photorecipelab.operations.read_image',forbidden)
    monkeypatch.setattr('photorecipelab.quality_fusion.focus_fusion',forbidden)
    dest=tmp_path/'导出';rect=[8,9,50,60];patch={'frame':2,'rect':rect,'feather':feather}
    export_confirmed(folder,data['focus_preparation'],dest,'parent',[patch])
    candidate=imread(folder/'focus_candidate.png');source=imread(folder/'focus_frames/0002.png');out=imread(dest/'focus_stack.png')
    weight=imread(dest/'focus_manual_weight.tiff',cv2.IMREAD_UNCHANGED);indices=imread(dest/'focus_manual_sources.tiff',cv2.IMREAD_UNCHANGED)
    mask=np.zeros(candidate.shape[:2],bool);x,y,w,h=rect;mask[y:y+h,x:x+w]=True
    np.testing.assert_array_equal(out[~mask],candidate[~mask]);assert np.all(indices[~mask]==65535) and np.all(weight[~mask]==0)
    assert np.all(indices[mask]==2)
    if not feather:np.testing.assert_array_equal(out[mask],source[mask]);assert np.all(weight[mask]==65535)
    else:
        a=weight[mask].astype(np.float32)/65535
        expected=np.uint8(np.clip(linear_to_srgb(srgb_to_linear(candidate[mask].astype(np.float32)/255)*(1-a[:,None])+srgb_to_linear(source[mask].astype(np.float32)/255)*a[:,None])*255+.5,0,255))
        np.testing.assert_array_equal(out[mask],expected)
    assert (dest/'focus_sources.tiff').read_bytes()==(folder/'focus_sources.tiff').read_bytes()


def test_no_manual_change_copies_identical_candidate(preview,tmp_path):
    _,folder,data=preview;dest=tmp_path/'exact';out=export_confirmed(folder,data['focus_preparation'],dest,'parent')
    assert out['focus_confirmation']['candidate_bytes_identical']
    assert (dest/'focus_stack.png').read_bytes()==(folder/'focus_candidate.png').read_bytes()


@pytest.mark.parametrize('patches',[[{'frame':3,'rect':[0,0,20,20]}],[{'frame':1,'rect':[0.5,0,20,20]}],
    [{'frame':1,'rect':[0,0,200,20]}],[{'frame':1,'rect':[0,0,20,20],'feather':11}],
    [{'frame':1,'rect':[0,0,20,20]},{'frame':2,'rect':[10,10,20,20]}]])
def test_invalid_and_overlapping_source_regions(preview,tmp_path,patches):
    _,folder,data=preview
    with pytest.raises(ValueError):export_confirmed(folder,data['focus_preparation'],tmp_path/'bad','parent',patches)


@pytest.mark.parametrize('name',sorted(CORE|{'focus_frames/0000.png','focus_frames/0002.png'}))
def test_every_bound_check_or_frame_rejects_changes(preview,tmp_path,name):
    _,folder,data=preview;(folder/name).write_bytes(b'changed')
    with pytest.raises(ValueError,match='已改变'):export_confirmed(folder,data['focus_preparation'],tmp_path/'bad','parent')


def wait(client,job):
    for _ in range(300):
        state=client.get('/api/jobs/'+job).json()
        if state['status'] in {'finished','failed','cancelled'}:return state
        time.sleep(.01)
    raise AssertionError('not finished')


def test_api_restart_retry_strict_regions_and_origin(preview,tmp_path,monkeypatch):
    api=importlib.import_module('photorecipelab.app');_,folder,data=preview
    monkeypatch.setattr(api,'OUTPUTS',tmp_path);monkeypatch.setattr(api,'JOBS',{});monkeypatch.setattr(api,'FUTURES',{})
    parent='f'*16;folder.rename(tmp_path/parent)
    data['preparation']={'source_files':['first-original.jpg','second-original.jpg','third-original.jpg'],'crop_rect':[1,2,128,96]}
    (tmp_path/parent/'job.json').write_text(json.dumps({'id':parent,'method':'focus','status':'finished','result':data}),encoding='utf8')
    client=TestClient(api.app);url=f'/api/jobs/{parent}/focus-export'
    assert client.post(url,json={},headers={'Origin':'https://elsewhere.example'}).status_code==403
    assert client.post(url,json={'patches':[{'frame':1,'rect':[0.5,0,20,20]}]}).status_code==422
    assert client.post(url,json={'patches':[{'frame':3,'rect':[0,0,20,20]}]}).status_code==409
    response=client.post(url,json={'patches':[{'frame':1,'rect':[10,10,40,40],'feather':5}]});assert response.status_code==200,response.text
    child=response.json()['job_id'];finished=wait(client,child);assert finished['status']=='finished'
    assert finished['result']['focus_confirmation']['preparation']==data['preparation']
    api.JOBS.clear();response=client.post('/api/jobs/'+child+'/retry');assert response.status_code==200,response.text
    assert wait(client,response.json()['job_id'])['status']=='finished'
    for future in list(api.FUTURES.values()):future.result(timeout=10)


def test_cancel_during_frozen_frames_does_not_publish_receipt(tmp_path):
    paths=[]
    for i in range(3):
        path=tmp_path/f'{i}.png';imwrite(path,np.full((64,96,3),60+i,np.uint8));paths.append(path)
    def stop(message):
        if message and message.startswith('冻结已配准焦点源 2/'):raise WorkflowCancelled()
    with task_context(stop),pytest.raises(WorkflowCancelled):run_workflow('focus',paths,tmp_path/'out',0,auto_align=False,parameters={'focus_stage':'preview'})
    assert not (tmp_path/'out/manifest.json').exists()
