"""Original focal pixels survive coarse-pyramid leakage, with real seam guards."""
import cv2
import numpy as np
import pytest

from photorecipelab.focus_detail import preserve_source_detail
from photorecipelab.quality_fusion import _focus_blend, focus_fusion
from photorecipelab.task_control import WorkflowCancelled, task_context


def correct(images, winner, confidence, photometry=None, masks=None):
    counts = np.bincount(winner.ravel(), minlength=len(images))
    baseline = _focus_blend(images, winner, counts, 3, masks)
    output, report = preserve_source_detail(images, winner, confidence, baseline.copy(),
                                             counts, masks, photometry)
    return baseline, output, report


def test_native_detail_is_exact_in_confident_supported_source_regions():
    yy, xx = np.indices((96, 160))
    truth = np.repeat(np.uint8(80+xx//2)[..., None], 3, axis=2)
    first, second = truth.copy(), truth.copy()
    first[:, 90:] = 80
    second[:, :70] = 160
    winner = np.uint16(xx >= 80)
    baseline, result, report = correct([first, second], winner, np.full(xx.shape, 255, np.uint8))
    # Source-domain colours cannot be diluted by the lowpass of the other
    # defocused region, even though it remains active elsewhere in the image.
    np.testing.assert_array_equal(result[:, 15:50], first[:, 15:50])
    np.testing.assert_array_equal(result[:, 110:140], second[:, 110:140])
    assert np.any(baseline[:, 70:75] != result[:, 70:75])
    assert report['native_source_pixels'] > 0


def test_an_unsupported_colour_seam_keeps_the_existing_transition():
    h, w = 65, 129
    images = [np.full((h, w, 3), code, np.uint8) for code in (40, 180)]
    winner = np.uint16(np.indices((h, w))[1] >= 64)
    baseline, result, report = correct(images, winner, np.full((h, w), 255, np.uint8))
    # Both actual sources are flat: the 140DN step is invented by source
    # switching. Keep the pyramid transition exactly at both seam endpoints.
    np.testing.assert_array_equal(result[:, 63:65], baseline[:, 63:65])
    np.testing.assert_array_equal(result[:, :50], images[0][:, :50])
    np.testing.assert_array_equal(result[:, 80:], images[1][:, 80:])
    assert report['unsupported_seam_pairs'] == h


def test_a_boundary_already_present_in_sources_is_not_softened():
    h, w = 65, 129
    truth = np.full((h, w, 3), 40, np.uint8)
    truth[:, 64:] = 180
    winner = np.uint16(np.indices((h, w))[1] >= 64)
    baseline, result, report = correct([truth, truth.copy()], winner,
                                       np.full((h, w), 255, np.uint8))
    np.testing.assert_array_equal(result, truth)
    assert report['unsupported_seam_pairs'] == 0


def test_low_focus_margin_does_not_replace_pyramid_pixels():
    rng = np.random.default_rng(73)
    images = [rng.integers(0, 256, (35, 71, 3), dtype=np.uint8) for _ in range(2)]
    winner = np.uint16(np.indices((35, 71))[1] >= 35)
    for margin in (0, 64, 128):
        baseline, result, report = correct(images, winner, np.full(winner.shape, margin, np.uint8))
        np.testing.assert_array_equal(result, baseline)
        assert report['native_source_pixels'] == 0


def test_unmatched_exposure_is_kept_out_of_native_source_correction():
    images = [np.full((64, 96, 3), code, np.uint8) for code in (40, 180)]
    winner = np.uint16(np.indices((64, 96))[1] >= 48)
    confidence = np.where(winner == 1, 255, 0).astype(np.uint8)
    photometry = {'frames': [{'applied': False, 'estimated_source_to_reference_gain': 1.},
                             {'applied': False, 'estimated_source_to_reference_gain': 1.1}]}
    baseline, result, report = correct(images, winner, confidence, photometry)
    np.testing.assert_array_equal(result, baseline)
    assert report['native_source_pixels'] == 0


def test_source_order_and_readonly_inputs_are_preserved():
    rng = np.random.default_rng(39)
    images = [rng.integers(0, 256, (67, 101, 3), dtype=np.uint8) for _ in range(3)]
    originals = [image.copy() for image in images]
    for image in images:
        image.setflags(write=False)
    winner = rng.integers(0, 3, images[0].shape[:2], dtype=np.uint16)
    confidence = rng.integers(0, 256, winner.shape, dtype=np.uint8)
    _, before, _ = correct(images, winner, confidence)
    order = np.array([2, 0, 1])
    inverse = np.argsort(order)
    _, after, _ = correct([images[i] for i in order], inverse[winner].astype(np.uint16), confidence)
    # Planar accumulation can quantize a half-code differently after reordering.
    assert np.abs(before.astype(np.int16)-after.astype(np.int16)).max() <= 1
    for original, image in zip(originals, images):
        np.testing.assert_array_equal(original, image)


@pytest.mark.parametrize('shape', [(1, 5), (2, 3), (129, 193), (257, 17)])
def test_stripe_edges_and_small_images_use_the_same_source_rule(shape):
    image = np.full((*shape, 3), 125, np.uint8)
    yy, xx = np.indices(shape)
    winner = np.uint16((yy+xx) % 2)
    baseline, result, _ = correct([image, image.copy()], winner,
                                   np.full(shape, 255, np.uint8))
    np.testing.assert_array_equal(result, image)


@pytest.mark.parametrize('message', ['保留高置信焦点来源细节', '核对焦点边界的真实来源',
                                      '重建来源一致的焦点细节'])
def test_detail_pass_remains_cancellable(message):
    images = [np.full((257, 96, 3), code, np.uint8) for code in (40, 180)]
    winner = np.uint16(np.indices((257, 96))[1] >= 48)
    confidence = np.full(winner.shape, 255, np.uint8)
    def cancel(current):
        if current == message:
            raise WorkflowCancelled()
    with task_context(cancel), pytest.raises(WorkflowCancelled):
        correct(images, winner, confidence)


def test_missing_warp_values_cannot_change_detail_reconstruction():
    rng = np.random.default_rng(82)
    sharp = rng.integers(30, 220, (96, 160, 3), dtype=np.uint8)
    first = cv2.GaussianBlur(sharp, (0, 0), 2)
    first[:, :75] = sharp[:, :75]
    second = cv2.GaussianBlur(sharp, (0, 0), 2)
    second[:, 75:] = sharp[:, 75:]
    mask = np.full(sharp.shape[:2], 255, np.uint8)
    mask[:, :25] = 0
    a, b = second.copy(), second.copy()
    a[mask == 0] = 0
    b[mask == 0] = rng.integers(0, 256, (np.sum(mask == 0), 3), dtype=np.uint8)
    x = focus_fusion([first, a], valid_masks=[None, mask], reference_index=0, source_indices=True)
    y = focus_fusion([first, b], valid_masks=[None, mask], reference_index=0, source_indices=True)
    for first_output, second_output in zip(x[:3], y[:3]):
        np.testing.assert_array_equal(first_output, second_output)
    assert x[3] == y[3]
