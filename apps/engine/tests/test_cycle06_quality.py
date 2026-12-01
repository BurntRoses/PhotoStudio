"""Cycle 06 algorithm tests: synthetic input is deliberately not real field evidence."""
from __future__ import annotations

import csv
import json
import zipfile
from pathlib import Path

import cv2
import numpy as np
import pytest

from photorecipelab.channel_quality import align_rgb
from photorecipelab.restoration_quality import motion_psf, restore_luma
from photorecipelab.frame_quality import rank_frames, evaluate_frame
from photorecipelab.operations import run_workflow, WorkflowError


def stars(seed=7,h=224,w=288):
    rng=np.random.default_rng(seed)
    canvas=np.full((h,w),12,np.uint8)
    for _ in range(140):
        x=int(rng.integers(18,w-18));y=int(rng.integers(18,h-18))
        cv2.circle(canvas,(x,y),int(rng.integers(1,4)),int(rng.integers(100,235)),-1)
    return cv2.GaussianBlur(canvas,(3,3),.55)


def test_rgb_translation_restores_sparse_star_channels():
    gray=stars();h,w=gray.shape
    b=cv2.warpAffine(gray,np.float32([[1,0,4],[0,1,-3]]),(w,h),borderMode=cv2.BORDER_REFLECT_101)
    r=cv2.warpAffine(gray,np.float32([[1,0,-2],[0,1,2]]),(w,h),borderMode=cv2.BORDER_REFLECT_101)
    output,heat,report=align_rgb(cv2.merge([b,gray,r]))
    assert output.shape==(h,w,3) and heat.shape==(h,w,3)
    assert report['mean_chroma_difference_before']>7
    assert report['mean_chroma_difference_after']<report['mean_chroma_difference_before']*.30
    shifts=report['channel_transforms']
    assert abs(shifts[0]['dx']-4)<.3 and abs(shifts[0]['dy']+3)<.8
    assert abs(shifts[1]['dx']+2)<.3


def test_rgb_identity_and_low_detail_rejection():
    g=stars()
    out,_,info=align_rgb(cv2.merge([g,g,g]))
    assert np.array_equal(out[:,:,0],g)
    assert all(s['method']=='identity' for s in info['channel_transforms'])
    with pytest.raises(ValueError,match='纹理'):
        align_rgb(np.full((160,200,3),128,np.uint8))


def test_rgb_large_shift_rejection():
    gray=stars();h,w=gray.shape
    shifted=cv2.warpAffine(gray,np.float32([[1,0,25],[0,1,0]]),(w,h),borderMode=cv2.BORDER_REFLECT_101)
    with pytest.raises(ValueError,match='置信度|位移'):
        align_rgb(cv2.merge([shifted,gray,gray]),max_shift=10)


def test_motion_psf_normalizes_and_bounds():
    for angle in [0,45,90]:
        psf=motion_psf(9,angle)
        assert abs(float(psf.sum())-1)<1e-6
    with pytest.raises(ValueError):motion_psf(40,0)


def test_conservative_restore_improves_controlled_blur():
    img=cv2.merge([stars()]*3)
    soft=cv2.GaussianBlur(img,(0,0),1.0)
    output,change,report=restore_luma(soft,mode='conservative',strength=.65)
    before=np.mean((soft.astype(np.float32)-img.astype(np.float32))**2)
    after=np.mean((output.astype(np.float32)-img.astype(np.float32))**2)
    assert after < before*.9
    assert report['maximum_luma_change']<=.24+1e-5
    assert int(change.sum())>0


def test_motion_deconv_outputs_diagnostics_without_promising_recovery():
    img=cv2.merge([stars()]*3)
    out,change,report=restore_luma(cv2.GaussianBlur(img,(0,0),1.5),mode='motion',angle=5,length=8)
    assert out.shape==img.shape and int(change.max())>0
    assert report['motion_psf']['length']==8
    assert any('Cannot recover' in x for x in report['limitations'])


def test_frame_ranks_progressive_blur_correctly():
    clean=cv2.merge([stars()]*3)
    images=[cv2.GaussianBlur(clean,(0,0),sigma) for sigma in [.6,1.,2.,3.]]
    ranks,scores,maps=rank_frames(images)
    assert ranks==[0,1,2,3],scores
    assert maps[0].shape==clean.shape[:2]


def test_quality_detects_hard_clipping_and_fails_on_bad_input():
    clean=cv2.merge([stars()]*3)
    good,_=evaluate_frame(clean)
    bad,_=evaluate_frame(np.full_like(clean,255))
    assert bad['clipped_fraction']>.99
    assert bad['score']<good['score']
    assert '高比例曝光裁切' in bad['flags']
    with pytest.raises(ValueError):evaluate_frame(clean,region='alien')


def test_frame_quality_region_choice_changes_score():
    image=np.full((240,240,3),48,np.uint8)
    rng=np.random.default_rng(21)
    image[:60,:60]=rng.integers(0,255,(60,60,3),dtype=np.uint8)
    a,_=evaluate_frame(image,region='center')
    b,_=evaluate_frame(image,region='full')
    assert b['score']>a['score']


def save(path,image):
    ok=cv2.imwrite(str(path),image);assert ok
    return path


def test_deblur_api_produces_diff_and_provenance(tmp_path):
    img=cv2.merge([stars()]*3)
    path=save(tmp_path/'input.png',cv2.GaussianBlur(img,(0,0),1.0))
    dest=tmp_path/'out'
    result=run_workflow('deblur',[path],dest,parameters={'mode':'conservative','strength':.7})
    assert {'deblurred.png','change_map.png','restoration_report.json'} <= set(result['outputs'])
    assert json.loads((dest/'restoration_report.json').read_text(encoding='utf8'))['source_is_preserved']


def test_rgb_api_contains_quality_report(tmp_path):
    gray=stars();h,w=gray.shape
    b=cv2.warpAffine(gray,np.float32([[1,0,2],[0,1,0]]),(w,h),borderMode=cv2.BORDER_REFLECT_101)
    r=cv2.warpAffine(gray,np.float32([[1,0,-3],[0,1,1]]),(w,h),borderMode=cv2.BORDER_REFLECT_101)
    path=save(tmp_path/'rgb.png',cv2.merge([b,gray,r]))
    dest=tmp_path/'rgb_out';result=run_workflow('channel_align',[path],dest,parameters={'max_shift':15})
    assert {'rgb_aligned.png','channel_residual.png','rgb_registration_report.json'} <= set(result['outputs'])
    assert len(json.loads((dest/'rgb_registration_report.json').read_text(encoding='utf8'))['channel_transforms'])==2


def test_frame_select_api_preserves_originals_and_emits_explainable_csv(tmp_path):
    img=cv2.merge([stars()]*3)
    paths=[save(tmp_path/f'{i:03d}.png',cv2.GaussianBlur(img,(0,0),sigma)) for i,sigma in enumerate([2.5,.7,1.5,3.])]
    original={p.name:p.read_bytes() for p in paths}
    dest=tmp_path/'frames_out';result=run_workflow('frame_select',paths,dest,parameters={'retain':.25,'quality_region':'center'})
    with (dest/'quality_report.csv').open(encoding='utf8',newline='') as f: rec=list(csv.DictReader(f))
    assert rec[0]['filename']=='001.png'
    with zipfile.ZipFile(dest/'selected_frames.zip') as z:assert len(z.namelist())==1
    assert (dest/'quality_heatmap.png').exists()
    assert all(p.read_bytes()==original[p.name] for p in paths)
    assert 'quality_report.json' in result['outputs']


def test_api_rejects_unknown_or_out_of_bounds_parameters(tmp_path):
    paths=[save(tmp_path/f'{i}.png',cv2.merge([stars()]*3)) for i in range(2)]
    with pytest.raises(WorkflowError,match='范围'):
        run_workflow('channel_align',[paths[0]],tmp_path/'bad',parameters={'max_shift':100})
    with pytest.raises(WorkflowError,match='不支持'):
        run_workflow('frame_select',paths,tmp_path/'bad2',parameters={'face_model':'hallucinated'})
