"""Monotone high tones, actual shared gain and exact staged exports."""
import importlib,json,time
import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient
from astropy.io import fits
from photorecipelab.astro_stretch_quality import tone_curve,stretch_linear
from photorecipelab.astro_stretch_review import REQUIRED,export_confirmed
from photorecipelab.operations import run_workflow
from photorecipelab.task_control import task_context,WorkflowCancelled


@pytest.mark.parametrize('strength',[1,8,20,40])
@pytest.mark.parametrize('black',[0,.1,.2])
@pytest.mark.parametrize('protection',[0,.7,1])
def test_curve_and_gray_output_monotone_over_full_uint16_domain(strength,black,protection):
    x=np.linspace(0,1,65536,dtype=np.float32);rgb=np.repeat(x[None,:,None],3,axis=2)
    out,_,report=stretch_linear(rgb,strength=strength,black_point=black,highlight_protect=protection)
    assert np.all(np.diff(out[0,:,0])>=0) and out.max()<=1 and out.min()>=0
    assert min(report['highlight_shoulder']['derivative_bernstein_controls'])>=-1e-12
    curve,_=tone_curve(x,strength,black,protection)
    assert np.all(np.diff(curve)>=0)
    assert abs(curve[-1]-1)<1e-12


def test_unprotected_asinh_and_actual_gain_match_independent_formula():
    rng=np.random.default_rng(71);rgb=rng.uniform(1e-6,.1,(96,128,3)).astype(np.float32);before=rgb.copy()
    out,gain,report=stretch_linear(rgb,strength=20,highlight_protect=0)
    luma=rgb.astype(float)@np.array([.2126,.7152,.0722]);mapped=np.arcsinh(luma*20)/np.arcsinh(20)
    reference=rgb*mapped[...,None]/luma[...,None]
    np.testing.assert_allclose(out,reference,rtol=6e-8,atol=3e-8);np.testing.assert_array_equal(rgb,before)
    expected=np.uint8(np.clip(128+16*np.log2(mapped/luma)+.5,0,255))
    np.testing.assert_array_equal(gain,expected)


def test_gamut_ratios_and_negative_boundary_are_explicit():
    values=np.linspace(.00001,5,256,dtype=np.float32);rgb=values[None,:,None]*np.array([.2,.4,1],np.float32)
    out,_,report=stretch_linear(rgb,strength=40)
    np.testing.assert_allclose(out[...,0]/out[...,2],.2,atol=1e-7)
    assert report['clipping_rescale_fraction']>0
    image=np.full((32,32,3),-.1,np.float32);out,_,report=stretch_linear(image)
    assert not out.any() and report['negative_input_channel_fraction']==1
    with pytest.raises(ValueError):stretch_linear(np.full((32,32,3),np.nan,np.float32))


@pytest.fixture(params=['fits','png'])
def preview(tmp_path,request):
    rng=np.random.default_rng(12);rgb=rng.uniform(0,.1,(72,96,3)).astype(np.float32)
    source=tmp_path/('输入.'+request.param)
    if request.param=='fits':fits.writeto(source,np.moveaxis(rgb,-1,0))
    else:
        from photorecipelab.image_io import imwrite
        assert imwrite(source,np.uint8(rgb*255))
    dest=tmp_path/'预览';result=run_workflow('astro_stretch',[source],dest,0,parameters={'stretch_stage':'preview','stretch_normalization':'off'})
    assert not (dest/'astro_stretch.png').exists()
    return source,dest,result


def test_confirmation_uses_identical_files_without_any_image_processing(preview,tmp_path,monkeypatch):
    source,folder,data=preview;source.unlink()
    def forbidden(*a,**kw):raise AssertionError('must not repeat decoding, denoising or stretch')
    monkeypatch.setattr('photorecipelab.operations.read_image',forbidden)
    monkeypatch.setattr('photorecipelab.editing.read_working',forbidden)
    monkeypatch.setattr('photorecipelab.tonal_quality.astro_asinh_linear',forbidden)
    monkeypatch.setattr('photorecipelab.astro_denoise.linear_multiscale_denoise',forbidden)
    dest=tmp_path/'确认';out=export_confirmed(folder,data['astro_stretch_preparation'],dest,'parent')
    assert (dest/'astro_stretch.png').read_bytes()==(folder/'astro_candidate.png').read_bytes()
    if (folder/'astro_candidate.tiff').exists():assert (dest/'astro_stretch.tiff').read_bytes()==(folder/'astro_candidate.tiff').read_bytes()
    assert out['astro_stretch_confirmation']['candidate_bytes_identical']


@pytest.mark.parametrize('name',sorted(REQUIRED))
def test_changes_to_bound_checks_rejected(preview,tmp_path,name):
    _,folder,data=preview;(folder/name).write_bytes(b'changed')
    with pytest.raises(ValueError,match='已改变'):export_confirmed(folder,data['astro_stretch_preparation'],tmp_path/'bad','parent')


def test_linear_tiff_and_pre_stretch_fits_are_bound_too(preview,tmp_path):
    _,folder,data=preview
    for name in ['astro_candidate.tiff','astro_stretch_input.fits']:
        path=folder/name
        if not path.exists():continue
        original=path.read_bytes();path.write_bytes(b'changed')
        with pytest.raises(ValueError,match='已改变'):export_confirmed(folder,data['astro_stretch_preparation'],tmp_path/'bad','parent')
        path.write_bytes(original)


def test_cancel_has_no_review_receipt(tmp_path):
    from photorecipelab.image_io import imwrite
    source=tmp_path/'a.png';imwrite(source,np.full((72,96,3),30,np.uint8))
    def stop(message):
        if message=='按条带执行单调天文拉伸':raise WorkflowCancelled()
    with task_context(stop),pytest.raises(WorkflowCancelled):run_workflow('astro_stretch',[source],tmp_path/'out',0,parameters={'stretch_stage':'preview'})
    assert not (tmp_path/'out/manifest.json').exists()


def wait(client,job):
    for _ in range(300):
        state=client.get('/api/jobs/'+job).json()
        if state['status'] in {'finished','failed','cancelled'}:return state
        time.sleep(.01)
    raise AssertionError('not finished')


def test_api_restart_retry_and_origin(preview,tmp_path,monkeypatch):
    api=importlib.import_module('photorecipelab.app');_,folder,data=preview
    monkeypatch.setattr(api,'OUTPUTS',tmp_path);monkeypatch.setattr(api,'JOBS',{});monkeypatch.setattr(api,'FUTURES',{})
    parent='e'*16;folder.rename(tmp_path/parent)
    (tmp_path/parent/'job.json').write_text(json.dumps({'id':parent,'method':'astro_stretch','status':'finished','result':data}),encoding='utf8')
    client=TestClient(api.app);url=f'/api/jobs/{parent}/astro-stretch-export'
    assert client.post(url,json={},headers={'Origin':'https://elsewhere.example'}).status_code==403
    response=client.post(url,json={});assert response.status_code==200,response.text
    child=response.json()['job_id'];assert wait(client,child)['status']=='finished'
    api.JOBS.clear();response=client.post('/api/jobs/'+child+'/retry');assert response.status_code==200,response.text
    assert wait(client,response.json()['job_id'])['status']=='finished'
    for future in list(api.FUTURES.values()):future.result(timeout=10)
