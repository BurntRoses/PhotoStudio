"""Native temporal noise bounds and complementary dense focus regressions."""
import cv2
import numpy as np
import pytest

from photorecipelab.focus_noise import _samples, refine_noise
from photorecipelab.quality_fusion import focus_fusion, _focus_noise_variance
from photorecipelab.task_control import WorkflowCancelled, task_context


def overlapping(seed=711, noise=0, reverse=False):
    rng = np.random.default_rng(seed)
    truth = rng.integers(40, 220, (192, 288, 3), dtype=np.uint8)
    blur = cv2.GaussianBlur(truth, (0, 0), 2)
    images = [blur.copy(), blur.copy()]
    images[0][:, :230] = truth[:, :230]
    images[1][:, 58:] = truth[:, 58:]
    if noise:
        images = [np.uint8(np.clip(image.astype(float)+rng.normal(0, noise, image.shape)+.5,
                                  0, 255)) for image in images]
    return truth, images[::-1] if reverse else images


@pytest.mark.parametrize('noise', [0, 3, 8])
@pytest.mark.parametrize('reverse', [False, True])
def test_dense_common_texture_keeps_both_complementary_clear_regions(noise, reverse):
    truth, images = overlapping(noise=noise, reverse=reverse)
    before = [image.copy() for image in images]
    for image in images:
        image.setflags(write=False)
    output, source, _, report = focus_fusion(images, source_indices=True)
    assert report['noise_estimation']['capped_frames'] == [0, 1]
    assert np.mean(source[20:-20, 20:44] == int(reverse)) > .999
    assert np.mean(source[20:-20, 244:268] == 1-int(reverse)) > .999
    assert np.abs(output.astype(float)-truth).mean() < .82*noise+.02
    for image, original in zip(images, before):
        np.testing.assert_array_equal(image, original)


@pytest.mark.parametrize('shape', [(5, 300), (131, 273), (301, 19)])
def test_native_samples_match_independent_full_filter_and_support(shape):
    rng = np.random.default_rng(110)
    image = rng.integers(0, 256, (*shape, 3), dtype=np.uint8)[:, ::-1]
    mask = np.full(shape, 255, np.uint8)
    mask[shape[0]//2, shape[1]//2] = 0
    ys = np.linspace(2, shape[0]-3, min(shape[0]-4, 256), dtype=int)
    xs = np.linspace(2, shape[1]-3, min(shape[1]-4, 256), dtype=int)
    actual, observed = _samples(image, mask, ys, xs)
    kernel = np.float32([[1, -2, 1], [-2, 4, -2], [1, -2, 1]])
    expected = cv2.filter2D(image.astype(np.float32), -1, kernel)[ys[:, None], xs[None, :]]
    valid = cv2.erode(mask, np.ones((3, 3), np.uint8))[ys[:, None], xs[None, :]] == 255
    np.testing.assert_array_equal(actual, expected)
    np.testing.assert_array_equal(observed, valid)
    assert len(ys)*len(xs) <= 65536


def test_unequal_noise_uses_full_difference_variance_not_equal_noise_assumption():
    rng = np.random.default_rng(191)
    truth = rng.integers(50, 200, (256, 256, 3), dtype=np.uint8)
    images = [np.uint8(np.clip(truth.astype(float)+rng.normal(0, sigma, truth.shape)+.5,
                               0, 255)) for sigma in [3, 12]]
    spatial = [_focus_noise_variance(image) for image in images]
    noise, report = refine_noise(images, [None, None], spatial, 0)
    sigma = np.sqrt(noise[0])*255
    assert np.all((sigma > 11.5) & (sigma < 13.5))
    # Dividing variance by two would incorrectly return around 8.75 DN.
    # The noisier frame additionally retains its positive spatial excess.
    assert np.all(noise[1] > noise[0]*1.5)
    assert report['capped_frames'] == [0, 1]


def test_noise_excess_prefers_an_equally_clear_clean_source_in_shared_region():
    truth, images = overlapping()
    rng = np.random.default_rng(502)
    images[1] = np.uint8(np.clip(images[1].astype(float)+rng.normal(0, 12, images[1].shape)+.5,
                                0, 255))
    _, source, _, _ = focus_fusion(images, source_indices=True)
    # Cross terms between noise and real texture still cause some mistakes;
    # the common-region decision must favour the clean source overall.
    assert np.mean(source[20:-20, 85:200] == 0) > .75
    assert np.mean(source[20:-20, 244:268] == 1) > .999


@pytest.mark.parametrize('reference', [0, 1])
def test_invalid_stencil_bytes_do_not_affect_noise_or_fused_output(reference):
    _, images = overlapping()
    masks = [None, None]
    masks[1-reference] = np.full(images[0].shape[:2], 255, np.uint8)
    masks[1-reference][:, :17] = 0
    masks[1-reference][60:88, 110:140] = 0
    changed = [image.copy() for image in images]
    invalid = masks[1-reference] == 0
    images[1-reference][invalid] = 0
    changed[1-reference][invalid] = np.random.default_rng(81).integers(
        0, 256, (invalid.sum(), 3), dtype=np.uint8)
    a = focus_fusion(images, valid_masks=masks, reference_index=reference, source_indices=True)
    b = focus_fusion(changed, valid_masks=masks, reference_index=reference, source_indices=True)
    for x, y in zip(a[:3], b[:3]):
        np.testing.assert_array_equal(x, y)
    assert a[3] == b[3]


@pytest.mark.parametrize('kind', ['tiny', 'overlap', 'low_noise'])
def test_insufficient_evidence_keeps_spatial_variance(kind):
    _, images = overlapping()
    masks = [None, None]
    spatial = [np.full(3, .01, np.float32) for _ in images]
    if kind == 'tiny':
        images = [image[:4] for image in images]
    elif kind == 'overlap':
        masks[1] = np.zeros(images[0].shape[:2], np.uint8)
        masks[1][20:30, 20:30] = 255
    else:
        spatial = [np.full(3, (1/255.)**2, np.float32) for _ in images]
    actual, report = refine_noise(images, masks, spatial, 0)
    assert report['capped_frames'] == []
    for a, b in zip(actual, spatial):
        np.testing.assert_array_equal(a, b)
        assert not np.shares_memory(a, b)


def test_native_sampler_supports_lazy_brightness_mapping():
    from photorecipelab.focus_photometry import _MappedFrame
    _, images = overlapping()
    lookup = np.uint8(np.clip(np.arange(256)/.9+.5, 0, 255))
    mapped = _MappedFrame(images[0], lookup)
    ys, xs = np.arange(2, 190, 3), np.arange(2, 286, 2)
    actual, valid = _samples(mapped, None, ys, xs)
    expected, _ = _samples(lookup[images[0]], None, ys, xs)
    np.testing.assert_array_equal(actual, expected)
    assert valid.all()


def test_paired_noise_can_cancel_before_reading_the_next_frame():
    _, images = overlapping()
    spatial = [_focus_noise_variance(image) for image in images]
    def cancel(message):
        if message and message.startswith('区分共同焦点纹理'):
            raise WorkflowCancelled()
    with task_context(cancel), pytest.raises(WorkflowCancelled):
        refine_noise(images, [None, None], spatial, 0)
