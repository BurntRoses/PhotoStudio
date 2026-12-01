"""Brightness flicker, fit rejection, bounded views and frozen mapped sources."""
import hashlib
import json

import cv2
import numpy as np
import pytest

from photorecipelab.focus_photometry import match_brightness, _MappedFrame
from photorecipelab.quality_fusion import focus_fusion
from photorecipelab.operations import run_workflow
from photorecipelab.focus_review import export_confirmed
from photorecipelab.task_control import WorkflowCancelled, task_context


def scene(seed=172, gain=.1, noise=0):
    rng = np.random.default_rng(seed)
    truth = cv2.GaussianBlur(rng.integers(30, 210, (192, 288, 3), dtype=np.uint8), (0, 0), .6)
    blur = cv2.GaussianBlur(truth, (0, 0), 2.5)
    frames = []
    for i, scale in enumerate([1-gain, 1., 1+gain]):
        image = blur.copy()
        image[:, i*96:(i+1)*96] = truth[:, i*96:(i+1)*96]
        image = image.astype(np.float64)*scale
        if noise:
            image += rng.normal(0, noise, image.shape)
        frames.append(np.uint8(np.clip(image+.5, 0, 255)))
    return truth, frames


@pytest.mark.parametrize('gain', [.04, .1, .18])
@pytest.mark.parametrize('noise', [0, 3])
def test_matching_reduces_flicker_error_and_preserves_originals(gain, noise, monkeypatch):
    truth, frames = scene(gain=gain, noise=noise)
    before = [image.copy() for image in frames]
    for image in frames:
        image.setflags(write=False)
    actual, _, _, report = focus_fusion(frames, source_indices=True)
    fitting = report['photometric_alignment']
    assert fitting['applied_frames'] == [0, 2] and fitting['reference_index'] == 1
    for i in [0, 2]:
        estimated = fitting['frames'][i]['estimated_source_to_reference_gain']
        assert abs(estimated-[1-gain, 1, 1+gain][i]) < .003
    import photorecipelab.focus_photometry as photometry
    monkeypatch.setattr(photometry, 'match_brightness', lambda images, masks, ref: (images, fitting))
    previous = focus_fusion(frames)[0]
    mse = lambda image: np.mean((image.astype(np.float64)-truth)**2)
    assert mse(actual) < mse(previous)*.55
    for original, image in zip(before, frames):
        np.testing.assert_array_equal(image, original)


def test_same_brightness_keeps_original_objects_and_has_no_quantization():
    _, frames = scene(gain=0)
    mapped, report = match_brightness(frames, [None]*3, 1)
    assert all(a is b for a, b in zip(mapped, frames))
    assert report['applied_frames'] == []


@pytest.mark.parametrize('kind', ['colour', 'spatial', 'large', 'clipped', 'small'])
def test_inconsistent_or_unsupported_brightness_is_not_corrected(kind):
    rng = np.random.default_rng(390)
    reference = rng.integers(40, 180, (192, 288, 3), dtype=np.uint8)
    if kind == 'colour':
        image = np.uint8(reference.astype(float)*[.9, 1.1, 1.2])
    elif kind == 'spatial':
        scales = np.where(np.indices(reference.shape[:2])[1] < 144, .85, 1.2)
        image = np.uint8(reference*scales[..., None])
    elif kind == 'large':
        image = np.uint8(reference*.6)
    elif kind == 'clipped':
        reference[:] = 255
        image = np.full_like(reference, 220)
    else:
        reference = reference[:16, :24]
        image = np.uint8(reference*.9)
    mapped, report = match_brightness([reference, image], [None, None], 0)
    assert not report['applied_frames'] and mapped[1] is image


def test_masked_unknown_values_do_not_change_fit_output_or_diagnostics():
    _, frames = scene(gain=.1)
    masks = [np.full(frames[0].shape[:2], 255, np.uint8), None, None]
    masks[0][:, :35] = 0
    changed = [image.copy() for image in frames]
    frames[0][masks[0] == 0] = 0
    changed[0][masks[0] == 0] = np.random.default_rng(31).integers(
        0, 256, (np.count_nonzero(masks[0] == 0), 3), dtype=np.uint8)
    a = focus_fusion(frames, valid_masks=masks, reference_index=1, source_indices=True)
    b = focus_fusion(changed, valid_masks=masks, reference_index=1, source_indices=True)
    assert a[3]['photometric_alignment']['applied_frames'] == [0, 2]
    assert a[3] == b[3]
    for x, y in zip(a[:3], b[:3]):
        np.testing.assert_array_equal(x, y)


def test_mapping_is_monotone_common_rgb_and_applies_only_requested_slice():
    _, frames = scene()
    mapped, report = match_brightness(frames, [None]*3, 1)
    for i in [0, 2]:
        lookup = np.asarray(report['frames'][i]['lookup_table'], np.uint8)
        assert np.all(np.diff(lookup.astype(int)) >= 0)
        for key in [np.s_[2:17, 7:25], np.s_[3:25, :, 1], np.s_[::-2, ::-3, ::-1]]:
            np.testing.assert_array_equal(mapped[i][key], lookup[frames[i][key]])


@pytest.mark.parametrize('key', [
    np.s_[:], np.s_[..., 0], np.s_[::2, ::3], np.s_[::-1, ::-1, ::-1],
    np.s_[:, :, :1], np.s_[:1, :1, :], np.s_[0, 0], np.s_[0, 0, 0],
    np.s_[:0], np.s_[:, :0, 1], np.s_[None, ...], np.s_[[2, 0], [3, 1]],
])
def test_native_lookup_retains_all_bytes_shapes_and_strides(key):
    # Every input code appears in each colour, including non-monotone tables;
    # filtering/resampling is not an acceptable substitute for exact lookup.
    image = np.repeat(np.arange(256, dtype=np.uint8).reshape(16, 16, 1), 3, axis=2)
    image.setflags(write=False)
    lookup = np.random.default_rng(324).permutation(256).astype(np.uint8)
    actual = _MappedFrame(image, lookup)[key]
    expected = lookup[image[key]]
    assert actual.shape == expected.shape and actual.dtype == expected.dtype
    np.testing.assert_array_equal(actual, expected)
    np.testing.assert_array_equal(image[..., 0], np.arange(256).reshape(16, 16))


def test_brightness_sampling_stays_bounded_and_does_not_read_missing_cells():
    class Frame:
        shape = (4000, 6000, 3)
        def __init__(self, value, missing=False):
            self.value, self.missing, self.reads = value, missing, []
        def __getitem__(self, region):
            y, x = region
            assert y.stop-y.start == x.stop-x.start == 32
            if self.missing:
                assert y.start >= 500  # excluded by its geometry mask
            self.reads.append((y.start, x.start))
            return np.full((32, 32, 3), self.value, np.uint8)
    reference, source = Frame(100), Frame(90, True)
    mask = np.full(reference.shape[:2], 255, np.uint8)
    mask[:500] = 0
    _, report = match_brightness([reference, source], [None, mask], 0)
    assert report['applied_frames'] == [1]
    assert report['frames'][1]['estimated_source_to_reference_gain'] == .9
    assert report['frames'][1]['relative_patch_mad'] == 0
    assert report['frames'][1]['relative_patch_p90'] == 0
    assert report['frames'][1]['median_channel_disagreement'] == 0
    assert len(reference.reads) == 64 and len(source.reads) == 56


def test_colour_order_and_frame_reindexing_preserve_results():
    _, frames = scene(noise=3)
    a = focus_fusion(frames, reference_index=1, source_indices=True)
    order = [2, 0, 1]
    b = focus_fusion([im[..., order] for im in frames], reference_index=1, source_indices=True)
    np.testing.assert_array_equal(a[0][..., order], b[0])
    np.testing.assert_array_equal(a[1], b[1])
    c = focus_fusion(frames[::-1], reference_index=1, source_indices=True)
    np.testing.assert_array_equal(a[0], c[0])
    np.testing.assert_array_equal(a[1], 2-c[1])


def test_matching_can_be_cancelled():
    _, frames = scene()
    def stop(message):
        if '亮度一致性' in message:
            raise WorkflowCancelled()
    with task_context(stop), pytest.raises(WorkflowCancelled):
        focus_fusion(frames)


@pytest.mark.parametrize('masked', [False, True])
def test_v3_confirmation_uses_frozen_matched_pixels_without_reprocessing(tmp_path, monkeypatch, masked):
    _, frames = scene()
    paths = []
    for i, image in enumerate(frames):
        path = tmp_path/f'{i}.png'
        assert cv2.imwrite(str(path), image)
        paths.append(path)
    original_hashes = [hashlib.sha256(p.read_bytes()).hexdigest() for p in paths]
    if masked:
        mask = np.full(frames[0].shape[:2], 255, np.uint8)
        mask[:, :35] = 0
        monkeypatch.setattr('photorecipelab.operations._load_all', lambda *a, **kw:
            (frames, {'aligned': True, 'cropped': False, 'reference_index': 1}, [mask, None, None]))
    folder = tmp_path/'preview'
    result = run_workflow('focus', paths, folder, max_edge=0, auto_align=masked,
        auto_crop=False, parameters={'focus_stage': 'preview'})
    receipt = result['focus_preparation']
    assert receipt['version'] == 3 and receipt['masked_frames'] == ([0] if masked else [])
    report = json.loads((folder/'focus_report.json').read_text())
    lookup = np.asarray(report['photometric_alignment']['frames'][2]['lookup_table'], np.uint8)
    frozen = cv2.imread(str(folder/'focus_frames/0002.png'))
    np.testing.assert_array_equal(frozen, lookup[frames[2]])
    assert original_hashes == [hashlib.sha256(p.read_bytes()).hexdigest() for p in paths]
    for path in paths:
        path.unlink()
    def forbidden(*args, **kwargs):
        raise AssertionError('confirmation must not decode originals, fit or fuse')
    monkeypatch.setattr('photorecipelab.operations.read_image', forbidden)
    monkeypatch.setattr('photorecipelab.focus_photometry.match_brightness', forbidden)
    monkeypatch.setattr('photorecipelab.quality_fusion.focus_fusion', forbidden)
    dest = tmp_path/'confirmed'
    export_confirmed(folder, receipt, dest, 'parent', [{'frame': 2, 'rect': [120, 50, 20, 20]}])
    np.testing.assert_array_equal(cv2.imread(str(dest/'focus_stack.png'))[50:70, 120:140], frozen[50:70, 120:140])
    assert (dest/'focus_coverage.tiff').exists() == masked
    exact = tmp_path/'unchanged'
    export_confirmed(folder, receipt, exact, 'parent')
    assert (exact/'focus_stack.png').read_bytes() == (folder/'focus_candidate.png').read_bytes()
    (folder/'focus_frames/0002.png').write_bytes(b'changed')
    with pytest.raises(ValueError, match='已改变'):
        export_confirmed(folder, receipt, tmp_path/'tampered', 'parent')
