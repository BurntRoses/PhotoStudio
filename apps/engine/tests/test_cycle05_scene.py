"""Cycle05: repeatable technical-quality and failure-mode regressions."""
import json
from pathlib import Path

import cv2
import numpy as np
import pytest

from photorecipelab.operations import WorkflowError, run_workflow
from photorecipelab.scene_quality import background_median, motion_trail, time_gradient
from photorecipelab.parameters import validate_parameters


def scene(seed=75,h=96,w=156):
    rng=np.random.default_rng(seed)
    return rng.integers(45,205,(h,w,3),dtype=np.uint8)


def frames_with_people(n=9):
    bg=scene()
    out=[]
    for i in range(n):
        im=bg.copy()
        x=8+i*14
        im[35:53,x:x+12]=(30,230,250)
        out.append(im)
    return bg,out


def test_background_removes_transient_objects():
    bg,imgs=frames_with_people()
    result,occupancy,confidence,report=background_median(imgs)
    assert np.mean(np.abs(result.astype(float)-bg.astype(float)))<1
    assert occupancy.shape==confidence.shape==bg.shape[:2]
    assert report['frames']==9


def test_background_source_pixel_medoid_no_impossible_colour():
    colors=[(255,0,0),(0,255,0),(0,0,255)]
    inputs=[np.full((28,35,3),c,np.uint8) for c in colors]
    median,*_=background_median(inputs,mode='median')
    medoid,*_=background_median(inputs,mode='medoid')
    assert tuple(median[10,10])==(0,0,0)
    assert tuple(medoid[10,10]) in colors


def test_background_long_occlusion_not_inpainting():
    imgs=[np.full((40,50,3),100,np.uint8) for _ in range(7)]
    for i in range(5):imgs[i][12:28,15:37]=(2,255,3)
    result,_,conf,report=background_median(imgs)
    assert np.all(result[18,20]==(2,255,3))
    assert '持续遮挡' in report['warning']


def test_background_threshold_invalid():
    with pytest.raises(ValueError,match='阈值'):
        background_median([scene()]*3,threshold=2)


def test_motion_tracks_real_foreground():
    bg,imgs=frames_with_people()
    result,bg_out,mask,counts,report=motion_trail(imgs,min_area=20)
    assert np.mean(np.abs(bg_out.astype(float)-bg.astype(float)))<1
    assert np.count_nonzero(mask[35:53,8:140])>200
    assert np.mean(result[38:50,12:18,1]) > np.mean(bg[38:50,12:18,1])
    assert report['foreground_area_fraction']<.25
    assert np.count_nonzero(counts)>0


def test_motion_noise_small_components_rejected():
    bg=scene();imgs=[bg.copy() for _ in range(8)]
    for i,im in enumerate(imgs):im[10+i,30]=(255,255,255)
    result,_,mask,_,report=motion_trail(imgs,min_area=5,threshold=28)
    assert mask.max()==0
    assert np.array_equal(result,bg)


def test_motion_opacity_changes_output():
    _,imgs=frames_with_people()
    a=motion_trail(imgs,opacity=.2)[0]
    b=motion_trail(imgs,opacity=1.0)[0]
    assert np.abs(a.astype(np.int16)-b.astype(np.int16)).sum()>2000


def test_motion_invalid_param():
    with pytest.raises(ValueError,match='参数'):
        motion_trail(frames_with_people()[1],opacity=1.1)


def test_gradient_ends_and_smooth_weight():
    imgs=[np.full((50,110,3),v,np.uint8) for v in [30,100,200]]
    out,index,weights,report=time_gradient(imgs,direction='horizontal',colour_space='srgb')
    assert np.all(out[:,0]==30) and np.all(out[:,-1]==200)
    assert 92<=float(out[:,55].mean())<=108
    assert weights.max()>=250 and index.max()>0
    assert report['easing']=='smooth'


def test_gradient_linear_light_expected_middle():
    imgs=[np.full((21,101,3),v,np.uint8) for v in [0,255]]
    linear=time_gradient(imgs,colour_space='linear')[0]
    srgb=time_gradient(imgs,colour_space='srgb')[0]
    assert 181<=int(linear[10,50,0])<=191
    assert 125<=int(srgb[10,50,0])<=130


def test_gradient_vertical_preserves_ends():
    imgs=[np.full((45,50,3),v,np.uint8) for v in [18,75,220]]
    out,idx,w,report=time_gradient(imgs,direction='vertical')
    assert np.all(out[0]==18) and np.all(out[-1]==220)
    assert np.all(idx[0]==0)


def test_gradient_exposure_default_off():
    imgs=[np.full((23,77,3),v,np.uint8) for v in [40,120]]
    out,_,_,r=time_gradient(imgs)
    assert r['exposure_factors']==[1.,1.]
    assert int(out[11,0,0])==40 and int(out[11,-1,0])==120


def test_gradient_bad_mode():
    with pytest.raises(ValueError,match='无效'):
        time_gradient([scene(),scene()],direction='diagonal')


def test_cycle05_api_outputs(tmp_path):
    bg,imgs=frames_with_people()
    paths=[]
    for i,im in enumerate(imgs):
        path=tmp_path/f'{i:02d}.png'
        assert cv2.imwrite(str(path),im)
        paths.append(path)
    for mode,names,params in [
        ('median',{'result.png','background_occupancy.png','background_confidence.png','background_report.json'},{}),
        ('motion_trail',{'motion_composite.png','motion_mask.png','motion_count.png','motion_report.json'}, {'minimum_motion_area':15}),
        ('gradient_blend',{'time_gradient.png','gradient_index.png','gradient_weights.png','gradient_report.json'},{'gradient_direction':'vertical'}),
    ]:
        dest=tmp_path/mode
        manifest=run_workflow(mode,paths,dest,auto_align=False,auto_crop=False,parameters=params)
        assert names<=set(manifest['outputs'])
        assert all((dest/n).stat().st_size for n in names)
        name={'median':'background_report.json','motion_trail':'motion_report.json','gradient_blend':'gradient_report.json'}[mode]
        assert json.loads((dest/name).read_text(encoding='utf8'))['frames']==len(imgs)


def test_cycle05_contract_rejects_unknown_or_nan():
    with pytest.raises(WorkflowError,match='不支持'):
        validate_parameters('gradient_blend',{'unknown_key':'on'})
    with pytest.raises(WorkflowError,match='必须'):
        validate_parameters('motion_trail',{'trail_opacity':float('nan')})


def test_median_disk_backed_does_not_use_batch_loader(tmp_path,monkeypatch):
    import photorecipelab.operations as ops
    _,imgs=frames_with_people()
    paths=[]
    for idx,im in enumerate(imgs):
        p=tmp_path/f's{idx:02}.png';cv2.imwrite(str(p),im);paths.append(p)
    monkeypatch.setattr(ops,'_load_all',lambda *a,**k: (_ for _ in ()).throw(AssertionError('bulk decode invoked')))
    dst=tmp_path/'result'
    manifest=ops.run_workflow('median',paths,dst,auto_align=False,auto_crop=False)
    assert 'result.png' in manifest['outputs']
    report=json.loads((dst/'background_report.json').read_text(encoding='utf8'))
    assert report['memory_strategy']=='temporary-disk-backed-frame-array'
    assert not list(dst.glob('.median-work-*'))


def test_median_disk_mode_matches_in_memory(tmp_path):
    _,imgs=frames_with_people(5)
    paths=[]
    for i,im in enumerate(imgs):
        p=tmp_path/f'a{i}.png';cv2.imwrite(str(p),im);paths.append(p)
    dest=tmp_path/'output'
    run_workflow('median',paths,dest,auto_align=False,auto_crop=False)
    expected=background_median(imgs)[0]
    actual=cv2.imread(str(dest/'result.png'))
    assert np.array_equal(expected,actual)


def test_median_disk_storage_guard(tmp_path,monkeypatch):
    import photorecipelab.operations as ops
    from types import SimpleNamespace
    _,imgs=frames_with_people(5)
    paths=[]
    for i,im in enumerate(imgs):
        p=tmp_path/f'{i:02}.png';cv2.imwrite(str(p),im);paths.append(p)
    monkeypatch.setattr(ops.shutil,'disk_usage',lambda _:SimpleNamespace(free=100))
    with pytest.raises(WorkflowError,match='磁盘空间不足'):
        run_workflow('median',paths,tmp_path/'out',auto_align=False)
