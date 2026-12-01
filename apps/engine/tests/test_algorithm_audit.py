"""Regression evidence for failures found in the real-sequence audit."""
import json

import cv2
import numpy as np
import pytest

from photorecipelab.operations import WorkflowError, _crop_to_intersection, _warp_with_mask, run_workflow
from photorecipelab.quality_fusion import focus_fusion
from photorecipelab.scene_quality import time_gradient
from photorecipelab.scene_core import srgb_to_linear, linear_to_srgb, ease_weights


def test_focus_preserves_resolved_fine_foreground_and_background():
    # A thin textured foreground beside a defocused high-contrast background
    # reproduces why gradient-only focus weights dilute fine pistil detail.
    rng = np.random.default_rng(52)
    truth = np.full((192,256,3),120,np.uint8)
    truth[24:168,24:100] = rng.integers(60,175,(144,76,3),dtype=np.uint8)
    truth[24:168,155:230] = rng.integers(25,235,(144,75,3),dtype=np.uint8)
    blur = cv2.GaussianBlur(truth,(0,0),3)
    a,b = blur.copy(),blur.copy()
    a[:,:115] = truth[:,:115]
    b[:,135:] = truth[:,135:]
    output,_,_,report = focus_fusion([a,b])
    for x1,x2 in [(34,90),(165,220)]:
        roi = np.s_[40:150,x1:x2]
        assert np.abs(output[roi].astype(float)-truth[roi]).mean()<2
    assert report['pyramid_storage']=='one-source-and-one-colour-at-a-time; planar reconstruction'


def test_focus_identical_frames_are_lossless_and_uncertain():
    rng = np.random.default_rng(74)
    image = rng.integers(0,256,(101,133,3),dtype=np.uint8)
    output,_,confidence,_ = focus_fusion([image]*4)
    assert np.array_equal(output,image)
    assert not confidence.any()


def test_focus_source_map_preserves_three_frame_indices_without_uint8_wrap():
    rng=np.random.default_rng(12)
    sharp=rng.integers(20,240,(160,240,3),dtype=np.uint8)
    blur=cv2.GaussianBlur(sharp,(0,0),4)
    frames=[]
    for index in range(3):
        image=blur.copy();image[:,index*80:(index+1)*80]=sharp[:,index*80:(index+1)*80]
        frames.append(image)
    _,source,_,_=focus_fusion(frames,smoothing=2)
    for index,expected in enumerate([0,127,255]):
        assert np.median(source[20:-20,index*80+20:(index+1)*80-20])==expected


def test_crop_can_move_to_preserve_one_sided_overlap():
    image = np.full((100,200,3),180,np.uint8)
    mask = np.full((100,200),255,np.uint8)
    mask[:,:20]=0
    cropped,(x,y,w,h) = _crop_to_intersection([image],[mask])
    assert w>=179 and h>=89 and x>=20
    assert np.all(mask[y:y+h,x:x+w])
    assert cropped[0].shape[:2]==(h,w)


def test_subpixel_border_is_not_valid_support():
    image = np.full((100,120,3),255,np.uint8)
    out,mask = _warp_with_mask(image,np.float32([[1,0,.3],[0,1,0]]),(120,100),inverse=False)
    assert not mask[:,0].any()
    assert np.all(out[mask>0]==255)


@pytest.mark.parametrize('direction',['horizontal','vertical'])
@pytest.mark.parametrize('space',['linear','srgb'])
def test_vector_gradient_matches_per_pixel_reference(direction,space):
    rng = np.random.default_rng(82)
    images = [rng.integers(10,240,(65,99,3),dtype=np.uint8) for _ in range(7)]
    output,_,_,_ = time_gradient(images,direction=direction,colour_space=space,stripe=17)
    length = 99 if direction=='horizontal' else 65
    for position in range(length):
        t = np.linspace(0,6,length,dtype=np.float32)[position]
        k = int(t); alpha = float(ease_weights(t-k))
        region = (slice(None),position) if direction=='horizontal' else (position,slice(None))
        a,b = images[k][region].astype(np.float32),images[min(6,k+1)][region].astype(np.float32)
        if space=='linear':a,b = srgb_to_linear(a),srgb_to_linear(b)
        expected = (1-alpha)*a+alpha*b
        if space=='linear':expected=linear_to_srgb(expected)
        assert np.max(np.abs(output[region].astype(float)-np.clip(expected+.5,0,255).astype(np.uint8)))<=1


@pytest.mark.parametrize('method',['gradient_blend','motion_trail','focus'])
def test_order_sensitive_workflows_preserve_user_sequence(tmp_path,method):
    paths=[]
    for i,name in enumerate(['z.png','a.png','x.png','b.png']):
        path=tmp_path/name
        cv2.imwrite(str(path),np.full((80,96,3),30+i*35,np.uint8))
        paths.append(path)
    result=run_workflow(method,paths,tmp_path/'out',auto_align=False,auto_crop=False)
    assert result['files']==[p.name for p in paths]


@pytest.mark.parametrize('method',['develop','clahe','astro_stretch','channel_align','deblur'])
def test_single_photo_workflows_never_silently_discard_inputs(tmp_path,method):
    with pytest.raises(WorkflowError,match='一张'):
        run_workflow(method,[tmp_path/'a.jpg',tmp_path/'b.jpg'],tmp_path/'out')


def test_linear_stretch_retains_sub_8bit_signal_and_ratios(tmp_path):
    import tifffile
    values=np.linspace(.00001,.001,256,dtype=np.float32)
    rgb=np.broadcast_to(values[None,:,None]*np.float32([.4,.7,1]),(80,256,3)).copy()
    source=tmp_path/'faint.tiff';tifffile.imwrite(source,rgb,photometric='rgb')
    dest=tmp_path/'out'
    run_workflow('astro_stretch',[source],dest,parameters={'stretch_encoding':'linear','strength':40,'stretch_normalization':'off'})
    image=tifffile.imread(dest/'astro_stretch.tiff')
    report=json.loads((dest/'astro_stretch_report.json').read_text(encoding='utf8'))
    assert image.dtype==np.uint16 and len(np.unique(image[20,:,1]))>200
    assert report['working_bit_depth']==32 and report['source']['input_encoding']=='linear'
    from photorecipelab.tonal_quality import astro_asinh_linear
    linear,_,_=astro_asinh_linear(rgb)
    assert np.allclose(linear[...,0]/linear[...,2],.4,atol=1e-6)


def test_normal_decoder_scales_16bit_grayscale_without_clipping(tmp_path):
    import tifffile
    from photorecipelab.operations import read_image
    ramp=np.broadcast_to(np.linspace(0,65535,256,dtype=np.uint16),(64,256)).copy()
    path=tmp_path/'ramp.tif';tifffile.imwrite(path,ramp)
    decoded=read_image(path,0)
    assert np.max(np.abs(decoded[30,:,0].astype(int)-np.arange(256)))<=1


def test_phase_window_does_not_corrupt_precision_quality_proxies(monkeypatch):
    from photorecipelab.precision_geometry import register_translation16
    # Highly correlated, small hand tremor, like the HDR+ real burst. The old
    # quality check compared a windowed reference against an unwindowed result.
    rng=np.random.default_rng(91)
    image=cv2.GaussianBlur(rng.integers(2000,42000,(240,320,3),dtype=np.uint16),(0,0),1.2)
    shifted=cv2.warpAffine(image,np.float32([[1,0,.7],[0,1,-.4]]),(320,240),borderMode=cv2.BORDER_REFLECT_101)
    out,mask,report=register_translation16(image,shifted)
    assert report['proxy_mse_after']<report['proxy_mse_before']*.92
    assert out.dtype==np.uint16 and mask.mean()>.98


def test_lunar_local_reference_is_identical_for_every_candidate(monkeypatch):
    import photorecipelab.burst_quality as burst
    rng=np.random.default_rng(33)
    image=rng.integers(30,220,(128,128,3),dtype=np.uint8)
    # Coherent texture passes the lunar gate; independent pixel noise should not.
    image=cv2.GaussianBlur(image,(0,0),1.1)
    frames=[image.copy() for _ in range(6)]
    calls=[]
    real=cv2.phaseCorrelate
    def phase(reference,moving,window):
        calls.append(reference.copy())
        return real(reference,moving,window)
    monkeypatch.setattr(cv2,'phaseCorrelate',phase)
    burst.lucky_lunar_stack(frames,fraction=1.,tile_size=64,local_keep=1.,auto_align=False)
    assert len(calls)>=4
    assert all(np.array_equal(calls[0],a) for a in calls[1:5])


def test_linear_stretch_removes_fits_pedestal_without_amplifying_flat_field():
    from photorecipelab.tonal_quality import astro_asinh_linear
    yy,xx=np.mgrid[:128,:128]
    signal=.0007*np.exp(-((xx-64)**2+(yy-64)**2)/180)
    rgb=np.repeat((.04+signal).astype(np.float32)[...,None],3,axis=2)
    out,_,report=astro_asinh_linear(rgb,normalization='percentile')
    assert out[64,64,0]>.7 and out[0,0,0]<.01
    assert report['normalization']['black']==pytest.approx(.04)
    assert report['normalization']['applied']
    flat=np.full_like(rgb,.04)
    out,_,report=astro_asinh_linear(flat,normalization='percentile')
    assert not report['normalization']['applied'] and np.isfinite(out).all()
