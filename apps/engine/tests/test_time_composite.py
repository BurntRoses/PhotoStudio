"""Temporal weight conservation, source fidelity, streaming and confirmation."""
import importlib
import json
import time
from pathlib import Path

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from photorecipelab.image_io import imread,imwrite
from photorecipelab.operations import run_workflow
from photorecipelab.temporal_quality import slice_sequence
from photorecipelab.scene_quality import time_gradient
from photorecipelab.time_composite import plan_axis,render_plan,PathFrames
from photorecipelab.task_control import task_context,WorkflowCancelled
from photorecipelab.temporal_review import export_confirmed


@pytest.mark.parametrize('length,count',[(16,5),(17,7),(31,15),(60,29),(101,30)])
@pytest.mark.parametrize('direction',['horizontal','vertical'])
def test_identical_inputs_never_brighten_when_feathers_touch(length,count,direction):
    shape=(16,length,3) if direction=='vertical' else (length,16,3)
    image=np.random.default_rng(66).integers(0,256,shape,dtype=np.uint8)
    for fraction in [0,.15,.3,.5]:
        result,_,report,plan=slice_sequence([image]*count,direction=direction,feather=fraction,return_plan=True)
        np.testing.assert_array_equal(result,image)
        assert np.all((plan['alpha']>=0)&(plan['alpha']<=1))
        assert report['maximum_sources_per_pixel']==2


def test_large_feather_has_proportional_radius_and_symmetric_pixel_centres():
    images=[np.zeros((16,600,3),np.uint8),np.full((16,600,3),240,np.uint8)]
    result,_,report=slice_sequence(images,feather=.5,colour_space='srgb')
    assert report['seam_feather_pixels']==150
    assert result[0,200,0]>0 and result[0,399,0]<240
    assert np.max(abs(result[0,:,0].astype(int)+result[0,::-1,0].astype(int)-240))<=1
    linear=slice_sequence(images,feather=.5,colour_space='linear')[0]
    assert linear[0,300,0]>result[0,300,0]+30


def test_hard_slices_exact_source_and_source_plan_above_256_frames():
    rng=np.random.default_rng(67);images=[rng.integers(0,256,(16,23,3),dtype=np.uint8) for _ in range(5)]
    result,_,_,plan=slice_sequence(images,return_plan=True)
    for x in range(23):np.testing.assert_array_equal(result[:,x],images[int(plan['lower'][x])][:,x])
    p=plan_axis(1024,512,kind='gradient_blend',direction='horizontal')
    assert p['lower'].dtype==np.uint16 and p['lower'][-1]==511
    with pytest.raises(ValueError,match='可用像素'):
        plan_axis(16,17,kind='gradient_blend',direction='horizontal')


@pytest.mark.parametrize('kind',['timeslice','gradient_blend'])
@pytest.mark.parametrize('axis',['horizontal','vertical'])
def test_plan_matches_independent_scalar_mixing(kind,axis):
    rng=np.random.default_rng(5);images=[rng.integers(0,256,(32,39,3),dtype=np.uint8) for _ in range(7)]
    p=plan_axis((39 if axis=='vertical' else 32) if kind=='timeslice' else (39 if axis=='horizontal' else 32),
        7,kind=kind,direction=axis,feather=.5)
    for space in ['linear','srgb']:
        result=render_plan(images,p,colour_space=space,stripe=3)
        for position in range(len(p['lower'])):
            region=(slice(None),position) if p['axis']=='x' else (position,slice(None))
            i,j=int(p['lower'][position]),int(p['upper'][position]);alpha=float(p['alpha'][position])
            a=images[i][region].astype(float)/255;b=images[j][region].astype(float)/255
            def decode(v):return np.where(v<=.04045,v/12.92,((v+.055)/1.055)**2.4)
            if space=='linear':a,b=decode(a),decode(b)
            mixed=(1-alpha)*a+alpha*b
            if space=='linear':mixed=np.where(mixed<=.0031308,mixed*12.92,1.055*mixed**(1/2.4)-.055)
            expected=np.uint8(np.clip(mixed*255+.5,0,255))
            assert np.max(abs(result[region].astype(int)-expected.astype(int)))<=1


def test_streaming_never_bulk_loads_and_two_cache_frames_match_array(tmp_path,monkeypatch):
    from photorecipelab import operations
    images=[];paths=[]
    for i in range(7):
        image=np.full((64,96,3),i*31,np.uint8);images.append(image)
        path=tmp_path/f'{i}.png';assert imwrite(path,image);paths.append(path)
    frames=PathFrames(paths,operations.read_image,0,True)
    for i in range(len(paths)):frames[i];assert len(frames.cache)<=2
    def forbidden(*a,**kw):raise AssertionError('no bulk loader')
    monkeypatch.setattr(operations,'_load_all',forbidden)
    for method in ['timeslice','gradient_blend']:
        result=run_workflow(method,paths,tmp_path/method,0,parameters={'temporal_stage':'preview'})
        candidate=imread(tmp_path/method/'temporal_candidate.png')
        expected=slice_sequence(images)[0] if method=='timeslice' else time_gradient(images)[0]
        np.testing.assert_array_equal(candidate,expected)
        assert 'temporal_preparation' in result


@pytest.mark.parametrize('options',[{'feather':float('nan')},{'feather':True},{'feather':.6},{'direction':'other'}])
def test_invalid_settings(options):
    with pytest.raises(ValueError):slice_sequence([np.zeros((16,16,3),np.uint8)]*3,**options)


def test_cancel_during_temporal_segments():
    images=[np.zeros((16,60,3),np.uint8)]*3
    def stop(message):
        if message:raise WorkflowCancelled()
    with task_context(stop),pytest.raises(WorkflowCancelled):slice_sequence(images)


@pytest.fixture(params=['timeslice','gradient_blend'])
def preview(tmp_path,request):
    paths=[]
    for i in range(5):
        path=tmp_path/f'原片{i}.png';assert imwrite(path,np.full((64,96,3),i*45,np.uint8));paths.append(path)
    folder=tmp_path/'候选';method=request.param
    data=run_workflow(method,paths,folder,0,parameters={'temporal_stage':'preview'})
    assert data['outputs'][0]=='temporal_candidate.png'
    return paths,folder,data,method


def test_frozen_export_after_source_removal_without_reprocessing(preview,tmp_path,monkeypatch):
    paths,folder,data,method=preview
    for path in paths:path.unlink()
    expected=(folder/'temporal_candidate.png').read_bytes()
    def forbidden(*a,**kw):raise AssertionError('must not recompute')
    monkeypatch.setattr('photorecipelab.operations.read_image',forbidden)
    monkeypatch.setattr('photorecipelab.time_composite.render_plan',forbidden)
    out=export_confirmed(folder,data['temporal_preparation'],tmp_path/'confirmed','parent')
    assert (tmp_path/'confirmed'/out['outputs'][0]).read_bytes()==expected
    assert out['temporal_confirmation']['temporal_recomputed'] is False
    (folder/'temporal_sources.json').write_bytes(b'changed')
    with pytest.raises(ValueError,match='已改变'):export_confirmed(folder,data['temporal_preparation'],tmp_path/'bad','parent')


def wait(client,job):
    for _ in range(300):
        state=client.get('/api/jobs/'+job).json()
        if state['status'] in {'finished','failed','cancelled'}:return state
        time.sleep(.01)
    pytest.fail('timed out')


def test_api_restart_retry_and_origin(preview,tmp_path,monkeypatch):
    _,folder,data,method=preview;api=importlib.import_module('photorecipelab.app')
    monkeypatch.setattr(api,'OUTPUTS',tmp_path);monkeypatch.setattr(api,'JOBS',{});monkeypatch.setattr(api,'FUTURES',{})
    parent='0123456789abcdef';folder.rename(tmp_path/parent)
    (tmp_path/parent/'job.json').write_text(json.dumps({'id':parent,'method':method,'status':'finished','result':data}),encoding='utf8')
    client=TestClient(api.app);url=f'/api/jobs/{parent}/temporal-export'
    assert client.post(url,json={},headers={'Origin':'https://elsewhere.example'}).status_code==403
    response=client.post(url,json={});assert response.status_code==200,response.text
    job=response.json()['job_id'];assert wait(client,job)['status']=='finished'
    api.JOBS.clear();r=client.post('/api/jobs/'+job+'/retry');assert r.status_code==200,r.text
    assert wait(client,r.json()['job_id'])['status']=='finished'
    (tmp_path/parent/'temporal_candidate.png').write_bytes(b'changed')
    assert client.post(url,json={}).status_code==409
    for future in list(api.FUTURES.values()):future.result(timeout=10)
