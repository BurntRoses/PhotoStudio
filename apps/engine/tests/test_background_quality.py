"""Background fidelity, contribution meaning and durable review regressions."""
import importlib
import json
import time

import cv2
import numpy as np
import pytest
import tifffile
from fastapi.testclient import TestClient

from photorecipelab.background_quality import estimate_background, DiskFrame
from photorecipelab.background_review import export_confirmed
from photorecipelab.image_io import imread, imwrite
from photorecipelab.operations import run_workflow
from photorecipelab.task_control import task_context, WorkflowCancelled


def noisy_scene():
    rng=np.random.default_rng(20261106)
    image=np.zeros((80,150,3),np.uint8)+80
    image[:,:,0]=np.arange(150)[None]+45
    cv2.putText(image,'TEST',(5,50),cv2.FONT_HERSHEY_SIMPLEX,.7,(140,220,200),2)
    frames=[]
    for i in range(11):
        frame=np.uint8(np.clip(image.astype(np.float32)+rng.normal(0,6,image.shape)+.5,0,255))
        frame[20:40,8+i*11:25+i*11]=(20,220,40)
        frames.append(frame)
    return image,frames


def test_robust_averaging_reduces_noise_without_smearing_moving_objects():
    truth,frames=noisy_scene()
    candidate,occupancy,agreement,report,support=estimate_background(frames,return_support=True)
    source=estimate_background(frames,mode='medoid')[0]
    median=estimate_background(frames,mode='median')[0]
    mse=lambda image:np.mean((image.astype(float)-truth)**2)
    assert mse(candidate)<mse(source)*.65 and mse(candidate)<mse(median)
    assert support.dtype==np.float32 and support.min()>=1 and support.max()<=len(frames)+1e-5
    assert report['mean_effective_support']>5
    assert report['exposure_normalization'] is False


@pytest.mark.parametrize('noise',[2,6,12,24])
def test_native_noise_estimate_matches_independent_mixed_difference(noise):
    from photorecipelab.background_quality import _temporal_noise
    rng=np.random.default_rng(20261107)
    # A linear ramp has zero mixed second derivative; independent RGB noise
    # remains. Compute only the same declared native positions independently.
    y,x=np.indices((113,257));ramp=80+.12*x+.08*y
    frames=[np.uint8(np.clip(ramp[:,:,None]+rng.normal(0,noise,(113,257,3))+.5,0,255)) for _ in range(5)]
    sigma,measured=_temporal_noise(frames)
    expected=[];ys=np.unique(np.linspace(2,110,12).astype(int));xs=np.arange(2,255)
    for index in range(0,len(frames)-1,2):
        frame=frames[index].astype(float)-frames[index+1].astype(float)
        values=np.zeros((len(ys),len(xs),3),np.float64)
        for dy,wy in [(-1,1),(0,-2),(1,1)]:
            for dx,wx in [(-1,1),(0,-2),(1,1)]:
                values+=wy*wx*frame[(ys+dy)[:,None],(xs+dx)[None,:]].astype(float)
        values=values.ravel();values-=np.median(values)
        expected.append(float(np.median(np.abs(values))/(6*np.sqrt(2)*.67448975)))
    np.testing.assert_allclose(measured,expected,rtol=1e-7,atol=1e-7)
    assert abs(sigma/noise-1)<.06


def test_high_noise_support_improves_without_smoothing_or_changing_geometry():
    rng=np.random.default_rng(94)
    truth=np.full((96,160,3),100,np.uint8)
    truth[:,80:]=(60,140,210)
    frames=[]
    for i in range(11):
        image=np.uint8(np.clip(truth.astype(float)+rng.normal(0,12,truth.shape)+.5,0,255))
        image[30:50,5+i*12:20+i*12]=(230,20,30);frames.append(image)
    fixed=estimate_background(frames,noise_model='fixed',return_support=True)
    adaptive=estimate_background(frames,return_support=True)
    mse=lambda image:np.mean((image.astype(float)-truth)**2)
    assert mse(adaptive[0])<mse(fixed[0])*.8
    assert adaptive[3]['mean_effective_support']>fixed[3]['mean_effective_support']
    assert adaptive[3]['robust_cutoff_cap_codes']>24
    np.testing.assert_array_equal(adaptive[1],fixed[1])
    np.testing.assert_array_equal(adaptive[2],fixed[2])  # diagnostic threshold remains fixed
    # Spatial noise estimate changes weights, never spatially mixes RGB.
    assert abs(adaptive[0][:,79].astype(float).mean()-truth[:,79].mean())<2
    assert abs(adaptive[0][:,80].astype(float).mean()-truth[:,80].mean())<2


@pytest.mark.parametrize('mode,noise_model',[('medoid','adaptive'),('median','adaptive'),('robust','fixed')])
def test_noise_measurement_bypassed_when_unused(monkeypatch,mode,noise_model):
    def forbidden(*a,**kw):raise AssertionError('noise scan is not used')
    monkeypatch.setattr('photorecipelab.background_quality._temporal_noise',forbidden)
    result=estimate_background(noisy_scene()[1],mode=mode,noise_model=noise_model)
    assert result[3]['temporal_noise_sigma_codes'] is None


def test_noise_probe_native_row_windows_and_cancellation():
    from photorecipelab.background_quality import _temporal_noise
    frame=np.full((1000,2000,3),100,np.uint8)
    class NativeRows:
        shape=frame.shape
        def __getitem__(self,rows):
            assert rows.stop-rows.start==3
            return frame[rows]
    assert _temporal_noise([NativeRows()]*5)[0]==0
    def stop(message):
        if message and '原像素背景噪声' in message:raise WorkflowCancelled()
    with task_context(stop),pytest.raises(WorkflowCancelled):estimate_background(noisy_scene()[1])


def test_shared_high_frequency_texture_is_not_noise_or_extra_processing():
    from photorecipelab.background_quality import _temporal_noise
    rng=np.random.default_rng(72)
    texture=rng.integers(45,195,(96,160,3),dtype=np.uint8)
    frames=[np.uint8(np.clip(texture.astype(float)+rng.normal(0,2,texture.shape)+.5,0,255)) for _ in range(11)]
    sigma,_=_temporal_noise(frames)
    assert 1.8<sigma<2.2
    a=estimate_background(frames,return_support=True)
    b=estimate_background(frames,noise_model='fixed',return_support=True)
    for index in [0,1,2,4]:np.testing.assert_array_equal(a[index],b[index])
    assert a[3]['robust_cutoff_cap_codes']==24


def test_alternating_colours_no_central_observation_uses_real_source():
    colours=[(255,0,0),(0,255,0),(0,0,255)]
    frames=[np.full((20,30,3),c,np.uint8) for c in colours]
    result,_,agreement,report,support=estimate_background(frames,return_support=True)
    assert tuple(result[0,0]) in colours and report['fallback_source_fraction']==1
    assert np.all(support==1) and not agreement.any()
    # Stable saturated colour must not be flagged by cross-channel span.
    report=estimate_background([frames[0]]*5)[3]
    assert report['variable_area_fraction']==0


def test_kish_support_and_persistent_occlusion_are_separate_from_truth():
    # Identical five observed occluders are indistinguishable from five actual
    # background observations: diagnostics cannot certify physical visibility.
    frames=[np.full((16,17,3),100,np.uint8) for _ in range(7)]
    for image in frames[:5]:image[4:12,4:12]=(20,210,60)
    result,_,agreement,report,support=estimate_background(frames,return_support=True)
    np.testing.assert_array_equal(result[6,6],(20,210,60))
    assert support[6,6]==5 and agreement[6,6]>128
    assert '不证明真实背景' in report['warning']
    assert estimate_background(frames,mode='medoid',return_support=True)[4].max()==1
    assert np.isnan(estimate_background(frames,mode='median',return_support=True)[4]).all()


def test_disk_row_reader_and_adaptive_stripes_match_resident_arrays(tmp_path,monkeypatch):
    from photorecipelab import background_quality as module
    _,frames=noisy_scene();path=tmp_path/'frames.dat'
    with path.open('wb') as stream:
        for frame in frames:frame.tofile(stream)
    disk=[DiskFrame(path,i,frames[0].shape) for i in range(len(frames))]
    # Force one-row reduction to check partition boundaries and memory budget.
    monkeypatch.setattr(module,'SCRATCH_BYTES',1)
    a=estimate_background(disk,return_support=True)
    monkeypatch.setattr(module,'SCRATCH_BYTES',64*1024**2)
    b=estimate_background(frames,stripe=1000,return_support=True)
    for i in [0,1,2,4]:np.testing.assert_array_equal(a[i],b[i])
    assert a[3]['row_stripe']==1


@pytest.mark.parametrize('options',[{'threshold':True},{'threshold':float('nan')},{'threshold':float('inf')},
    {'stripe':0},{'stripe':1.5},{'mode':'other'},{'noise_model':'other'}])
def test_invalid_settings_fail(options):
    with pytest.raises(ValueError):estimate_background(noisy_scene()[1],**options)


def test_cancel_during_disk_staging_cleans_cache(tmp_path):
    paths=[]
    for i,image in enumerate(noisy_scene()[1]):
        path=tmp_path/f'{i}.png';assert imwrite(path,image);paths.append(path)
    def cancel(message):
        if message and '暂存背景' in message:raise WorkflowCancelled()
    with task_context(cancel),pytest.raises(WorkflowCancelled):run_workflow('median',paths,tmp_path/'out')
    assert not list((tmp_path/'out').glob('.median-work-*'))
    def cancel_core(message):
        if message and '背景条带' in message:raise WorkflowCancelled()
    with task_context(cancel_core),pytest.raises(WorkflowCancelled):estimate_background(noisy_scene()[1])


def test_registered_path_reuses_prepared_pixels_and_same_reducer(tmp_path,monkeypatch):
    from pathlib import Path
    from photorecipelab import operations
    _,frames=noisy_scene()
    metadata={'aligned':True,'cropped':True,'crop_rect':[2,3,150,80]}
    monkeypatch.setattr(operations,'_load_all',lambda *a,**kw:(frames,metadata,[None]*len(frames)))
    result=run_workflow('median',[Path(f'{i}.png') for i in range(len(frames))],tmp_path,
        auto_align=True,auto_crop=True,parameters={'background_stage':'preview'})
    np.testing.assert_array_equal(imread(tmp_path/'background_candidate.png'),estimate_background(frames)[0])
    report=json.loads((tmp_path/'background_report.json').read_text(encoding='utf8'))
    assert report['registration']==metadata and report['temporary_bytes']==0
    assert 'background_preparation' in result


@pytest.fixture(params=['robust','medoid','median'])
def preview(tmp_path,request):
    paths=[]
    for i,image in enumerate(noisy_scene()[1]):
        path=tmp_path/f'原片{i}.png';assert imwrite(path,image);paths.append(path)
    folder=tmp_path/'预览'
    data=run_workflow('median',paths,folder,0,parameters={'background_mode':request.param,'background_stage':'preview'})
    assert 'result.png' not in data['outputs'] and 'background_candidate.png' in data['outputs']
    assert tifffile.imread(folder/'background_support.tiff').dtype==np.float32
    assert imread(folder/'background_preview.jpg').shape[1]<=1280
    return paths,folder,data


def test_confirmation_never_reads_sources_or_recomputes(preview,tmp_path,monkeypatch):
    paths,folder,data=preview
    expected=(folder/'background_candidate.png').read_bytes()
    for path in paths:path.unlink()
    def forbidden(*a,**kw):raise AssertionError('must use inspected bytes')
    monkeypatch.setattr('photorecipelab.operations.read_image',forbidden)
    monkeypatch.setattr('photorecipelab.background_quality.estimate_background',forbidden)
    result=export_confirmed(folder,data['background_preparation'],tmp_path/'confirmed','source')
    assert (tmp_path/'confirmed/result.png').read_bytes()==expected
    assert result['background_confirmation']['background_recomputed'] is False
    (folder/'background_support.tiff').write_bytes(b'changed')
    with pytest.raises(ValueError,match='已改变'):export_confirmed(folder,data['background_preparation'],tmp_path/'bad','source')


def wait(client,job):
    for _ in range(300):
        result=client.get('/api/jobs/'+job).json()
        if result['status'] in {'finished','failed','cancelled'}:return result
        time.sleep(.01)
    pytest.fail('background confirmation did not finish')


def test_api_confirmation_restart_retry_and_origin(preview,tmp_path,monkeypatch):
    _,folder,data=preview;api=importlib.import_module('photorecipelab.app')
    monkeypatch.setattr(api,'OUTPUTS',tmp_path);monkeypatch.setattr(api,'JOBS',{});monkeypatch.setattr(api,'FUTURES',{})
    parent='0123456789abcdef';folder.rename(tmp_path/parent)
    (tmp_path/parent/'job.json').write_text(json.dumps({'id':parent,'method':'median','status':'finished','result':data}))
    client=TestClient(api.app);url=f'/api/jobs/{parent}/background-export'
    assert client.post(url,json={},headers={'Origin':'https://elsewhere.example'}).status_code==403
    response=client.post(url,json={});assert response.status_code==200,response.text
    job=response.json()['job_id'];assert wait(client,job)['status']=='finished'
    api.JOBS.clear()
    retry=client.post(f'/api/jobs/{job}/retry');assert retry.status_code==200,retry.text
    assert wait(client,retry.json()['job_id'])['status']=='finished'
    (tmp_path/parent/'background_candidate.png').write_bytes(b'changed')
    assert client.post(url,json={}).status_code==409
    for future in list(api.FUTURES.values()):future.result(timeout=10)
