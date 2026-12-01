from pathlib import Path

import cv2
import numpy as np
import pytest

from photorecipelab.operations import WORKFLOWS, WorkflowError, run_workflow, _phase_align


def save(path: Path, img: np.ndarray):
    assert cv2.imwrite(str(path), img)
    return path


def test_modes_exist():
    assert {'median', 'average', 'max', 'hdr_fusion', 'focus', 'moon', 'timeslice', 'timelapse', 'spin360', 'panorama', 'colmap3d'} <= set(WORKFLOWS)


@pytest.mark.parametrize('mode,expected', [('average', 40), ('max', 70), ('median', 40)])
def test_pixel_composition(tmp_path, mode, expected):
    files = [save(tmp_path / f'{i:02}.png', np.full((90, 90, 3), v, dtype=np.uint8)) for i,v in enumerate([10,40,70])]
    # Fixed-camera composites do not require texture for registration.
    res=run_workflow(mode,files,tmp_path/'out')
    out=cv2.imread(str(tmp_path/'out'/'result.png'))
    assert 'result.png' in res['outputs']
    if mode=='average':
        from photorecipelab.scene_core import srgb_to_linear,linear_to_srgb
        expected=int(np.round(linear_to_srgb(np.mean(srgb_to_linear(np.array([10,40,70]))))))
    assert np.all(out==expected)
    if mode!='max':
        with pytest.raises(WorkflowError,match='配准'):
            run_workflow(mode,files,tmp_path/'align',auto_align=True)


def test_median_moving_object(tmp_path):
    rng = np.random.default_rng(2)
    texture = rng.integers(35, 85, size=(240, 280, 3), dtype=np.uint8)
    files=[]
    for n in range(5):
        im=texture.copy()
        x=20+45*n
        im[110:130,x:x+15] = (250, 10, 10)
        files.append(save(tmp_path/f'{n:03}.png', im))
    run_workflow('median', files, tmp_path/'out')
    out = cv2.imread(str(tmp_path/'out'/'result.png'))
    assert np.median(np.abs(out.astype(float)-texture.astype(float))) < 2


def test_timeslice(tmp_path):
    files=[]
    for n, val in enumerate([0, 100, 200]):
        files.append(save(tmp_path/f'{n:03}.png', np.full((60, 120, 3), val, dtype=np.uint8)))
    result=run_workflow('timeslice', files, tmp_path/'out')
    out=cv2.imread(str(tmp_path/'out'/'timeslice.png'))
    assert result['inputs']==3
    assert out[30,10,0] == 0 and out[30,60,0]==100 and out[30,110,0]==200


def test_spin360_html(tmp_path):
    files=[save(tmp_path/f'{i:03}.png', np.full((60,60,3), i*10, np.uint8)) for i in range(4)]
    data=run_workflow('spin360', files, tmp_path/'out')
    assert 'viewer.html' in data['outputs']
    assert 'frames/0003.png' in (tmp_path/'out'/'viewer.html').read_text(encoding='utf8')


def test_minimum_count(tmp_path):
    f=save(tmp_path/'one.png', np.full((100,100,3), 128, np.uint8))
    with pytest.raises(WorkflowError, match='至少需要'):
        run_workflow('colmap3d', [f], tmp_path/'out')


def test_phase_alignment_sign():
    rng=np.random.default_rng(4)
    im=(rng.random((320, 320, 3))*255).astype(np.uint8)
    shifted=cv2.warpAffine(im, np.float32([[1,0,9],[0,1,-5]]), (320,320),borderMode=cv2.BORDER_REFLECT_101)
    aligned=_phase_align(im, shifted)
    # Borders are not reliable due to required extrapolation.
    assert np.abs(aligned[30:-30, 30:-30].astype(float)-im[30:-30,30:-30].astype(float)).mean()<12


def test_hdr_fusion(tmp_path):
    rng = np.random.default_rng(123)
    base = rng.integers(15, 240, (210, 260, 3), dtype=np.uint8)
    files = [save(tmp_path / f'{i:03}.png', np.clip(base.astype(float)*factor, 0, 255).astype('uint8'))
             for i, factor in enumerate([.3, 1., 1.8])]
    data = run_workflow('hdr_fusion', files, tmp_path/'out')
    output = cv2.imread(str(tmp_path/'out'/'fusion.png'))
    assert output.shape == base.shape
    assert output.std() > 10
    assert {'fusion.png', 'ghost_mask.png', 'fusion_report.json'} <= set(data['outputs'])


def test_moon_pipeline(tmp_path):
    rng = np.random.default_rng(333)
    base = rng.integers(10, 230, (240, 240, 3), dtype=np.uint8)
    base = cv2.GaussianBlur(base,(0,0),1.1)
    files=[]
    for i in range(6):
        shifted=cv2.warpAffine(base, np.float32([[1,0,i-3],[0,1,3-i]]), (240,240),borderMode=cv2.BORDER_REFLECT_101)
        files.append(save(tmp_path/f'{i:03}.png', shifted))
    result=run_workflow('moon',files,tmp_path/'out')
    assert {'moon_stack.png','moon_quality_report.json','moon_frames.csv'} <= set(result['outputs'])
    import json
    report=json.loads((tmp_path/'out'/'moon_quality_report.json').read_text(encoding='utf8'))
    _,_,w,h=report['crop_rect']
    assert cv2.imread(str(tmp_path/'out'/'moon_stack.png')).shape == (h,w,3)
    assert w<base.shape[1] and h<base.shape[0]


def test_timelapse_pipeline(tmp_path):
    rng=np.random.default_rng(7)
    files=[save(tmp_path/f'{i:03}.png', rng.integers(0,255,(100,120,3),dtype=np.uint8)) for i in range(3)]
    result=run_workflow('timelapse',files,tmp_path/'out',fps=24)
    assert {'timelapse.mp4','timelapse_report.json','sequence_timeline.csv'} <= set(result['outputs'])
    assert (tmp_path/'out'/'timelapse.mp4').stat().st_size > 1000


def test_colmap_missing_dependency(tmp_path, monkeypatch):
    import photorecipelab.operations as ops
    monkeypatch.setattr(ops.shutil, 'which', lambda name: None)
    files = [save(tmp_path / f'{i:03}.png', np.full((48, 48, 3), i, np.uint8)) for i in range(12)]
    with pytest.raises(WorkflowError, match='未安装 COLMAP'):
        run_workflow('colmap3d', files, tmp_path / 'out')
