"""Keep registration choices while releasing losing pixels and reusing matches."""
import weakref

import cv2
import numpy as np
import pytest

from photorecipelab import advanced, operations
from test_fusion_registration import scene


@pytest.mark.parametrize('scores', [(.9, .8, .85), (.8, .9, .95), (.9, .9, .9), (.9, .2, .85)])
def test_losing_candidates_are_released_before_next_warp(monkeypatch, scores):
    reference = np.full((24, 32, 3), 100, np.uint8)
    pose = np.eye(2, 3, dtype=np.float32)
    measured = iter((.4, *scores))
    monkeypatch.setattr(advanced, '_norm_correlation', lambda *args: next(measured))
    monkeypatch.setattr(advanced, '_orb_matches', lambda *args: ())
    monkeypatch.setattr(advanced, '_orb_transform', lambda *args, **kw: (pose.copy(), 0))
    monkeypatch.setattr(operations, '_estimate_ecc_motion', lambda *args: pose.copy())
    images, masks = [], []
    ranks = [value+.04-(.003 if i == 2 else 0) for i, value in enumerate(scores)]
    def warp(*args, **kwargs):
        index = len(images)
        if index:
            best = max(range(index), key=lambda i: ranks[i])
            for previous in range(index):
                assert (images[previous]() is not None) == (previous == best)
                assert (masks[previous]() is not None) == (previous == best)
        image = np.full_like(reference, index+1)
        mask = np.full(reference.shape[:2], 255, np.uint8)
        images.append(weakref.ref(image));masks.append(weakref.ref(mask))
        return image, mask
    monkeypatch.setattr(operations, '_warp_with_mask', warp)
    output, mask, report = advanced._align_pair(reference, reference.copy(), 'auto')
    best = max(range(3), key=lambda i: ranks[i])
    assert report['method'] == ('ecc', 'orb', 'orb_affine')[best]
    assert np.all(output == best+1) and np.all(mask == 255)
    assert [ref() is not None for ref in images] == [i == best for i in range(3)]
    assert [ref() is not None for ref in masks] == [i == best for i in range(3)]


@pytest.mark.parametrize('partial_fails', [False, True])
def test_both_ransac_models_share_one_feature_measurement(monkeypatch, partial_fails):
    reference = scene()
    matrix = cv2.getRotationMatrix2D((320, 240), 3., 1.025)
    matrix[0, 1] += .035
    matrix[:, 2] += [9, -5]
    current = cv2.warpAffine(reference, matrix, (640, 480))
    current = np.uint8(np.clip(current.astype(float)*.65+8, 0, 255))
    matches_fn, transform_fn = advanced._orb_matches, advanced._orb_transform
    measured, fitted = [], []
    def measure(*args):
        result = matches_fn(*args)
        measured.append(result)
        return result
    def fit(*args, **kwargs):
        assert kwargs['matches'] is measured[0]
        before = [array.copy() for array in kwargs['matches'][:2]]
        fitted.append(kwargs['affine'])
        try:
            return transform_fn(*args, **kwargs)
        finally:
            for actual, expected in zip(kwargs['matches'][:2], before):
                np.testing.assert_array_equal(actual, expected)
    if partial_fails:
        monkeypatch.setattr(cv2, 'estimateAffinePartial2D', lambda *args, **kwargs: (None, None))
    monkeypatch.setattr(advanced, '_orb_matches', measure)
    monkeypatch.setattr(advanced, '_orb_transform', fit)
    _, _, report = advanced._align_pair(reference, current, 'auto')
    assert len(measured) == 1 and fitted == [False, True]
    assert report['method'] == 'orb_affine' and report['similarity_after'] > .91
