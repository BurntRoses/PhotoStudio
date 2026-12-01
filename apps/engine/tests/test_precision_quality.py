"""Weak linear transients, common colours/counts, native candidate confirmation."""
import importlib,json,time
from pathlib import Path
import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient
from photorecipelab.precision import precision_average
from photorecipelab.precision_robust import robust_mean16
from photorecipelab.precision_review import FILES,export_confirmed
from photorecipelab.image_io import imread,imwrite
from photorecipelab.task_control import task_context,WorkflowCancelled


def test_weak_transient_does_not_disappear_below_a_fixed_96dn_floor():
    frames=[np.full((64,96,3),1000,np.uint16) for _ in range(5)]
    frames[-1][20:40,30:60]+=80
    counts=[np.empty((64,96),np.uint16) for _ in range(2)]
    before=[f.copy() for f in frames];out,report=robust_mean16(frames,contribution_output=counts)
    assert np.all(out==1000) and counts[0][25,35]==4 and counts[1][25,35]==5 and counts[0][0,0]==5
    assert report['noise_floor_dn'] is None and report['rejected_observation_fraction']>0
    for a,b in zip(frames,before):np.testing.assert_array_equal(a,b)


def test_no_agreeing_rgb_falls_back_to_a_real_source_not_channel_medians():
    colours=[(1100,1000,1000),(1000,1100,1000),(1000,1000,1100),(1100,1000,1000),(1000,1100,1000)]
    frames=[np.full((64,96,3),c,np.uint16) for c in colours];counts=[np.empty((64,96),np.uint16) for _ in range(2)]
    out,report=robust_mean16(frames,contribution_output=counts)
    assert tuple(out[0,0]) in colours and tuple(out[0,0])!=(1000,1000,1000)
    assert report['fallback_to_source_pixel_fraction']==1 and np.all(counts[0]==1) and np.all(counts[1]==5)


def test_channel_permutation_and_stripe_budget_are_invariant():
    rng=np.random.default_rng(20261107);base=rng.integers(1000,50000,(190,255,3),dtype=np.uint16)
    frames=[np.uint16(np.clip(base.astype(float)+rng.normal(0,12,base.shape),0,65535)) for _ in range(9)]
    frames[2][20:100,60:130,1]+=500
    a,_=robust_mean16(frames,memory_budget_mb=16);b,_=robust_mean16(frames,memory_budget_mb=128)
    c,_=robust_mean16([f[...,[2,0,1]] for f in frames],memory_budget_mb=16)
    np.testing.assert_array_equal(a,b);np.testing.assert_array_equal(a[...,[2,0,1]],c)


def test_geometry_excludes_invalid_high_signal_and_counts_actual_sources():
    frames=[np.full((64,96,3),1000,np.uint16) for _ in range(5)];masks=[np.ones((64,96),bool) for _ in frames]
    frames[-1][:,:20]=65000;masks[-1][:,:20]=False;counts=[np.empty((64,96),np.uint16) for _ in range(2)]
    out,_=robust_mean16(frames,validity=masks,contribution_output=counts)
    assert np.all(out==1000) and np.all(counts[0][:,:20]==4) and np.all(counts[1][:,:20]==4)
    for m in masks:m[0,0]=False
    with pytest.raises(ValueError,match='有效来源'):robust_mean16(frames,validity=masks)


@pytest.fixture
def preview(tmp_path):
    rng=np.random.default_rng(71);base=cv2.GaussianBlur(rng.integers(3000,50000,(96,128,3),dtype=np.uint16),(3,3),.6)
    paths=[]
    for i in range(5):
        image=cv2.warpAffine(base,np.float32([[1,0,i],[0,1,-i]]),(128,96),flags=cv2.INTER_LINEAR)
        path=tmp_path/f'照片{i}.tiff';assert imwrite(path,image);paths.append(path)
    dest=tmp_path/'预览';data=precision_average(paths,dest,assume_linear_tiff=True,registration='translation',temporal_reject='mad',stage='preview')
    assert imread(dest/'precision_candidate_16bit.tiff',cv2.IMREAD_UNCHANGED).shape==base.shape
    assert not (dest/'linear_average_16bit.tiff').exists()
    return paths,dest,data


@pytest.mark.parametrize('rect',[None,[4,5,100,70],[0,0,128,96]])
def test_native_confirmation_integer_crop_and_counts_without_reprocessing(preview,tmp_path,monkeypatch,rect):
    paths,folder,data=preview
    for p in paths:p.unlink()
    def forbidden(*a,**kw):raise AssertionError('must not decode, align or fuse again')
    monkeypatch.setattr('photorecipelab.precision.read_linear16',forbidden)
    monkeypatch.setattr('photorecipelab.precision_geometry.register_translation16',forbidden)
    monkeypatch.setattr('photorecipelab.precision_robust.robust_mean16',forbidden)
    dest=tmp_path/'确认';result=export_confirmed(folder,data['precision_preparation'],dest,'parent',rect)
    x,y,w,h=result['precision']['cropped_rectangle_xywh']
    for source,target in [('precision_candidate_16bit.tiff','linear_average_16bit.tiff'),('precision_accepted_count.tiff','precision_accepted_count.tiff')]:
        original=imread(folder/source,cv2.IMREAD_UNCHANGED);output=imread(dest/target,cv2.IMREAD_UNCHANGED)
        np.testing.assert_array_equal(output,original[y:y+h,x:x+w]);assert output.dtype==np.uint16
    if rect==[0,0,128,96]:assert (dest/'linear_average_16bit.tiff').read_bytes()==(folder/'precision_candidate_16bit.tiff').read_bytes()
    checks=json.loads((dest/'precision_checksums.json').read_text(encoding='utf8'))
    assert 'linear_average_16bit.tiff' in checks['sha256'] and not result['precision']['geometry_recomputed']


@pytest.mark.parametrize('name',sorted(FILES|{'precision_alignment.json'}))
def test_bound_file_change_rejected(preview,tmp_path,name):
    _,folder,data=preview;(folder/name).write_bytes(b'changed')
    with pytest.raises(ValueError,match='已改变'):export_confirmed(folder,data['precision_preparation'],tmp_path/'bad','parent')


@pytest.mark.parametrize('rect',[[0.5,0,30,30],[0,0,300,30],[0,0,10,10]])
def test_invalid_crop(preview,tmp_path,rect):
    _,folder,data=preview
    with pytest.raises(ValueError):export_confirmed(folder,data['precision_preparation'],tmp_path/'bad','parent',rect)


def wait(client,job):
    for _ in range(300):
        state=client.get('/api/jobs/'+job).json()
        if state['status'] in {'finished','failed','cancelled'}:return state
        time.sleep(.01)
    raise AssertionError('job did not finish')


def test_api_restart_retry_origin_and_strict_crop(preview,tmp_path,monkeypatch):
    api=importlib.import_module('photorecipelab.app');_,folder,data=preview
    monkeypatch.setattr(api,'OUTPUTS',tmp_path);monkeypatch.setattr(api,'JOBS',{});monkeypatch.setattr(api,'FUTURES',{})
    parent='d'*16;folder.rename(tmp_path/parent)
    (tmp_path/parent/'job.json').write_text(json.dumps({'id':parent,'method':'precision_average','status':'finished','result':data}),encoding='utf8')
    client=TestClient(api.app);url=f'/api/jobs/{parent}/precision-export'
    assert client.post(url,json={},headers={'Origin':'https://elsewhere.example'}).status_code==403
    assert client.post(url,json={'rect':[0.5,0,40,40]}).status_code==422
    assert client.post(url,json={'rect':[0,0,400,40]}).status_code==409
    response=client.post(url,json={});assert response.status_code==200,response.text
    child=response.json()['job_id'];assert wait(client,child)['status']=='finished'
    api.JOBS.clear();response=client.post('/api/jobs/'+child+'/retry');assert response.status_code==200,response.text
    assert wait(client,response.json()['job_id'])['status']=='finished'
    for future in list(api.FUTURES.values()):future.result(timeout=10)


def test_cancelled_reducer_does_not_publish_partial_result(tmp_path):
    paths=[]
    for i in range(5):
        path=tmp_path/f'{i}.tiff';assert imwrite(path,np.full((64,96,3),1000,np.uint16));paths.append(path)
    def stop(message):
        if message=='估计原尺寸16位时域噪声':raise WorkflowCancelled()
    dest=tmp_path/'out'
    with task_context(stop),pytest.raises(WorkflowCancelled):precision_average(paths,dest,assume_linear_tiff=True,temporal_reject='mad',stage='preview')
    assert not (dest/'precision_candidate_16bit.tiff').exists() and not (dest/'precision_checksums.json').exists()
