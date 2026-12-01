"""Motion selection ground truth: distractors, ambiguity, loss and light mixing."""
import json
import zipfile

import cv2
import numpy as np
import pytest

from photorecipelab.operations import WorkflowError, run_workflow
from photorecipelab.parameters import validate_parameters
from photorecipelab.scene_quality import motion_trail


def sequence(*, absent=(), duplicate=(), static_clone=False, scale=1):
    rng=np.random.default_rng(501)
    h,w=160,360
    background=np.full((h,w,3),(65,80,95),np.uint8)
    patch=rng.integers(10,245,(20,28,3),dtype=np.uint8)
    if static_clone:background[25:45,300:328]=patch
    images=[];truth=[]
    for i in range(7):
        image=background.copy();mask=np.zeros((h,w),np.uint8)
        x,y=15+38*i,68
        if i not in absent:
            image[y:y+20,x:x+28]=patch;mask[y:y+20,x:x+28]=255
        # Broad changing water-like texture and an unrelated moving subject.
        image[112:]=rng.integers(10,245,(48,w,3),dtype=np.uint8)
        image[20:40,15+30*i:39+30*i]=(220,15,30)
        if i in duplicate:image[68:88,300:328]=patch
        if scale!=1:
            image=cv2.resize(image,None,fx=scale,fy=scale,interpolation=cv2.INTER_NEAREST)
            mask=cv2.resize(mask,None,fx=scale,fy=scale,interpolation=cv2.INTER_NEAREST)
        images.append(image);truth.append(mask)
    return images,truth


SUBJECT=(15/360,68/160,43/360,88/160)


def selected(images,**kwargs):
    return motion_trail(images,**{'selection':'reference','subject_region':SUBJECT,**kwargs})


def test_reference_selects_target_not_water_or_other_subjects():
    images,truth=sequence()
    originals=[im.copy() for im in images];masks=[]
    _,bg,mask,_,report=selected(images,on_mask=lambda _,m,d:masks.append(m.copy()))
    assert report['selected_frames']==list(range(7))
    for actual,expected in zip(masks,truth):
        assert np.count_nonzero(actual & expected)/np.count_nonzero(expected)>.94
        assert not np.any(actual[expected==0])
    assert not mask[112:].any() and not mask[:45].any()
    assert all(np.array_equal(a,b) for a,b in zip(images,originals))
    assert report['review_required'] and report['colour_space']=='linear'
    assert bg.shape==images[0].shape


def test_reference_matches_before_and_after_anchor():
    images,_=sequence()
    x=15+3*38
    report=motion_trail(images,selection='reference',reference_frame=3,
        subject_region=(x/360,68/160,(x+28)/360,88/160))[-1]
    assert report['selected_frames']==list(range(7))
    assert report['components_per_frame'][3]['selection']['status']=='reference'


def test_lost_or_departed_subject_is_not_replaced_by_distractor():
    images,_=sequence(absent=(3,6))
    report=selected(images)[-1]
    assert report['rejected_frames']==[3,6]
    assert report['selected_frames']==[0,1,2,4,5]


def test_two_indistinguishable_matches_require_review():
    images,_=sequence(duplicate=(2,))
    report=selected(images)[-1]
    assert report['components_per_frame'][2]['selection']['status']=='ambiguous'
    assert report['components_per_frame'][2]['area_pixels']==0


def test_stationary_lookalike_is_not_a_motion_candidate():
    images,_=sequence(static_clone=True,absent=(3,))
    _,_,mask,_,report=selected(images)
    assert not mask[25:45,300:328].any()
    assert report['rejected_frames']==[3]


def test_downsampled_match_maps_back_to_original_pixels():
    images,truth=sequence(scale=4);masks=[]
    selected(images,on_mask=lambda _,m,d:masks.append(m.copy()))
    for actual,expected in zip(masks,truth):
        intersection=np.count_nonzero((actual>0)&(expected>0))
        union=np.count_nonzero((actual>0)|(expected>0))
        assert intersection/union>.95


def test_linear_light_opacity_has_known_value_and_legacy_choice():
    images=[np.zeros((40,120,3),np.uint8) for _ in range(4)]
    for i,image in enumerate(images):image[10:30,5+28*i:25+28*i]=255
    linear=motion_trail(images,opacity=.5,decay=1,colour_space='linear')[0]
    srgb=motion_trail(images,opacity=.5,decay=1,colour_space='srgb')[0]
    assert tuple(linear[20,15])==(188,188,188)
    assert tuple(srgb[20,15])==(128,128,128)
    assert np.array_equal(linear[:8],images[0][:8])


def test_motion_uses_only_observed_registered_pixels_for_background_and_layers():
    # Two frames lack this margin entirely. Its true static background is
    # visible twice, while a real subject is visible in one reliable frame.
    original=np.full((48,72,3),95,np.uint8)
    images=[original.copy() for _ in range(5)]
    masks=[np.full(original.shape[:2],255,np.uint8) for _ in range(2)]+[None]*3
    for i in range(2):
        images[i][:,:19]=0;masks[i][:,:19]=0
    images[4][14:28,4:15]=220
    seen=[]
    out,bg,motion,counts,report=motion_trail(images,valid_masks=masks,
        on_mask=lambda _,mask,d:seen.append(mask.copy()))
    np.testing.assert_array_equal(bg,original)
    assert not any(frame.any() for frame in seen[:4])
    assert motion[20,10]==255 and counts[20,10]==85
    np.testing.assert_array_equal(out[:10],original[:10])
    assert report['geometry_support']['available_frame_range']==[3,5]


@pytest.mark.parametrize('decay',[0,.65])
def test_mask_preview_and_composite_have_same_masks_and_decisions(decay):
    images,_=sequence(absent=(4,))
    result,_,mask,counts,report=selected(images,render=False,decay=decay)
    composite=selected(images,decay=decay)
    assert result is None and report['phase']=='mask_preview'
    assert np.array_equal(mask,composite[2]) and np.array_equal(counts,composite[3])
    assert report['components_per_frame']==composite[-1]['components_per_frame']
    assert bool(mask[78,28])==(decay>0)


@pytest.mark.parametrize('options',[
    {'reference_frame':7}, {'reference_frame':-.5},
    {'subject_region':(.5,.2,.3,.4)}, {'subject_region':(0,0,.001,.001)},
    {'region':(0,.7,1,1)},
])
def test_invalid_subject_request_is_rejected(options):
    images,_=sequence()
    with pytest.raises(ValueError):selected(images,**options)


def test_static_or_textureless_reference_is_rejected():
    images,_=sequence()
    with pytest.raises(ValueError,match='运动纹理'):
        motion_trail(images,selection='reference',subject_region=(.7,.2,.8,.3))


def test_out_of_range_frame_rejected_before_decoding(tmp_path,monkeypatch):
    import photorecipelab.operations as ops
    monkeypatch.setattr(ops,'_load_all',lambda *a,**k:pytest.fail('invalid frame reached decoder'))
    with pytest.raises(WorkflowError,match='超出范围'):
        ops.run_workflow('motion_trail',[tmp_path/f'{i}.png' for i in range(4)],tmp_path/'out',
                         parameters={'motion_selection':'reference','subject_frame':4})


@pytest.mark.parametrize('parameters',[
    {'motion_selection':'reference','subject_frame':1.5},
    {'motion_selection':'reference','subject_right':.1},
    {'motion_selection':'reference','motion_left':.6},
])
def test_invalid_reference_contract(parameters):
    with pytest.raises(WorkflowError):validate_parameters('motion_trail',parameters)


def test_workflow_preview_then_composite_keeps_originals(tmp_path):
    images,_=sequence();paths=[]
    for i,im in enumerate(images):
        p=tmp_path/f'{i}.png';assert cv2.imwrite(str(p),im);paths.append(p)
    original=[p.read_bytes() for p in paths]
    parameters={'motion_selection':'reference',**dict(zip(
        ['subject_left','subject_top','subject_right','subject_bottom'],SUBJECT))}
    for stage in ['preview','composite']:
        dest=tmp_path/stage
        manifest=run_workflow('motion_trail',paths,dest,auto_align=False,auto_crop=False,
            parameters={**parameters,'motion_stage':stage})
        assert ('motion_composite.png' in manifest['outputs'])==(stage=='composite')
        assert (dest/'motion_preview.jpg').stat().st_size>0
        if stage=='preview':
            assert manifest['outputs'][0]=='motion_preview.jpg'
            with zipfile.ZipFile(dest/'motion_masks.zip') as archive:
                assert archive.namelist()==[f'{i:04d}.png' for i in range(7)]
                mask=cv2.imdecode(np.frombuffer(archive.read('0003.png'),np.uint8),cv2.IMREAD_UNCHANGED)
                assert mask.shape==images[3].shape[:2] and not mask[112:].any()
                assert np.count_nonzero(mask)>500
        report=json.loads((dest/'motion_report.json').read_text(encoding='utf8'))
        assert report['selected_frames']==list(range(7))
        assert report['frame_names']==[p.name for p in paths]
    assert [p.read_bytes() for p in paths]==original


def test_portrait_motion_preview_tiles_fit(tmp_path):
    paths=[]
    for i in range(4):
        image=np.full((180,60,3),55,np.uint8)
        image[15+35*i:30+35*i,15:40]=220
        p=tmp_path/f'{i}.png';cv2.imwrite(str(p),image);paths.append(p)
    run_workflow('motion_trail',paths,tmp_path/'out',auto_align=False,parameters={'motion_stage':'preview'})
    assert cv2.imread(str(tmp_path/'out'/'motion_preview.jpg')).shape==(268,1280,3)
