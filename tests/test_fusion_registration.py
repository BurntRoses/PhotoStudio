"""Known geometry verifies the alignment used by both fusion entry points."""
import json
import cv2
import numpy as np
import pytest
from photorecipelab.advanced import _align_pair
from photorecipelab.operations import _load_all_uncached, run_workflow, WorkflowError


def scene():
    rng = np.random.default_rng(20261024)
    image = cv2.GaussianBlur(rng.integers(25, 215, (480, 640, 3), dtype=np.uint8), (5, 5), 1.)
    for _ in range(80):
        x, y = rng.integers([30, 30], [610, 450])
        cv2.circle(image, (int(x), int(y)), int(rng.integers(3, 16)), tuple(map(int, rng.integers(30, 225, 3))), -1)
    return image


@pytest.mark.parametrize('skew', [0., .035])
def test_rotation_scale_skew_and_exposure_registration(skew):
    reference = scene()
    matrix = cv2.getRotationMatrix2D((320, 240), 3., 1.025)
    matrix[0, 1] += skew
    matrix[:, 2] += [9, -5]
    current = cv2.warpAffine(reference, matrix, (640, 480))
    current = np.clip(current.astype(float)*.65 + 8, 0, 255).astype(np.uint8)
    _, mask, report = _align_pair(reference, current, 'auto')
    assert report['similarity_after'] > .91
    assert report['similarity_after'] > report['similarity_before'] + .3
    assert (mask > 0).mean() > .85
    if skew:
        assert report['method'] == 'orb_affine'


@pytest.mark.parametrize('method,report_name', [('hdr_fusion','fusion_report.json'),('focus','focus_report.json')])
def test_fusion_defaults_register_and_crop_rotated_frames(tmp_path, method, report_name):
    reference = scene()
    files = []
    for i, angle in enumerate([-2., 0., 2.]):
        matrix = cv2.getRotationMatrix2D((320,240), angle, 1.)
        matrix[:,2] += [i*2-2, 1-i]
        image = cv2.warpAffine(reference, matrix, (640,480))
        if method == 'hdr_fusion':
            image = np.clip(image.astype(float)*[.6,1.,1.4][i],0,255).astype(np.uint8)
        path = tmp_path/f'{i}.png';cv2.imwrite(str(path),image);files.append(path)
    images, geometry = _load_all_uncached(files, 640, 'auto', True)
    assert geometry['aligned'] and geometry['cropped']
    assert images[0].shape[1] < 640 and images[0].shape[0] < 480
    assert all(image.min() > 0 for image in images), 'Cropping must exclude black rotation corners'
    output = tmp_path/'result'
    run_workflow(method, files, output, max_edge=640)
    report = json.loads((output/report_name).read_text(encoding='utf8'))
    assert len(report['registration']) == 3
    assert all(frame['similarity_after'] > .9 for frame in report['registration'])


def test_unrelated_frames_fail_instead_of_fusing_silently():
    image = scene()
    with pytest.raises(WorkflowError):
        _align_pair(image, np.random.default_rng(3).integers(0,255,image.shape,dtype=np.uint8), 'auto')


def test_clipped_bracket_uses_remaining_texture_for_alignment():
    reference = scene()
    # Strong clipping is intentional in the upper bracket.
    current = np.clip(reference.astype(float)*2.3,0,255).astype(np.uint8)
    _,_,report = _align_pair(reference,current,'auto')
    assert report['similarity_after'] > .99
    assert report['method'] == 'identity'
