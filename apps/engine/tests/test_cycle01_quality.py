"""Cycle 01: quality diagnostics for registration, exposure fusion, focus fusion."""
import json

import cv2
import numpy as np
import pytest

from photorecipelab.advanced import _align_pair
from photorecipelab.operations import WorkflowError, run_workflow
from photorecipelab.quality_fusion import exposure_fusion, focus_fusion


def textured(seed=8, h=220, w=280):
    rng = np.random.default_rng(seed)
    img = np.zeros((h, w, 3), np.uint8)
    for i in range(120):
        x, y = rng.integers(0, w), rng.integers(0, h)
        cv2.circle(img, (int(x), int(y)), int(rng.integers(2, 8)),
                   tuple(int(n) for n in rng.integers(30, 250, 3)), -1)
    return img


def save_paths(folder, images):
    names = []
    for i, img in enumerate(images):
        p = folder / f'{i:03d}.png'
        assert cv2.imwrite(str(p), img)
        names.append(p)
    return names


def test_registration_quality_affine_and_metadata():
    ref = textured()
    shift = cv2.warpAffine(ref, np.float32([[1, 0, 13], [0, 1, -7]]),
                           (ref.shape[1], ref.shape[0]), borderMode=cv2.BORDER_REFLECT_101)
    aligned, mask, info = _align_pair(ref, shift, 'auto')
    valid = mask > 0
    mae_before = np.mean(np.abs(ref[valid].astype(float) - shift[valid].astype(float)))
    mae_after = np.mean(np.abs(ref[valid].astype(float) - aligned[valid].astype(float)))
    assert info['method'] in {'ecc', 'orb'}
    assert info['coverage'] > .6
    assert info['similarity_after'] > info['similarity_before'] + .15
    assert mae_after < mae_before * .35


def test_low_texture_rejected():
    a = np.full((180, 200, 3), 80, np.uint8)
    with pytest.raises(WorkflowError):
        _align_pair(a, a.copy(), 'auto')


def test_exposure_motion_mask_and_reference_fallback():
    base = textured(seed=15, h=240, w=320)
    base = cv2.addWeighted(base, .6, np.full_like(base, 128), .4, 0)
    images = []
    for idx, factor in enumerate([.74, 1.0, 1.27]):
        img = np.uint8(np.clip(base.astype(np.float32) * factor, 0, 255))
        cv2.rectangle(img, (70 + 55 * idx, 88), (98 + 55 * idx, 115), (250, 244, 235), -1)
        images.append(img)
    result, ghost, report = exposure_fusion(images, ghost_threshold=.13)
    assert result.shape == base.shape
    assert ghost.shape == base.shape[:2]
    assert 0 < report['moving_area_fraction'] < .35
    assert ghost[100, 92] > 0
    assert report['output_type'].startswith('SDR')


def test_focus_soft_fusion_detail_and_confidence():
    rng = np.random.default_rng(77)
    base = rng.integers(20, 240, (240, 320, 3), dtype=np.uint8)
    a = cv2.GaussianBlur(base, (0, 0), 3.5)
    b = a.copy()
    a[:, :160] = base[:, :160]
    b[:, 160:] = base[:, 160:]
    merged, fmap, confidence, report = focus_fusion([a, b], smoothing=2.0)
    assert merged.shape == base.shape
    assert fmap.shape == confidence.shape == base.shape[:2]
    assert report['levels'] >= 1
    left_err = np.mean(abs(merged[35:-35, 35:125].astype(float) - base[35:-35, 35:125].astype(float)))
    right_err = np.mean(abs(merged[35:-35, 195:-35].astype(float) - base[35:-35, 195:-35].astype(float)))
    assert left_err < 16
    assert right_err < 16
    assert np.mean(fmap[:, :105]) < 100 and np.mean(fmap[:, -105:]) > 155


def test_full_processing_writes_diagnostics(tmp_path):
    base = textured(h=220, w=280)
    files = save_paths(tmp_path, [cv2.convertScaleAbs(base, alpha=a) for a in [.65, 1.0, 1.35]])
    dest = tmp_path / 'hdr'
    result = run_workflow('hdr_fusion', files, dest, parameters={'ghost_threshold': .20})
    assert {'fusion.png', 'ghost_mask.png', 'fusion_report.json'} <= set(result['outputs'])
    report = json.loads((dest / 'fusion_report.json').read_text(encoding='utf8'))
    assert report['ghost_threshold'] == .20
    assert len(report['registration']) == 3

    focus_dst = tmp_path / 'focus'
    focus_imgs = [cv2.GaussianBlur(base, (0, 0), 2), base]
    folder = tmp_path / 'focus_src'; folder.mkdir()
    focus_files = save_paths(folder, focus_imgs)
    output = run_workflow('focus', focus_files, focus_dst, parameters={'focus_smooth': 2.5})
    assert {'focus_stack.png', 'focus_map.png', 'focus_confidence.png', 'focus_report.json'} <= set(output['outputs'])
    focus_report = json.loads((focus_dst / 'focus_report.json').read_text(encoding='utf8'))
    assert len(focus_report['registration']) == 2


def test_quality_param_failure():
    im = textured()
    with pytest.raises(ValueError):
        focus_fusion([im, im], smoothing=0)
    with pytest.raises(ValueError):
        exposure_fusion([im, im], ghost_threshold=-.1)


def test_registration_quality_gate_values():
    from photorecipelab.registration_quality import assess_registration
    assert assess_registration(.1, .95, .94)['quality'] == 'high'
    assert assess_registration(.2, .65, .77)['quality'] == 'medium'
    assert assess_registration(.4, .57, .5)['needs_review'] is True
    with pytest.raises(ValueError):
        assess_registration(.2, float('nan'), .95)
    with pytest.raises(ValueError):
        assess_registration(.8, .2, .7)


@pytest.mark.parametrize('colored', [False, True])
def test_static_bracket_gamma_and_channel_clipping_are_not_motion(colored):
    # Five stops, nonlinear display response and individual channel saturation.
    # The former global median ratio produced broad false moving-region patches.
    y, x = np.mgrid[0:240, 0:320].astype(np.float32)
    linear = .018 + .7 * (x/319)**2 + .04*np.sin(y/12)
    linear = np.clip(linear, .005, 1)
    base = np.stack([linear*.42, linear*.75, linear] if colored else [linear]*3, axis=2)
    images=[]
    for ev in [-2,-1,0,1,2]:
        exposed=np.clip(base*2.**ev,0,1)
        display=np.where(exposed<=.0031308,12.92*exposed,1.055*exposed**(1/2.4)-.055)
        images.append(np.uint8(np.clip(display*255+.5,0,255)))
    result, mask, report=exposure_fusion(images,ghost_threshold=.1)
    assert report['moving_area_fraction'] < .005
    assert np.isfinite(result).all()
    assert result.max()-result.min()>80
    if colored:
        assert np.mean(result[...,2])>np.mean(result[...,0])
