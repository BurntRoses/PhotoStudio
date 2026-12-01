"""16-bit alignment and memory-bounded streaming regression (synthetic data)."""
from __future__ import annotations

import json
import numpy as np
import cv2
import pytest

from photorecipelab.precision import precision_average
from photorecipelab.precision_geometry import register_translation16
from photorecipelab.operations import WorkflowError, run_workflow


def scene(seed=12):
    rng=np.random.default_rng(seed)
    img=rng.integers(10000,57000,(240,340,3),dtype=np.uint16)
    return cv2.GaussianBlur(img,(5,5),1.1)


def shifted(img, dx, dy):
    return cv2.warpAffine(img,np.float32([[1,0,dx],[0,1,dy]]),
                         (img.shape[1],img.shape[0]),flags=cv2.INTER_LINEAR,
                         borderMode=cv2.BORDER_CONSTANT)


def test_16bit_registration_recovers_known_translation_with_report():
    src=scene(); moved=shifted(src,8,-6)
    result,mask,report=register_translation16(src,moved)
    assert result.dtype==np.uint16
    assert report['dx']==pytest.approx(8,abs=.5)
    assert report['dy']==pytest.approx(-6,abs=.5)
    assert report['proxy_mse_after']<report['proxy_mse_before']*.7
    assert 0.9 < report['overlap'] < 1
    assert np.mean(np.abs(src[mask].astype(np.float32)-result[mask].astype(np.float32)))<100


def test_featureless_16bit_sequence_fails_explicitly():
    plain=np.full((240,340,3),24000,np.uint16)
    with pytest.raises(ValueError,match='纹理'):
        register_translation16(plain,plain)


def test_large_shift_refused_instead_of_bogus_output():
    src=scene(); moved=shifted(src,55,0)
    with pytest.raises(ValueError,match='位移超出'):
        register_translation16(src,moved)


def save(path,data):
    assert cv2.imwrite(str(path),data)
    return path


def test_precision_disk_stripes_exact_rounding_and_cleanup(tmp_path):
    paths=[save(tmp_path/f'f_{i}.tif',np.full((96,128,3),int(v),np.uint16))
           for i,v in enumerate([10000,10001,40000,65534])]
    result=precision_average(paths,tmp_path/'job',assume_linear_tiff=True)
    got=cv2.imread(str(tmp_path/'job'/'linear_average_16bit.tiff'),cv2.IMREAD_UNCHANGED)
    assert np.all(got==31384)  # 125535 / 4 = 31383.75 rounded half up
    assert result['precision']['accumulator_dtype']=='float64'
    assert result['precision']['memory_strategy']=='disk-mapped-128-row-stripes'
    assert not list((tmp_path/'.scratch').glob('precision-*'))


def test_precision_alignment_outputs_cropped_16bit_data(tmp_path):
    original=scene()
    paths=[save(tmp_path/'a.tif',original),save(tmp_path/'b.tif',shifted(original,8,-6))]
    out=tmp_path/'job'
    result=precision_average(paths,out,assume_linear_tiff=True,
                            registration='translation',crop_intersection=True)
    merged=cv2.imread(str(out/'linear_average_16bit.tiff'),cv2.IMREAD_UNCHANGED)
    report=json.loads((out/'precision_alignment.json').read_text(encoding='utf8'))
    assert merged.dtype==np.uint16 and merged.shape[0]<original.shape[0]
    assert merged.shape[1]<original.shape[1]
    assert report['frames'][1]['dx']==pytest.approx(8,abs=.5)
    x,y,w,h=report['valid_intersection_xywh']
    assert np.mean(np.abs(merged.astype(np.float64)-original[y:y+h,x:x+w].astype(np.float64)))<90
    assert 'precision_alignment.json' in result['outputs']
    assert not list((tmp_path/'.scratch').glob('precision-*'))


def test_precision_alignment_uncropped_has_no_black_borders(tmp_path):
    original=scene()
    paths=[save(tmp_path/'a.tif',original),save(tmp_path/'b.tif',shifted(original,7,4))]
    precision_average(paths,tmp_path/'job',assume_linear_tiff=True,
                     registration='translation',crop_intersection=False)
    out=cv2.imread(str(tmp_path/'job'/'linear_average_16bit.tiff'),cv2.IMREAD_UNCHANGED)
    assert out.shape==original.shape
    # The reference fills uncovered pixels; no black fill leakage into borders.
    assert np.mean(out[0,:7])>3000


def test_highbit_alignment_opt_in_via_workflow_parameters(tmp_path):
    im=scene()
    paths=[save(tmp_path/'1.tif',im),save(tmp_path/'2.tif',shifted(im,8,-6))]
    output=run_workflow('precision_average',paths,tmp_path/'out',max_edge=0,
             auto_align=False,auto_crop=False,
             parameters={'tiff_linear':'on','precision_align':'translation','precision_crop':'on'})
    assert output['method']=='precision_average'
    assert (tmp_path/'out'/'precision_alignment.json').exists()
    with pytest.raises(WorkflowError,match='关闭自动对齐'):
        run_workflow('precision_average',paths,tmp_path/'bad',max_edge=0,
                     auto_align=True,auto_crop=False,parameters={'tiff_linear':'on'})


def test_failed_registration_cleans_scratch_disk(tmp_path):
    src=scene()
    paths=[save(tmp_path/'a.tif',src),save(tmp_path/'b.tif',shifted(src,65,0))]
    with pytest.raises(WorkflowError,match='无法安全配准'):
        precision_average(paths,tmp_path/'job',assume_linear_tiff=True,registration='translation')
    assert not list((tmp_path/'.scratch').glob('precision-*'))
    assert not (tmp_path/'job'/'linear_average_16bit.tiff').exists()
