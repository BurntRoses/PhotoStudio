"""Cycle 07 quality regressions with explicit synthetic-data boundaries."""
from __future__ import annotations
import json
import cv2
import numpy as np
import pytest

from photorecipelab.tonal_quality import (
    dark_stack, dark_stream_from_paths, enhance_local_contrast, astro_asinh_luminance
)
from photorecipelab.operations import WorkflowError, run_workflow
from photorecipelab.parameters import validate_parameters


def save(path, data):
    assert cv2.imwrite(str(path), data)
    return path


def test_source_dark_reuses_full_original_pixel_and_channel_mode_is_explicit():
    images=[np.full((20,20,3),(150,70,12),np.uint8),np.full((20,20,3),(20,85,80),np.uint8)]
    source,index,heat,report=dark_stack(images)
    mixed,*_=dark_stack(images,mode='channel')
    assert tuple(source[8,8]) in [tuple(x[8,8]) for x in images]
    assert tuple(mixed[8,8])==(20,70,12)
    assert report['synthetic_color_fraction']==0
    assert index.shape==heat.shape==(20,20)


def test_temporal_second_darkest_ignores_isolated_cold_pixel():
    images=[np.full((42,51,3),v,np.uint8) for v in [105,103,102,107]]
    images[2][13,15]=0
    strict,*_=dark_stack(images)
    robust,_,cold,rep=dark_stack(images,robust='second')
    assert tuple(strict[13,15])==(0,0,0)
    assert tuple(robust[13,15])==(103,103,103)
    assert cold[13,15]>0
    assert rep['second_darkest_difference_fraction']>0


def test_dark_cannot_restore_persistent_shadow():
    frames=[np.full((22,22,3),130,np.uint8) for _ in range(4)]
    for image in frames: image[5:15,5:15]=25
    output,*_=dark_stack(frames)
    assert output[7,7,0]==25


def test_dark_sequential_io_and_report_do_not_mutate_inputs(tmp_path,monkeypatch):
    import photorecipelab.operations as op
    images=[np.full((40,48,3),v,np.uint8) for v in (140,80,110)]
    paths=[save(tmp_path/f'{i:02d}.png',im) for i,im in enumerate(images)]
    originals=[p.read_bytes() for p in paths]
    monkeypatch.setattr(op,'_load_all',lambda *a,**k:(_ for _ in ()).throw(AssertionError('batch load forbidden')))
    dest=tmp_path/'out'
    result=run_workflow('min',paths,dest,parameters={'dark_pixel_mode':'source','dark_robust':'off'})
    assert set(('result.png','dark_frame_index.png','cold_pixel_difference.png','dark_report.json')) <= set(result['outputs'])
    report=json.loads((dest/'dark_report.json').read_text(encoding='utf8'))
    assert report['memory_strategy']=='disk-sequential-constant-frame-count'
    assert all(p.read_bytes()==raw for p,raw in zip(paths,originals))


def test_dark_validates_ratio_and_robust_count(tmp_path):
    paths=[save(tmp_path/f'{i}.png',np.full((34,50+i*20,3),100,np.uint8)) for i in range(2)]
    with pytest.raises(WorkflowError,match='宽高比'):
        run_workflow('min',paths,tmp_path/'wrong')
    with pytest.raises(WorkflowError,match='第二暗值'):
        run_workflow('min',[paths[0],paths[0]],tmp_path/'wrong2',parameters={'dark_robust':'second'})


def test_dark_optional_registration_path(tmp_path):
    base=np.random.default_rng(4).integers(25,230,(84,110,3),dtype=np.uint8)
    paths=[save(tmp_path/f'{i}.png',base.copy()) for i in range(3)]
    data=run_workflow('min',paths,tmp_path/'registered',auto_align=True,auto_crop=False)
    assert 'result.png' in data['outputs']
    assert json.loads((tmp_path/'registered/dark_report.json').read_text(encoding='utf8'))['registration']['aligned']


def lowcontrast():
    rng=np.random.default_rng(18)
    h,w=152,208
    gradient=np.tile(np.linspace(82,125,w,dtype=np.float32),(h,1))
    texture=rng.normal(0,1.6,(h,w))
    gray=np.uint8(np.clip(gradient+texture,0,255))
    return cv2.merge([gray,gray,gray])


def test_clahe_identity_and_increase_local_contrast():
    img=lowcontrast()
    identity,zero,report=enhance_local_contrast(img,mix=0)
    assert np.array_equal(img,identity) and int(zero.sum())==0
    enhanced,change,report=enhance_local_contrast(img,mix=.95,shadow_protect=0)
    assert change.max()>0
    assert enhanced[:,:,0].std() > img[:,:,0].std()
    assert report['tile_grid']==8


def test_clahe_dark_noise_guard_limits_enhancement():
    rng=np.random.default_rng(22)
    image=np.uint8(np.clip(rng.normal(22,6,(90,122,3)),0,255))
    protected,*_=enhance_local_contrast(image,clip=4,mix=1,shadow_protect=1)
    raw,*_=enhance_local_contrast(image,clip=4,mix=1,shadow_protect=0)
    original=image.astype(np.float32)
    protected_change=float(np.mean(np.abs(protected.astype(np.float32)-original)))
    raw_change=float(np.mean(np.abs(raw.astype(np.float32)-original)))
    assert protected_change<raw_change*.9


def test_clahe_api_outputs_and_explicit_bounds(tmp_path):
    inp=save(tmp_path/'a.png',lowcontrast())
    dest=tmp_path/'contrast'
    result=run_workflow('clahe',[inp],dest,parameters={'clip':2.5,'tile_grid':6,'contrast_mix':.8,'shadow_protect':.5})
    assert {'local_contrast.png','contrast_change.png','contrast_report.json'}<=set(result['outputs'])
    report=json.loads((dest/'contrast_report.json').read_text(encoding='utf8'))
    assert report['tile_grid']==6
    with pytest.raises(WorkflowError):validate_parameters('clahe',{'tile_grid':100})


def test_astro_preserves_chromatic_ratios_in_unsaturated_midtones():
    im=np.full((64,82,3),(20,36,58),np.uint8)
    out,gain,rep=astro_asinh_luminance(im,strength=8,highlight_protect=0)
    assert out.mean()>im.mean()
    ratios=out[24,24]/np.array((20,36,58))
    assert np.max(ratios)-np.min(ratios)<.065
    assert rep['algorithm']=='luminance-coupled-asinh-display-stretch'
    assert gain.shape==im.shape[:2]


def test_astro_blackpoint_and_highlight_protection():
    im=np.zeros((54,80,3),np.uint8)
    im[:,:30]=10;im[:,30:60]=(25,40,65);im[:,60:]=(245,245,245)
    out,_,report=astro_asinh_luminance(im,strength=9,black_point=.06,highlight_protect=1.)
    assert out[:,:30].max()==0
    assert out[:,35:55].mean()>im[:,35:55].mean()
    assert out[:,65:].mean()>=240
    assert sum(report['histogram_before_32'])==54*80
    assert sum(report['histogram_after_32'])==54*80


def test_astro_no_out_of_range_and_no_phantom_detail():
    img=np.full((28,28,3),255,np.uint8)
    out,_,rep=astro_asinh_luminance(img)
    assert np.all(out==255)
    with pytest.raises(ValueError,match='越界'):
        astro_asinh_luminance(img,black_point=.4)
    with pytest.raises(ValueError,match='越界'):
        astro_asinh_luminance(img,strength=-2)


def test_astro_api_diagnostics_are_real(tmp_path):
    im=np.full((80,80,3),20,np.uint8)
    cv2.circle(im,(40,40),16,(45,90,150),-1)
    path=save(tmp_path/'stars.png',im);dest=tmp_path/'astro'
    data=run_workflow('astro_stretch',[path],dest,parameters={'strength':6.5,'black_point':.02,'highlight_protect':.9})
    assert {'astro_stretch.png','astro_gain_map.png','astro_stretch_report.json'} <= set(data['outputs'])
    assert json.loads((dest/'astro_stretch_report.json').read_text(encoding='utf8'))['black_point']==.02


def test_both_single_photo_modes_preserve_original(tmp_path):
    img=lowcontrast();path=save(tmp_path/'original.png',img);raw=path.read_bytes()
    run_workflow('clahe',[path],tmp_path/'out_c')
    run_workflow('astro_stretch',[path],tmp_path/'out_a')
    assert path.read_bytes()==raw
