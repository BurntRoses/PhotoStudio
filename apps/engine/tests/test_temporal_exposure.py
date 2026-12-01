"""Independent photometric truth and staged deflicker workflow regressions."""
import json
from pathlib import Path

import cv2
import numpy as np
import pytest

from photorecipelab.temporal_exposure import (correct_exposure, measure_luminance,
                                             exposure_lut, metering_rect)
from photorecipelab.temporal_math import deflicker_curve
from photorecipelab.operations import run_workflow, WorkflowError


def decode_truth(codes):
    s=np.asarray(codes,np.float64)/255
    return np.where(s<=.04045,s/12.92,((s+.055)/1.055)**2.4)


def encode_truth(values):
    v=np.clip(values,0,1)
    return np.uint8(np.clip(np.where(v<=.0031308,v*12.92,1.055*v**(1/2.4)-.055)*255+.5,0,255))


@pytest.mark.parametrize('ev',[-1.,-.5,0.,.5,1.])
def test_exposure_lut_matches_independent_srgb_photometric_truth(ev):
    ramp=np.arange(256,dtype=np.uint8)
    expected=encode_truth(decode_truth(ramp)*2**ev)
    assert np.abs(exposure_lut(ev).astype(int)-expected).max()<=1
    # Unlike gamma-code gain, one half-stop stays one half-stop across tones.
    if ev==.5:
        codes=np.uint8([20,60,120,180])
        measured=np.log2(decode_truth(exposure_lut(ev)[codes])/decode_truth(codes))
        np.testing.assert_allclose(measured,.5,atol=.03)


def test_legacy_gain_is_pixel_exact_and_zero_correction_is_identity():
    image=np.random.default_rng(19).integers(0,256,(45,72,3),dtype=np.uint8)
    for ev in [-.4,.2,.5]:
        expected=np.uint8(np.clip(image.astype(np.float32)*2**ev+.5,0,255))
        np.testing.assert_array_equal(correct_exposure(image,ev,colour_space='srgb'),expected)
    assert correct_exposure(image,0) is image
    np.testing.assert_array_equal(exposure_lut(0),np.arange(256,dtype=np.uint8))


def test_coloured_patch_metering_recovers_known_exposure_change():
    image=np.full((80,120,3),[27,72,116],np.uint8)
    exposed=encode_truth(decode_truth(image)*2**.42)
    a,meta=measure_luminance(image)
    b,_=measure_luminance(exposed)
    assert meta['reliable']
    assert abs(b-a-.42)<.015


def test_selected_stable_region_excludes_moving_bright_foreground():
    clean=np.full((100,180,3),80,np.uint8)
    moving=clean.copy();moving[20:100,50:180]=210
    region=(0.,0.,.25,1.)
    a,meta=measure_luminance(clean,region=region)
    b,_=measure_luminance(moving,region=region)
    assert a==b and meta['rect']==[0,0,45,100]
    c,_=measure_luminance(moving)
    assert c>a+1


def test_unreliable_dark_clipped_frames_are_not_corrected():
    values=[];flags=[]
    for v in [90,90,0,90,255,90,90]:
        value,meta=measure_luminance(np.full((48,64,3),v,np.uint8))
        values.append(value);flags.append(meta['reliable'])
    ev,report=deflicker_curve(values,reliable=flags)
    assert ev[2]==ev[4]==0
    assert report['unreliable_metering_frames']==[2,4]
    np.testing.assert_array_equal(ev,np.zeros(7))


def test_legacy_metering_matches_old_on_odd_and_even_frames():
    from photorecipelab.temporal_quality import _log_luminance
    for shape in [(99,101,3),(120,180,3)]:
        image=np.random.default_rng(78).integers(0,256,shape,dtype=np.uint8)
        value,_=measure_luminance(image,colour_space='srgb')
        assert value==_log_luminance(image)


def test_too_few_reliable_frames_disable_correction_with_reason():
    ev,report=deflicker_curve([1.,2.,4.,2.],reliable=[True,True,False,True])
    np.testing.assert_array_equal(ev,np.zeros(4))
    assert any('Fewer than four' in message for message in report['warnings'])


@pytest.mark.parametrize('region',[(.8,.2,.4,.8),(-.1,0,1,1),(0,0,.001,1),(0,0,1,float('nan'))])
def test_metering_region_rejects_invalid_or_tiny_bounds(region):
    with pytest.raises(ValueError,match='测光区域'):
        metering_rect((100,180,3),region)


def source_set(tmp_path):
    paths=[]
    for i,value in enumerate([75,75,58,75,75,75,75]):
        image=np.full((80,120,3),[value,value+10,value+20],np.uint8)
        path=tmp_path/f'{i}.png';cv2.imwrite(str(path),image);paths.append(path)
    return paths


def test_preview_stage_does_not_encode_or_load_entire_sequence(tmp_path,monkeypatch):
    import photorecipelab.temporal_quality as temporal
    import photorecipelab.operations as ops
    monkeypatch.setattr(temporal,'encode_sequence',lambda *a,**k:pytest.fail('preview must not encode'))
    monkeypatch.setattr(ops,'_load_all',lambda *a,**k:pytest.fail('must stream'))
    paths=source_set(tmp_path)
    result=run_workflow('deflicker',paths,tmp_path/'preview',max_edge=0,parameters={'deflicker_stage':'preview'})
    assert 'deflicker.mp4' not in result['outputs']
    report=json.loads((tmp_path/'preview/deflicker_report.json').read_text(encoding='utf8'))
    assert report['encoding'] is None and report['processing_stage']=='preview'
    assert report['colour_space']=='linear'
    assert report['correction_ev'][2]>0
    assert (tmp_path/'preview/deflicker_preview.jpg').stat().st_size>1000
    assert not (tmp_path/'preview/deflicker.mp4').exists()


def test_render_uses_actual_linear_correction_and_existing_size_plan(tmp_path,monkeypatch):
    import imageio.v2 as imageio
    paths=source_set(tmp_path);captured=[]
    class Writer:
        def __init__(self,path):self.path=Path(path)
        def __enter__(self):return self
        def append_data(self,frame):captured.append(frame.copy())
        def __exit__(self,*args):self.path.write_bytes(b'test encoder')
    monkeypatch.setattr(imageio,'get_writer',lambda path,**kwargs:Writer(path))
    monkeypatch.setattr('photorecipelab.video_colour.inspect_first_frame',lambda path:{})
    run_workflow('deflicker',paths,tmp_path/'render',max_edge=0,parameters={'strength':1.})
    report=json.loads((tmp_path/'render/deflicker_report.json').read_text(encoding='utf8'))
    assert len(captured)==len(paths)
    for i,path in enumerate(paths):
        image=cv2.imread(str(path))
        expected=encode_truth(decode_truth(image)*2**report['correction_ev'][i])
        assert np.abs(captured[i].astype(int)-expected[...,::-1].astype(int)).max()<=1
    assert 'relative EV' in report['measurement_units']


def test_encoder_cancellation_removes_partial_video(tmp_path,monkeypatch):
    import imageio.v2 as imageio
    from photorecipelab.temporal_quality import encode_sequence
    from photorecipelab.task_control import task_context,WorkflowCancelled
    paths=source_set(tmp_path)
    class Writer:
        def __init__(self,path):self.path=Path(path)
        def __enter__(self):self.path.write_bytes(b'partial');return self
        def append_data(self,frame):pass
        def __exit__(self,*args):pass
    monkeypatch.setattr(imageio,'get_writer',lambda path,**kwargs:Writer(path))
    def check(message=None):
        if message and message.startswith('编码序列 2/'):
            raise WorkflowCancelled('cancel')
    with task_context(check),pytest.raises(WorkflowCancelled):
        encode_sequence(paths,tmp_path/'cancel.mp4',read_image=lambda p,_:cv2.imread(str(p)),max_edge=0,fps=24)
    assert not (tmp_path/'cancel.mp4').exists()
    assert not (tmp_path/'cancel.part.mp4').exists()


def test_parameter_cross_bounds_and_fractional_window_rejected():
    from photorecipelab.parameters import validate_parameters
    for settings in [{'meter_left':.9},{'meter_top':.7,'meter_bottom':.5},{'smoothing_window':7.2}]:
        with pytest.raises(WorkflowError):validate_parameters('deflicker',settings)
