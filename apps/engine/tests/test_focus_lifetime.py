"""Release per-frame scoring before allocating the next frame or cleanup."""
import weakref

import cv2
import numpy as np
import pytest

from photorecipelab import quality_fusion as focus
from photorecipelab.focus_photometry import _MappedFrame


@pytest.mark.parametrize('kind', ['flat', 'complementary', 'masked', 'brightness'])
def test_previous_response_is_released_before_the_next_score_and_consistency(monkeypatch, kind):
    rng = np.random.default_rng(1179)
    sharp = rng.integers(30, 190, (192, 288, 3), dtype=np.uint8)
    blur = cv2.GaussianBlur(sharp, (0, 0), 2)
    images = [blur.copy() for _ in range(3)]
    for index, image in enumerate(images):
        image[:, index*96:(index+1)*96] = sharp[:, index*96:(index+1)*96]
    kwargs = dict(source_indices=True, reference_index=1)
    if kind == 'flat':
        images = [np.full_like(sharp, 125) for _ in images]
    elif kind == 'masked':
        mask = np.full(sharp.shape[:2], 255, np.uint8)
        mask[:, :32] = 0
        images[0][:, :32] = 0
        kwargs['valid_masks'] = [mask, None, None]
    elif kind == 'brightness':
        # Defocus-independent flat patch means qualify the real lazy LUT.
        base = cv2.GaussianBlur(sharp, (0, 0), 1.5)
        images = [base, np.uint8(np.clip(base.astype(float)*1.1+.5, 0, 255)), base.copy()]
    expected = focus.focus_fusion(images, **kwargs)
    response, consistency = focus._focus_response, focus._focus_consistency
    previous = None
    scored = 0
    mapped = False
    def score(image, *args, **options):
        nonlocal previous, scored, mapped
        assert previous is None or previous() is None, 'previous full response is still live'
        result, noise = response(image, *args, **options)
        previous = weakref.ref(result)
        scored += 1
        mapped |= isinstance(image, _MappedFrame)
        return result, noise
    def cleanup(*args):
        assert scored == len(images) and previous() is None, 'last response overlaps cleanup buffers'
        return consistency(*args)
    monkeypatch.setattr(focus, '_focus_response', score)
    monkeypatch.setattr(focus, '_focus_consistency', cleanup)
    actual = focus.focus_fusion(images, **kwargs)
    for a, b in zip(actual[:3], expected[:3]):
        np.testing.assert_array_equal(a, b)
    assert actual[3] == expected[3]
    if kind == 'brightness':
        assert mapped
