"""Linear background truth, signal preservation, padding and output regressions."""
import json
import cv2
import numpy as np
import pytest
from astropy.io import fits
from photorecipelab.astro_background import neutralize_background
from photorecipelab.operations import run_workflow, WorkflowError
from photorecipelab.editing import read_working


def field(gradient=False):
    h,w=256,384
    y,x=np.mgrid[:h,:w].astype(np.float32)
    signal=np.zeros((h,w,3),np.float32)
    rng=np.random.default_rng(234)
    for _ in range(45):
        cx,cy=rng.uniform(10,w-10),rng.uniform(10,h-10)
        colour=rng.uniform(.002,.008,3).astype(np.float32)
        signal+=np.exp(-((x-cx)**2+(y-cy)**2)/3)[...,None]*colour
    signal+=np.exp(-((x-200)**2/500+(y-135)**2/250))[...,None]*np.float32([.001,.0004,.0008])
    base=np.float32([.0007,.0012,.0005])
    background=np.broadcast_to(base,signal.shape).copy()
    if gradient:
        background+=(2*x/(w-1)-1)[...,None]*np.float32([.00015,-.00012,.0001])
        background+=(2*y/(h-1)-1)[...,None]*np.float32([.00008,.0001,-.00005])
    noisy=signal+background+rng.normal(0,.000012,signal.shape).astype(np.float32)
    return noisy,signal,background


def test_constant_neutralization_keeps_local_star_flux_and_input():
    rgb,signal,background=field()
    before=rgb.copy()
    result,report=neutralize_background(rgb,mode='auto')
    np.testing.assert_array_equal(rgb,before)
    sky=signal.max(axis=2)<1e-7
    med=np.median(result[sky],axis=0)
    assert np.ptp(med)<2e-6
    # An additive correction cannot change a star's excess above local sky.
    np.testing.assert_allclose(result[128,194]-result[20,20],rgb[128,194]-rgb[20,20],atol=2e-9)
    assert report['applied'] and report['review_required']
    assert report['selected_samples']>10


def test_plane_removes_known_gradient_without_removing_nebula():
    rgb,signal,background=field(True)
    result,report=neutralize_background(rgb,mode='gradient')
    target=np.float32([.0007,.0012,.0005])@np.float32([.2126,.7152,.0722])
    truth=rgb-background+target
    assert np.abs(result-truth).mean()<3e-6
    assert report['model']=='plane'
    assert abs(result[135,200,0]-truth[135,200,0])<5e-6


def test_padding_is_not_a_background_sample_or_filled_with_colour():
    rgb,_,_=field()
    rgb[:25]=0;rgb[:,:25]=0
    result,report=neutralize_background(rgb,mode='gradient')
    assert not result[:25].any() and not result[:,:25].any()
    assert all(s['rect'][0]>=25 and s['rect'][1]>=25 for s in report['samples'] if s['selected'])


def test_region_median_is_exact_and_negative_values_survive():
    rgb=np.full((64,96,3),[.002,.004,.001],np.float32)
    rgb[50:60,50:60]=[.0002,.0002,.0002]
    result,report=neutralize_background(rgb,mode='region',region=[0,0,.5,.5])
    assert np.ptp(result[10,10])<1e-9
    assert result[55,55,1]<0
    assert not report['review_required']


@pytest.mark.parametrize('region',[[.4,0,.2,1],[0,0,.01,.01],[0,0,float('nan'),1]])
def test_invalid_background_region_fails(region):
    with pytest.raises(ValueError):neutralize_background(np.ones((64,96,3),np.float32),mode='region',region=region)


def test_off_and_no_valid_samples_leave_input_unchanged():
    rgb=np.zeros((40,60,3),np.float32)
    for mode in ['off','auto','gradient']:
        result,report=neutralize_background(rgb,mode=mode)
        np.testing.assert_array_equal(result,rgb)
        assert not report['applied']


def test_linear_fits_can_be_reprocessed_without_recalibration(tmp_path):
    rgb,_,_=field()
    source=tmp_path/'linear.fits'
    fits.writeto(source,np.moveaxis(rgb,-1,0))
    original=source.read_bytes()
    dest=tmp_path/'out'
    result=run_workflow('astro_stretch',[source],dest,max_edge=0,parameters={'background_mode':'auto'})
    assert 'astro_background_corrected.fits' in result['outputs']
    corrected,meta=read_working(dest/'astro_background_corrected.fits')
    expected,report=neutralize_background(rgb)
    np.testing.assert_array_equal(corrected,expected)
    assert source.read_bytes()==original
    assert meta['source_bit_depth']==32
    assert cv2.imread(str(dest/'astro_stretch_background_samples.png')).shape[1]==rgb.shape[1]
    assert json.loads((dest/'astro_stretch_report.json').read_text())['background']['applied']


def test_non_linear_jpeg_background_request_is_explicitly_rejected(tmp_path):
    path=tmp_path/'image.jpg';cv2.imwrite(str(path),np.full((48,64,3),100,np.uint8))
    with pytest.raises(WorkflowError,match='线性'):
        run_workflow('astro_stretch',[path],tmp_path/'out',parameters={'background_mode':'auto'})


def test_deep_sky_render_keeps_uncorrected_linear_fits(tmp_path):
    from photorecipelab.astronomy import save_linear
    rgb,_,_=field()
    corrected,report=neutralize_background(rgb)
    result=save_linear(rgb,tmp_path,'deep_sky',{'source':{'working_space':'linear camera RGB (no profile)'},'background':report},display_rgb=corrected)
    saved,meta=read_working(tmp_path/'deep_sky.fits')
    np.testing.assert_array_equal(saved,rgb)
    assert meta['working_space']=='linear camera RGB (no profile)'
    record=json.loads((tmp_path/'deep_sky_report.json').read_text())
    assert record['display_stretch']['algorithm']=='linear-float-luminance-coupled-asinh'
    assert record['display_stretch']['clipping_rescale_fraction']>=0
    assert 'deep_sky.fits' in result['outputs']


def test_invalid_region_fails_before_loading_or_calibration(tmp_path):
    # Nonexistent source paths ensure validation wins over decoding/Siril work.
    for method,count in [('astro_stack',3),('astro_stretch',1)]:
        with pytest.raises(WorkflowError,match='背景区域'):
            run_workflow(method,[tmp_path/f'{i}.fits' for i in range(count)],tmp_path/method,
                         parameters={'background_mode':'region','background_left':.8,'background_right':.2})


def test_small_region_is_rejected_from_metadata_before_siril(tmp_path,monkeypatch):
    from photorecipelab import astronomy
    path=tmp_path/'light.fits'
    monkeypatch.setattr(astronomy,'calibration_groups',lambda *a:({'light':[path]},{path.name:{'width':3008,'height':3008}}))
    monkeypatch.setattr(astronomy,'check_siril',lambda:pytest.fail('Siril must not start for an invalid background region'))
    with pytest.raises(WorkflowError,match='8×8'):
        astronomy.deep_sky([path],tmp_path/'out',{'roles':['light']},
                           {'background_mode':'region','background_right':.001,'background_bottom':.001})
