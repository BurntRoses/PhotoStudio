"""Cycle 03: actual computation, parameters, failure modes, no fake outputs."""
import json
from pathlib import Path

import cv2
import numpy as np
import pytest

from photorecipelab.operations import WorkflowError, run_workflow
from photorecipelab.sequence_quality import temporal_average, startrail_max
from photorecipelab.panorama_quality import panorama_preflight, trim_stitcher_border
from photorecipelab.parameters import validate_parameters


def write_paths(tmp_path, images):
    paths = []
    for i, img in enumerate(images):
        path=tmp_path / f'{i:03d}.png'
        assert cv2.imwrite(str(path), img)
        paths.append(path)
    return paths


def static_texture(seed=73, h=180,w=240):
    rng=np.random.default_rng(seed)
    texture=rng.integers(30,185,(h,w,3),dtype=np.uint8)
    return cv2.GaussianBlur(texture,(3,3),.35)


def test_time_average_unchanged_off_and_exposure_match():
    im=static_texture()
    images=[np.clip(im.astype(np.float32)*factor,0,255).astype(np.uint8) for factor in (.8,1.,1.1)]
    plain,change,report=temporal_average(images,exposure_match='off')
    matched,_,matched_report=temporal_average(images,exposure_match='relative')
    assert plain.shape==im.shape and change.shape==im.shape[:2]
    assert report['exposure_factors']==[1.,1.,1.]
    assert max(matched_report['exposure_factors'])>1.1
    assert np.abs(matched.astype(float)-im).mean() < np.abs(plain.astype(float)-im).mean()


def test_time_average_motion_map_is_spatially_informative():
    base=np.full((120,160,3),70,np.uint8)
    images=[]
    for i in range(5):
        a=base.copy()
        a[35:70,20+i*19:45+i*19]=180
        images.append(a)
    _,activity,_=temporal_average(images)
    assert activity[43,38]>80
    assert activity[4,4] == 0


def test_startrail_keeps_colour_triplet_no_false_combinations():
    a=np.zeros((80,90,3),np.uint8); b=a.copy()
    a[32,30]=(200,40,15);b[32,30]=(8,70,145)
    selected,mask,report=startrail_max([a,b])
    channels,_,_=startrail_max([a,b],pixel_mode='channel')
    assert tuple(selected[32,30]) in {(200,40,15),(8,70,145)}
    assert tuple(channels[32,30]) == (200,70,145)
    assert selected[32,30].tolist()!=channels[32,30].tolist()
    assert report['pixel_mode']=='luminance' and not mask.any()


def test_startrail_hotpixel_only_with_opt_in():
    images=[np.full((80,90,3),12,np.uint8) for _ in range(5)]
    for frame in images: frame[9,13]=255
    images[0][20,40]=230
    preserved,mask_off,_=startrail_max(images)
    filtered,mask_on,report=startrail_max(images,hot_pixel_filter=True)
    assert preserved[9,13].max()==255 and not mask_off.any()
    assert mask_on[9,13]==255 and filtered[9,13].max()<20
    assert filtered[20,40].max()==230
    assert report['persistent_hot_pixels']>0


def test_startrail_workflow_never_stellar_aligns(tmp_path):
    rng=np.random.default_rng(8)
    images=[rng.integers(0,120,(100,130,3),dtype=np.uint8) for _ in range(3)]
    for i,img in enumerate(images): img[30+i*4,50+i*7]=255
    paths=write_paths(tmp_path,images)
    result=run_workflow('max',paths,tmp_path/'output',auto_align=True,auto_crop=True)
    assert result['auto_align'] is False
    report=json.loads((tmp_path/'output'/'startrail_report.json').read_text(encoding='utf8'))
    assert report['pixel_mode']=='luminance'
    assert {'hot_pixel_mask.png','result.png','startrail_report.json'}<=set(result['outputs'])


def test_average_workflow_outputs_activity_and_report(tmp_path):
    rng=np.random.default_rng(31)
    im=rng.integers(25,180,(100,150,3),dtype=np.uint8)
    paths=write_paths(tmp_path,[im,np.clip(im.astype(float)*.85,0,255).astype(np.uint8)])
    res=run_workflow('average',paths,tmp_path/'res',auto_align=False,
        parameters={'exposure_match':'relative'})
    assert {'result.png','temporal_activity.png','average_report.json'}<=set(res['outputs'])
    assert json.loads((tmp_path/'res'/'average_report.json').read_text(encoding='utf8'))['exposure_match']=='relative'


def test_pano_feature_graph_connected_for_true_overlap():
    rng=np.random.default_rng(15)
    original=rng.integers(15,230,(290,750,3),dtype=np.uint8)
    images=[original[:,off:off+300].copy() for off in (0,200,400)]
    result=panorama_preflight(images)
    assert result['connected'] and len(result['valid_overlap_edges'])>=2
    assert not result['unconnected_indices']


def test_pano_feature_graph_rejects_textureless():
    images=[np.full((220,330,3),v,np.uint8) for v in (30,70,90)]
    report=panorama_preflight(images)
    assert report['connected'] is False
    assert report['unconnected_indices']


def test_pano_preserve_dark_content_when_trim_not_reliable():
    img=np.zeros((100,160,3),np.uint8)
    img[10:90,10:150] = 30
    trimmed, report=trim_stitcher_border(img,minimum_retained=.92)
    assert trimmed.shape==img.shape and not report['cropped']


def test_pano_workflow_failure_leaves_diagnostic_report(tmp_path):
    im=[np.full((230,330,3),v,np.uint8) for v in (30,80)]
    paths=write_paths(tmp_path,im)
    with pytest.raises(WorkflowError,match='重叠特征'):
        run_workflow('panorama',paths,tmp_path/'output')
    report=json.loads((tmp_path/'output'/'panorama_report.json').read_text(encoding='utf8'))
    assert not report['connected']


def test_cycle03_parameter_bounds():
    assert validate_parameters('max',{'hot_pixel_threshold':100})['hot_pixel_threshold']==100
    for method,param in [('max',{'startrail_pixel_mode':'blend'}),
                         ('max',{'hot_pixel_threshold':201}),
                         ('average',{'exposure_match':'auto'}),
                         ('panorama',{'pano_min_matches':1})]:
        with pytest.raises(WorkflowError): validate_parameters(method,param)


def test_streaming_average_and_startrail_skip_batch_loader(tmp_path,monkeypatch):
    import photorecipelab.operations as ops
    import photorecipelab.sequence_quality as seq
    paths=write_paths(tmp_path,[static_texture(92),static_texture(92)+0])
    def forbidden(*args,**kwargs):raise AssertionError('fixed-camera sequence must not load full stack')
    monkeypatch.setattr(ops,'_load_all',forbidden)
    for mode in ('average','max'):
        result=ops.run_workflow(mode,paths,tmp_path/mode,auto_align=False)
        assert 'result.png' in result['outputs']
        report_name='average_report.json' if mode=='average' else 'startrail_report.json'
        info=json.loads((tmp_path/mode/report_name).read_text(encoding='utf8'))
        assert info['memory_strategy']=='disk-sequential-single-frame'


def test_streaming_size_matching_refuses_large_aspect_drift(tmp_path):
    a=static_texture(10)
    b=np.zeros((120,400,3),np.uint8)
    paths=write_paths(tmp_path,[a,b])
    with pytest.raises(WorkflowError,match='长宽比'):
        run_workflow('max',paths,tmp_path/'bad',auto_align=False,size_match=True)


def test_panorama_engine_stitches_ordered_overlap(tmp_path):
    rng=np.random.default_rng(772)
    mosaic=rng.integers(10,240,(360,1000,3),dtype=np.uint8)
    for _ in range(15):
        xy=(int(rng.integers(0,1000)),int(rng.integers(0,360)))
        cv2.circle(mosaic,xy,int(rng.integers(6,25)),(90,220,170),-1)
    images=[mosaic[:,x:x+520] for x in (0,240,480)]
    paths=write_paths(tmp_path,images)
    res=run_workflow('panorama',paths,tmp_path/'output',max_edge=1000,
                     parameters={'pano_confidence':.5,'pano_min_matches':12})
    out=cv2.imread(str(tmp_path/'output'/'panorama.png'))
    assert out is not None and out.shape[1]>850 and out.shape[0]>=330
    assert 'panorama_report.json' in res['outputs']
    report=json.loads((tmp_path/'output'/'panorama_report.json').read_text(encoding='utf8'))
    assert len(report['valid_overlap_edges'])>=2
