import cv2
import numpy as np
import pytest

from photorecipelab.catalog import get_catalog
from photorecipelab.operations import WORKFLOWS, WorkflowError, _normalize_image_sizes, run_workflow
from photorecipelab.parameters import validate_parameters
from photorecipelab.processing_policy import DEFAULT_REGISTRATION, REVIEW_METHODS, geometry_settings, processing_plan
from photorecipelab.scene_quality import motion_trail


def test_all_modes_have_specific_plans_and_shared_geometry_defaults():
    catalog=get_catalog()
    assert len(catalog)==26
    for m in catalog:
        plan=processing_plan(m['id'])
        assert plan==m['preparation'] and len(plan['steps'])==5
        align,crop,_=geometry_settings(m['id'])
        assert align==crop==m['default_registration']==(m['id'] in DEFAULT_REGISTRATION)
        assert plan['review_supported']==(m['id'] in REVIEW_METHODS)
    assert set(WORKFLOWS)=={m['id'] for m in catalog}


@pytest.mark.parametrize('method',['average','median','min','motion_trail','gradient_blend','timeslice'])
def test_static_camera_engine_defaults_and_order(tmp_path,method):
    paths=[]
    for i,name in enumerate(['z.png','a.png','q.png','b.png']):
        path=tmp_path/name;cv2.imwrite(str(path),np.full((64,80,3),50+i*20,np.uint8));paths.append(path)
    result=run_workflow(method,paths,tmp_path/'out')
    assert result['auto_align'] is False and result['auto_crop'] is False
    assert result['files']==[p.name for p in paths]


def test_size_normalization_never_enlarges_any_source_crop():
    images=[np.zeros((100,102,3),np.uint8),np.zeros((99,104,3),np.uint8)]
    out,meta=_normalize_image_sizes(images)
    assert meta['upsampled'] is False
    w,h=meta['size_rect']
    assert h<100
    for rect,image in zip(meta['source_crop_rects'],out):
        assert w<=rect[2] and h<=rect[3]
        assert image.shape[:2]==(h,w)


def test_motion_region_excludes_unwanted_movement_and_preserves_background():
    frames=[]
    for n in range(6):
        im=np.full((80,120,3),50,np.uint8)
        im[15:27,10+n*15:20+n*15]=210
        im[55:67,10+n*15:20+n*15]=210
        frames.append(im)
    all_out,bg,all_mask,_,_=motion_trail(frames,min_area=2)
    out,_,mask,counts,report=motion_trail(frames,min_area=2,region=(0,0,1,.5))
    assert all_mask[50:].any() and mask[:40].any()
    assert not mask[40:].any() and not counts[40:].any()
    np.testing.assert_array_equal(out[40:],bg[40:])
    np.testing.assert_array_equal(out[:40],all_out[:40])
    assert report['detection_rect']==[0,0,120,40]
    for region in [(1,0,0,1),(0,0,1,float('nan'))]:
        with pytest.raises(ValueError,match='范围'):motion_trail(frames,region=region)
    with pytest.raises(WorkflowError,match='边界'):
        validate_parameters('motion_trail',{'motion_left':.8,'motion_right':.2})


@pytest.mark.parametrize('method',['median','average','max','min','timeslice','motion_trail','gradient_blend'])
def test_mixed_sizes_use_same_common_target_in_streamed_and_array_paths(tmp_path,method):
    from photorecipelab.size_matching import size_plan
    shapes=[(100,102,3),(99,104,3),(100,102,3),(99,104,3)]
    (w,h),_=size_plan(shapes)
    paths=[]
    for n,shape in enumerate(shapes):
        path=tmp_path/f'{n}.png';cv2.imwrite(str(path),np.full(shape,80+n*10,np.uint8));paths.append(path)
    result=run_workflow(method,paths,tmp_path/'out',auto_align=False)
    name={'motion_trail':'motion_composite.png','gradient_blend':'time_gradient.png','timeslice':'timeslice.png'}.get(method,'result.png')
    if not (tmp_path/'out'/name).exists():
        name=next(n for n in result['outputs'] if n.endswith('.png'))
    assert cv2.imread(str(tmp_path/'out'/name)).shape[:2]==(h,w)


def test_natural_sequence_preserves_nonnumeric_filename_prefix():
    from pathlib import Path
    from photorecipelab.temporal_quality import order_sequence
    ordered,_=order_sequence([Path('B_1.jpg'),Path('A_20.jpg')],'natural')
    assert [p.name for p in ordered]==['A_20.jpg','B_1.jpg']


@pytest.mark.parametrize('colour,expected',[('linear',188),('srgb',128)])
def test_linear_average_matches_radiometric_reference_in_both_loading_paths(tmp_path,colour,expected):
    from photorecipelab.sequence_quality import temporal_average,sequence_stream_from_paths
    images=[np.full((48,64,3),v,np.uint8) for v in [0,255]]
    output,_,report=temporal_average(images,colour_space=colour)
    stream,_,sr=sequence_stream_from_paths([0,1],read_image=lambda i,e:images[i],max_edge=0,
                                          size_match=False,mode='average',colour_space=colour)
    assert np.all(output==expected)
    np.testing.assert_array_equal(stream,output)
    assert report['colour_space']==sr['colour_space']==colour


@pytest.mark.parametrize('method',['timelapse','deflicker'])
def test_video_geometry_and_deflicker_measurements_use_common_size(tmp_path,monkeypatch,method):
    from photorecipelab import temporal_quality
    from photorecipelab.size_matching import size_plan
    shapes=[(100,102,3),(99,104,3),(100,102,3),(99,104,3)]
    (w,h),_=size_plan(shapes)
    paths=[]
    for n,shape in enumerate(shapes):
        path=tmp_path/f'{n}.png';cv2.imwrite(str(path),np.full(shape,90+n,np.uint8));paths.append(path)
    measured=[]
    from photorecipelab import temporal_exposure
    original=temporal_exposure.measure_luminance
    monkeypatch.setattr(temporal_exposure,'measure_luminance',lambda im,**kwargs:(measured.append(im.shape[:2]),original(im,**kwargs))[1])
    result=run_workflow(method,paths,tmp_path/'out',auto_align=False)
    import json
    report=json.loads((tmp_path/'out'/f'{method}_report.json').read_text(encoding='utf8'))
    codec=report['encoding'] if method=='deflicker' else report
    assert codec['size']==[w-w%2,h-h%2] and codec['upsampled'] is False
    if method=='deflicker':assert measured==[(h,w)]*len(paths)
