"""Local contrast: noise, colour, no-op, stripe support and durable review."""
import importlib,json,time
import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from photorecipelab.contrast_quality import enhance_contrast,_LINEAR
from photorecipelab.contrast_review import export_confirmed
from photorecipelab.image_io import imread,imwrite
from photorecipelab.operations import run_workflow,WorkflowError
from photorecipelab.parameters import validate_parameters
from photorecipelab.task_control import task_context,WorkflowCancelled


def scene():
    y,x=np.indices((97,153));gray=np.uint8(60+x*.25+8*np.sin(x/3)+6*np.cos(y/4))
    return cv2.merge([gray,gray,gray])


def test_zero_mix_bypasses_all_colour_and_clahe(monkeypatch):
    image=np.random.default_rng(7).integers(0,256,(80,96,3),dtype=np.uint8)
    def forbidden(*a,**kw):raise AssertionError('no analysis needed')
    monkeypatch.setattr(cv2,'cvtColor',forbidden);monkeypatch.setattr(cv2,'createCLAHE',forbidden)
    monkeypatch.setattr('photorecipelab.contrast_quality._constant_colour',forbidden)
    monkeypatch.setattr('photorecipelab.contrast_quality._gain_tables',forbidden)
    result,change,report,gate=enhance_contrast(image,mix=0,return_gate=True)
    np.testing.assert_array_equal(result,image)
    assert not change.any() and not gate.any() and not report['applied']


@pytest.mark.parametrize('mix,protect,sigma',[(.75,.6,0),(.75,.6,6),(1,0,14),(.05,1,2.5)])
def test_finite_gain_domain_matches_independent_double_precision(mix,protect,sigma):
    from photorecipelab.contrast_quality import _gain_tables
    weights,gains=_gain_tables(mix,protect,sigma)
    assert gains.shape==(256,511) and gains.dtype==np.float32
    assert np.isfinite(gains).all() and np.all(gains>=0)
    # Entire finite domain, including black, negative and saturated targets.
    l=np.arange(256,dtype=np.float64)
    weight=mix*(1-protect*(1-np.minimum(l/48,1)))*(1-protect*sigma/(sigma+3))*np.clip((255-l)/25,0,1)
    target=np.clip(l[:,None]+np.arange(-255,256)[None,:]*weight[:,None],0,255)*(100/255)
    y=np.where(target>8,((target+16)/116)**3,target*(27/24389))
    original=l*(100/255)
    original=np.where(original>8,((original+16)/116)**3,original*(27/24389))
    expected=np.divide(y,original[:,None],out=np.ones_like(y),where=original[:,None]>0)
    np.testing.assert_allclose(weights,weight,atol=2e-7,rtol=2e-6)
    np.testing.assert_allclose(gains,expected,atol=2e-5,rtol=2e-6)
    np.testing.assert_array_equal(gains[:,255],np.ones(256))


def test_constant_probe_checks_last_stripe_and_can_cancel():
    from photorecipelab.contrast_quality import _constant_colour
    image=np.full((65,79,3),(15,50,110),np.uint8)
    assert _constant_colour(image,8)
    image[-1,-1,2]+=1
    assert not _constant_colour(image,8)
    calls=[]
    def stop(message):
        calls.append(message)
        if len(calls)==3:raise WorkflowCancelled()
    with task_context(stop),pytest.raises(WorkflowCancelled):
        enhance_contrast(np.full_like(image,30),stripe_rows=8)


@pytest.mark.parametrize('mix,protect',[(np.float64(.75),np.float64(.6)),
    (np.float32(.05),np.float32(.9)),(np.int64(1),np.int64(0))])
def test_numpy_numeric_parameters_match_python_working_precision(mix,protect):
    image=np.random.default_rng(41).integers(0,256,(53,67,3),dtype=np.uint8)
    actual=enhance_contrast(image,mix=mix,shadow_protect=protect,return_gate=True)
    expected=enhance_contrast(image,mix=float(mix),shadow_protect=float(protect),return_gate=True)
    for i in (0,1,3):np.testing.assert_array_equal(actual[i],expected[i])
    assert actual[2]==expected[2]


@pytest.mark.parametrize('colour',[(0,0,0),(0,0,255),(255,255,255),(17,54,131)])
def test_constant_colour_no_spurious_detail_or_colour(colour):
    image=np.full((73,91,3),colour,np.uint8)
    output=enhance_contrast(image)[0]
    np.testing.assert_array_equal(output,image)


@pytest.mark.parametrize('level',[20,80,150])
def test_flat_noise_amplification_bounded_at_default(level):
    rng=np.random.default_rng(20261106)
    image=np.uint8(np.clip(level+rng.normal(0,6,(256,384,3))+.5,0,255))
    output,_,report=enhance_contrast(image)
    assert output.std()<image.std()*1.12
    assert report['noise_sigma_lightness_codes']>0


def test_common_linear_gain_preserves_chromaticity_and_zero_channels():
    h,w=128,192;levels=np.tile(np.arange(w,dtype=np.float32)/w,(h,1))
    linear=levels[:,:,None]*np.float32([.04,.13,.55])+.001
    codes=np.where(linear<=.0031308,linear*12.92,1.055*linear**(1/2.4)-.055)
    image=np.uint8(np.clip(codes*255+.5,0,255));image[:8,:,0]=0
    output=enhance_contrast(image,shadow_protect=0)[0]
    before=_LINEAR[image];after=_LINEAR[output]
    # A common gain must be consistent with the independent quantization
    # interval of every channel, including low-signal colours where ratios
    # alone exaggerate a single 8-bit rounding step.
    def decode(values):
        return np.where(values<=.04045,values/12.92,((values+.055)/1.055)**2.4)
    lower=decode(np.maximum(0,output.astype(float)-.501)/255)
    upper=decode(np.minimum(255,output.astype(float)+.501)/255)
    lo=np.divide(lower,before,out=np.zeros_like(lower),where=before>0).max(axis=2)
    hi=np.divide(upper,before,out=np.full_like(upper,np.inf),where=before>0).min(axis=2)
    assert np.all(lo<=hi+2e-6)
    assert not output[:8,:,0].any()
    assert np.abs(output.astype(int)-image).sum()>1000


def test_real_context_stripes_match_whole_image():
    image=np.random.default_rng(8).integers(35,195,(139,159,3),dtype=np.uint8)
    a=enhance_contrast(image,stripe_rows=7,return_gate=True)
    b=enhance_contrast(image,stripe_rows=1000,return_gate=True)
    for i in [0,1,3]:np.testing.assert_array_equal(a[i],b[i])


def test_noise_gate_does_not_outline_constant_tone_near_an_edge():
    image=np.full((96,192,3),120,np.uint8);image[:,:96]=35
    *_,gate=enhance_contrast(image,return_gate=True)
    # Same source tone has the same protection beside and away from an edge.
    # A local variance mask otherwise outlines branches against smooth sky.
    np.testing.assert_array_equal(gate[:,96],gate[:,-10])
    np.testing.assert_array_equal(gate[:,95],gate[:,10])


@pytest.mark.parametrize('kwargs',[{'mix':float('nan')},{'mix':True},{'grid':8.5},{'grid':True},
    {'clip':float('inf')},{'shadow_protect':float('nan')},{'stripe_rows':0}])
def test_invalid_parameters(kwargs):
    with pytest.raises(ValueError):enhance_contrast(scene(),**kwargs)
    with pytest.raises(WorkflowError,match='整数'):validate_parameters('clahe',{'tile_grid':8.5})


def test_cancel_at_processing_stripe():
    def stop(message):
        if message and '应用保色' in message:raise WorkflowCancelled()
    with task_context(stop),pytest.raises(WorkflowCancelled):enhance_contrast(scene())


@pytest.fixture
def preview(tmp_path):
    path=tmp_path/'照片.png';assert imwrite(path,scene());folder=tmp_path/'预览'
    result=run_workflow('clahe',[path],folder,0,parameters={'contrast_stage':'preview'})
    assert result['outputs'][0]=='contrast_candidate.png' and 'local_contrast.png' not in result['outputs']
    assert imread(folder/'contrast_preview.jpg').shape[1]<=1280
    return path,folder,result


def test_exact_confirmed_bytes_without_decode_or_filter(preview,tmp_path,monkeypatch):
    path,folder,data=preview;path.unlink();expected=(folder/'contrast_candidate.png').read_bytes()
    def forbidden(*a,**kw):raise AssertionError('must not reprocess')
    monkeypatch.setattr('photorecipelab.operations.read_image',forbidden)
    monkeypatch.setattr('photorecipelab.contrast_quality.enhance_contrast',forbidden)
    result=export_confirmed(folder,data['contrast_preparation'],tmp_path/'confirmed','parent')
    assert (tmp_path/'confirmed/local_contrast.png').read_bytes()==expected
    assert result['contrast_confirmation']['contrast_recomputed'] is False
    (folder/'contrast_gate.png').write_bytes(b'changed')
    with pytest.raises(ValueError,match='已改变'):export_confirmed(folder,data['contrast_preparation'],tmp_path/'bad','parent')


def wait(client,job):
    for _ in range(300):
        state=client.get('/api/jobs/'+job).json()
        if state['status'] in {'finished','failed','cancelled'}:return state
        time.sleep(.01)
    pytest.fail('timed out')


def test_api_restart_retry_origin_and_modified_candidate(preview,tmp_path,monkeypatch):
    _,folder,data=preview;api=importlib.import_module('photorecipelab.app')
    monkeypatch.setattr(api,'OUTPUTS',tmp_path);monkeypatch.setattr(api,'JOBS',{});monkeypatch.setattr(api,'FUTURES',{})
    parent='0123456789abcdef';folder.rename(tmp_path/parent)
    (tmp_path/parent/'job.json').write_text(json.dumps({'id':parent,'method':'clahe','status':'finished','result':data}),encoding='utf8')
    client=TestClient(api.app);url=f'/api/jobs/{parent}/contrast-export'
    assert client.post(url,json={},headers={'Origin':'https://elsewhere.example'}).status_code==403
    r=client.post(url,json={});assert r.status_code==200,r.text
    child=r.json()['job_id'];assert wait(client,child)['status']=='finished'
    api.JOBS.clear();r=client.post('/api/jobs/'+child+'/retry');assert r.status_code==200,r.text
    assert wait(client,r.json()['job_id'])['status']=='finished'
    (tmp_path/parent/'contrast_candidate.png').write_bytes(b'changed')
    assert client.post(url,json={}).status_code==409
    for future in list(api.FUTURES.values()):future.result(timeout=10)
