"""Repeating measured texture must not be counted as independent noise."""
import cv2
import numpy as np
import pytest

from photorecipelab.focus_noise import _periodic_noise
from photorecipelab.quality_fusion import focus_fusion
from photorecipelab.task_control import WorkflowCancelled, task_context


def checker(size=1, shape=(192, 288)):
    y, x = np.indices(shape)
    return np.repeat(np.where((x//size+y//size) % 2, 60, 190)[..., None], 3, axis=2).astype(np.uint8)


@pytest.mark.parametrize('noise', [0, 3, 12])
@pytest.mark.parametrize('reverse', [False, True])
def test_complementary_periodic_detail_survives_the_noise_floor(noise, reverse):
    truth = checker()
    blur = cv2.GaussianBlur(truth, (0, 0), 2)
    images = [blur.copy(), blur.copy()]
    images[0][:, :187] = truth[:, :187]
    images[1][:, 101:] = truth[:, 101:]
    rng = np.random.default_rng(271)
    images = [np.uint8(np.clip(image.astype(float)+rng.normal(0, noise, image.shape)+.5, 0, 255)) for image in images]
    if reverse:
        images.reverse()
    originals = [image.copy() for image in images]
    for image in images:
        image.setflags(write=False)
    output, source, _, report = focus_fusion(images, source_indices=True)
    assert report['noise_estimation']['periodic']
    assert np.mean(source[20:-20, 20:70] == int(reverse)) > .999
    assert np.mean(source[20:-20, 220:270] == 1-int(reverse)) > .999
    assert np.abs(output.astype(float)-truth).mean() < .82*noise+.05
    for image, original in zip(images, originals):
        np.testing.assert_array_equal(image, original)


@pytest.mark.parametrize('size,sign', [(1, -1), (2, 1)])
def test_signed_repetition_uses_disjoint_stencils(size, sign):
    image = checker(size=size)
    estimates = [np.full(3, .2, np.float32)]
    records = _periodic_noise([image], [None], estimates)
    np.testing.assert_array_equal(estimates[0], np.zeros(3))
    assert records[0]['shift_yx'] == [0, 3 if size == 1 else 4]
    assert np.all(np.sign(records[0]['signed_correlation_bgr']) == sign)
    assert records[0]['samples'] <= 16384


def test_constant_sample_phase_still_recognizes_real_periodic_signal():
    # All 128 sample coordinates are four pixels apart. Removing a sample
    # mean would erase this real high-pass signal before checking agreement.
    estimates = [np.full(3, .2, np.float32)]
    records = _periodic_noise([checker(shape=(517, 517))], [None], estimates)
    assert records and records[0]['capped_channels_bgr'] == [0, 1, 2]
    np.testing.assert_array_equal(estimates[0], np.zeros(3))


def test_repetition_cancelled_noise_matches_independent_white_noise_scale():
    rng = np.random.default_rng(820)
    image = np.uint8(np.clip(checker(shape=(256, 256)).astype(float)+rng.normal(0, 8, (256, 256, 3))+.5, 0, 255))
    estimates = [np.full(3, .2, np.float32)]
    records = _periodic_noise([image], [None], estimates)
    sigma = np.sqrt(estimates[0])*255
    assert records and np.all((sigma > 7.2) & (sigma < 8.8))


@pytest.mark.parametrize('kind', ['independent', 'correlated', 'constant'])
def test_noise_without_repeating_structure_keeps_its_original_floor(kind):
    image = np.random.default_rng(179).normal(125, 20, (192, 288, 3)).astype(np.float32)
    if kind == 'correlated':
        image = cv2.GaussianBlur(image, (0, 0), 1.)
    elif kind == 'constant':
        image[:] = 125
    image = np.uint8(np.clip(image, 0, 255))
    initial = np.full(3, .2, np.float32)
    estimates = [initial.copy()]
    assert _periodic_noise([image], [None], estimates) == []
    np.testing.assert_array_equal(estimates[0], initial)


def test_periodic_noise_is_measured_per_colour():
    image = checker()
    image[..., 1] = np.random.default_rng(819).integers(70, 180, image.shape[:2], dtype=np.uint8)
    image[..., 2] = 125
    estimates = [np.full(3, .2, np.float32)]
    records = _periodic_noise([image], [None], estimates)
    assert records[0]['capped_channels_bgr'] == [0]
    assert estimates[0][0] == 0 and np.all(estimates[0][1:] == .2)


@pytest.mark.parametrize('kind', ['tiny', 'few_observations'])
def test_insufficient_native_support_is_not_used(kind):
    image = checker(shape=(23, 100) if kind == 'tiny' else (192, 288))
    mask = None
    if kind == 'few_observations':
        mask = np.zeros(image.shape[:2], np.uint8)
        mask[30:45, 50:65] = 255
    estimates = [np.full(3, .2, np.float32)]
    assert _periodic_noise([image], [mask], estimates) == []
    np.testing.assert_array_equal(estimates[0], np.full(3, .2, np.float32))


def test_unknown_stencil_bytes_do_not_change_periodicity_or_fusion():
    reference = cv2.GaussianBlur(checker(), (0, 0), 2)
    source = checker()
    mask = np.full(source.shape[:2], 255, np.uint8)
    mask[:, :25] = 0
    mask[75:110, 100:130] = 0
    changed = source.copy()
    source[mask == 0] = 0
    changed[mask == 0] = np.random.default_rng(718).integers(0, 256, ((mask == 0).sum(), 3), dtype=np.uint8)
    a = focus_fusion([reference, source], valid_masks=[None, mask], reference_index=0, source_indices=True)
    b = focus_fusion([reference, changed], valid_masks=[None, mask], reference_index=0, source_indices=True)
    assert a[3]['noise_estimation']['periodic'] and a[3] == b[3]
    for x, y in zip(a[:3], b[:3]):
        np.testing.assert_array_equal(x, y)


def test_periodic_checks_can_cancel_between_shifts():
    calls = 0
    def cancel(message):
        nonlocal calls
        if message == '核对原像素重复结构与噪声':
            calls += 1
            if calls == 2:
                raise WorkflowCancelled()
    # Random structure has no accepted first shift, so the next is reached.
    image = np.random.default_rng(19).integers(40, 220, (128, 192, 3), dtype=np.uint8)
    with task_context(cancel), pytest.raises(WorkflowCancelled):
        _periodic_noise([image], [None], [np.full(3, .2, np.float32)])


def test_near_two_frame_noise_bound_needs_no_periodic_correction():
    rng = np.random.default_rng(319)
    image = np.uint8(np.clip(checker().astype(float)+rng.normal(0, 12, (192, 288, 3))+.5, 0, 255))
    initial = np.full(3, 2*(12/255.)**2, np.float32)
    estimates = [initial.copy()]
    records = _periodic_noise([image], [None], estimates)
    assert records and not records[0]['capped_channels_bgr']
    np.testing.assert_array_equal(estimates[0], initial)


@pytest.mark.parametrize('kind', ['left', 'right', 'rows', 'spot'])
@pytest.mark.parametrize('seed', [682, 5901])
def test_spatially_concentrated_noise_does_not_cap_to_the_quiet_majority(kind, seed):
    image = checker(shape=(256, 384))
    y, x = np.indices(image.shape[:2])
    sigma = np.full(image.shape[:2], 2.)
    if kind == 'left': sigma[:, :192] = 20
    elif kind == 'right': sigma[:, 192:] = 20
    elif kind == 'rows': sigma[::4] = 20
    else: sigma[(x-192)**2+(y-128)**2 < 53**2] = 24
    image = np.uint8(np.clip(image.astype(float)+
        np.random.default_rng(seed).normal(0, 1, image.shape)*sigma[..., None]+.5, 0, 255))
    initial = np.full(3, .2, np.float32)
    estimates = [initial.copy()]
    records = _periodic_noise([image], [None], estimates)
    # Repetition alone is insufficient to justify a stationary noise model.
    assert records and all(not row['capped_channels_bgr'] for row in records)
    np.testing.assert_array_equal(estimates[0], initial)
