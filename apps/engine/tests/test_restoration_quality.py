"""Restoration invariants and controlled truth; no claim of real blur truth."""
import importlib
import json
import math
import time

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from photorecipelab.operations import run_workflow, WorkflowError
from photorecipelab.image_io import imread, imwrite
from photorecipelab.restoration_quality import motion_psf, restore_luma, _motion_inverse
from photorecipelab.restoration_review import export_confirmed
from photorecipelab.task_control import WorkflowCancelled, task_context


def detail():
    rng=np.random.default_rng(20261106)
    gray=np.full((192,256),40,np.uint8)
    for _ in range(65):
        cv2.circle(gray,(int(rng.integers(18,238)),int(rng.integers(18,174))),
                   int(rng.integers(1,6)),int(rng.integers(65,220)),-1)
    return cv2.merge([gray]*3)


@pytest.mark.parametrize('length',[2,7,8,12.5,25])
@pytest.mark.parametrize('angle',[-180,-33,0,15,90,180])
def test_psf_center_direction_and_reversal(length,angle):
    psf=motion_psf(length,angle);y,x=np.indices(psf.shape);mid=psf.shape[0]//2
    assert abs(float(psf.sum())-1)<2e-7
    assert abs(float(np.sum(x*psf))-mid)<3e-6 and abs(float(np.sum(y*psf))-mid)<3e-6
    assert np.array_equal(psf,psf[::-1,::-1])
    other=angle-180 if angle>=0 else angle+180
    np.testing.assert_allclose(psf,motion_psf(length,other),atol=1e-7)
    covariance=np.array([[np.sum((x-mid)**2*psf),np.sum((x-mid)*(y-mid)*psf)],
                         [np.sum((x-mid)*(y-mid)*psf),np.sum((y-mid)**2*psf)]])
    vector=np.linalg.eigh(covariance)[1][:,-1]
    assert abs(np.dot(vector,[math.cos(math.radians(angle)),math.sin(math.radians(angle))]))>(.98 if length==2 else .997)


@pytest.mark.parametrize('length,angle',[(2,0),(7,15),(12.5,-33),(25,33)])
def test_full_motion_inverse_matches_independent_double_precision(length,angle):
    gray=cv2.cvtColor(detail(),cv2.COLOR_BGR2GRAY);psf=motion_psf(length,angle)
    candidate,info=_motion_inverse(gray,psf,.0015)
    left,top,right,bottom=info['padding']
    extended=cv2.copyMakeBorder(gray,top,bottom,left,right,cv2.BORDER_REFLECT_101).astype(np.float64)/255
    mean=float(np.mean(gray)/255);taper=info['taper_width']
    for i in range(taper):
        weight=.5-.5*np.cos(np.pi*i/taper)
        extended[i]=mean+weight*(extended[i]-mean);extended[-i-1]=mean+weight*(extended[-i-1]-mean)
        extended[:,i]=mean+weight*(extended[:,i]-mean);extended[:,-i-1]=mean+weight*(extended[:,-i-1]-mean)
    h,w=extended.shape;kernel=np.zeros((h,w));ph,pw=psf.shape;kernel[:ph,:pw]=psf
    kernel=np.roll(kernel,(-(ph//2),-(pw//2)),(0,1))
    transfer=np.fft.fft2(kernel)
    lap=4-2*np.cos(2*np.pi*np.arange(h)/h)[:,None]-2*np.cos(2*np.pi*np.arange(w)/w)[None,:]
    expected=np.fft.ifft2(np.fft.fft2(extended)*(1+.0015)*np.conj(transfer)/(abs(transfer)**2+.0015*(1+lap**2))).real
    np.testing.assert_allclose(candidate,expected[top:top+gray.shape[0],left:left+gray.shape[1]],atol=2e-6,rtol=2e-6)
    assert info['impulse_truncation'] is False


@pytest.mark.parametrize('mode',['conservative','motion'])
def test_zero_strength_has_no_analysis_or_colour_roundtrip(mode,monkeypatch):
    image=np.random.default_rng(6).integers(0,256,(80,91,3),dtype=np.uint8)
    def forbidden(*a,**kw):raise AssertionError('must bypass')
    monkeypatch.setattr(cv2,'cvtColor',forbidden)
    monkeypatch.setattr('photorecipelab.restoration_quality._motion_inverse',forbidden)
    output,change,report,gate=restore_luma(image,mode=mode,strength=0,return_gate=True)
    assert np.array_equal(output,image) and output is not image
    assert not change.any() and not gate.any() and not report['applied']


@pytest.mark.parametrize('mode',['conservative','motion'])
def test_stripes_preserve_rgb_differences_pixels_and_full_context(mode):
    image=detail();image[:,:,0]=np.maximum(image[:,:,0],55);image[:,:,2]=np.minimum(image[:,:,2],185)
    original=image.copy()
    a,change,report,gate=restore_luma(image,mode=mode,angle=33,length=12.5,stripe_rows=17,return_gate=True)
    b=restore_luma(image,mode=mode,angle=33,length=12.5,stripe_rows=1000)[0]
    assert np.array_equal(a,b) and np.array_equal(image,original)
    delta=a.astype(np.int16)-image
    assert np.array_equal(delta[:,:,0],delta[:,:,1]) and np.array_equal(delta[:,:,1],delta[:,:,2])
    assert np.array_equal(change,np.uint8(np.minimum(abs(delta[:,:,0])*4,255)))
    assert np.array_equal(a[change==0],image[change==0])
    assert gate.shape==image.shape[:2] and report['resampling']=='none'


@pytest.mark.parametrize('noise',[3,6,12,20])
def test_flat_noise_is_not_amplified_by_default_sharpening(noise):
    clean=np.full((256,384,3),100,np.uint8);rng=np.random.default_rng(20261106)
    image=np.uint8(np.clip(clean.astype(np.float32)+rng.normal(0,noise,clean.shape),0,255))
    output=restore_luma(image)[0]
    mse=lambda a:np.mean((a.astype(np.float64)-clean)**2)
    assert mse(output)<=mse(image)*1.0001


@pytest.mark.parametrize('length,angle',[(7,15),(12.5,33),(25,0),(25,-33)])
def test_motion_recovers_known_uniform_blur(length,angle):
    clean=detail();blur=cv2.filter2D(clean,-1,motion_psf(length,angle),borderType=cv2.BORDER_REFLECT_101)
    output=restore_luma(blur,mode='motion',length=length,angle=angle)[0]
    mse=lambda a:np.mean((a[30:-30,30:-30].astype(np.float64)-clean[30:-30,30:-30])**2)
    assert mse(output)<mse(blur)*.93


def test_strength_above_one_changes_motion_response():
    image=cv2.filter2D(detail(),-1,motion_psf(7,15))
    a=restore_luma(image,mode='motion',angle=15,strength=1)[0]
    b=restore_luma(image,mode='motion',angle=15,strength=1.5)[0]
    assert np.mean(abs(a.astype(float)-b))>.1


@pytest.mark.parametrize('kwargs',[{'strength':float('nan')},{'strength':True},{'noise_protect':True},
    {'regularization':float('inf')},{'regularization':0},{'length':True},{'angle':float('nan')},{'stripe_rows':1}])
def test_invalid_settings_fail(kwargs):
    with pytest.raises(ValueError):restore_luma(detail(),**kwargs)


@pytest.mark.parametrize('mode',['conservative','motion'])
def test_cancel_has_processing_checkpoints(mode):
    def stop(message):
        if message and ('条带' in message or '频率响应' in message):raise WorkflowCancelled()
    with task_context(stop),pytest.raises(WorkflowCancelled):restore_luma(detail(),mode=mode)


@pytest.fixture(params=['conservative','motion'])
def preview(tmp_path,request):
    path=tmp_path/'原片.png';assert imwrite(path,detail())
    folder=tmp_path/'预览'
    data=run_workflow('deblur',[path],folder,parameters={'mode':request.param,'restoration_stage':'preview',
        'length':12.5,'angle':33,'regularization':.002})
    assert data['outputs'][0]=='restoration_candidate.png' and 'deblurred.png' not in data['outputs']
    image=imread(folder/'before_after.png')
    assert image.shape[0]<=1332 and image.shape[1]<=1280
    return path,folder,data


def test_confirmation_exact_bytes_without_sources_or_reprocessing(preview,tmp_path,monkeypatch):
    path,folder,data=preview;expected=(folder/'restoration_candidate.png').read_bytes();path.unlink()
    def forbidden(*a,**kw):raise AssertionError('must not recompute or decode')
    monkeypatch.setattr('photorecipelab.restoration_quality.restore_luma',forbidden)
    monkeypatch.setattr('photorecipelab.operations.read_image',forbidden)
    result=export_confirmed(folder,data['restoration_preparation'],tmp_path/'confirmed','parent')
    assert (tmp_path/'confirmed/deblurred.png').read_bytes()==expected
    assert result['restoration_confirmation']['restoration_recomputed'] is False
    (folder/'processing_gate.png').write_bytes(b'changed')
    with pytest.raises(ValueError,match='已改变'):export_confirmed(folder,data['restoration_preparation'],tmp_path/'bad','parent')


def wait(client,job):
    for _ in range(200):
        state=client.get('/api/jobs/'+job).json()
        if state['status'] in {'finished','failed','cancelled'}:return state
        time.sleep(.01)
    pytest.fail('restoration confirmation worker did not finish')


def test_api_confirmation_restart_retry_and_origin(preview,tmp_path,monkeypatch):
    _,folder,data=preview;api=importlib.import_module('photorecipelab.app')
    monkeypatch.setattr(api,'OUTPUTS',tmp_path);monkeypatch.setattr(api,'JOBS',{});monkeypatch.setattr(api,'FUTURES',{})
    parent='0123456789abcdef';folder.rename(tmp_path/parent)
    (tmp_path/parent/'job.json').write_text(json.dumps({'id':parent,'method':'deblur','status':'finished','result':data}))
    client=TestClient(api.app);url=f'/api/jobs/{parent}/restoration-export'
    assert client.post(url,json={},headers={'Origin':'https://elsewhere.example'}).status_code==403
    response=client.post(url,json={});assert response.status_code==200,response.text
    job=response.json()['job_id'];state=wait(client,job);assert state['status']=='finished',state
    assert state['result']['restoration_confirmation']['mode'] in {'conservative','motion'}
    api.JOBS.clear()
    retry=client.post(f'/api/jobs/{job}/retry');assert retry.status_code==200,retry.text
    assert wait(client,retry.json()['job_id'])['status']=='finished'
    (tmp_path/parent/'restoration_candidate.png').write_bytes(b'changed')
    assert client.post(url,json={}).status_code==409
    for future in list(api.FUTURES.values()):future.result(timeout=10)
