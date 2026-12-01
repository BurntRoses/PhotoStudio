"""Known-truth colour, noise, categorical provenance and occlusion regressions."""
import json
import cv2
import numpy as np
import pytest
import tifffile

from photorecipelab.quality_fusion import focus_fusion, _focus_consistency
from photorecipelab.operations import run_workflow


def test_isoluminant_colour_texture_is_kept_in_both_focus_regions():
    yy, xx = np.mgrid[:128, :192]
    colours = np.uint8([[200, 90, 110], [20, 110, 140]])
    assert np.ptp(cv2.cvtColor(colours[None], cv2.COLOR_BGR2GRAY)) == 0
    truth = colours[(xx//3+yy//3) % 2]
    blur = cv2.GaussianBlur(truth, (0, 0), 2.5)
    first, second = blur.copy(), blur.copy()
    first[:, :96], second[:, 96:] = truth[:, :96], truth[:, 96:]
    result, source, confidence, _ = focus_fusion([first, second], source_indices=True)
    for x1, x2, index in [(16, 80, 0), (112, 176, 1)]:
        roi = np.s_[16:-16, x1:x2]
        assert np.abs(result[roi].astype(float)-truth[roi]).mean() < .5
        assert np.mean(source[roi] == index) > .99
        assert np.mean(confidence[roi]) > 200


@pytest.mark.parametrize('reverse', [False, True])
def test_noise_alone_is_not_focused_detail(reverse):
    clean = np.full((128, 192, 3), 125, np.uint8)
    noisy = np.clip(clean.astype(float)+np.random.default_rng(25).normal(0, 12, clean.shape), 0, 255).astype(np.uint8)
    frames = [clean, noisy][::-1] if reverse else [clean, noisy]
    result, source, confidence, report = focus_fusion(frames, source_indices=True)
    np.testing.assert_array_equal(result, clean)
    assert np.all(source == (1 if reverse else 0))
    assert not confidence.any()
    assert report['active_pyramid_sources'] == 1


def test_neighbour_cleanup_does_not_depend_on_numeric_source_order():
    labels = np.uint16([[2, 2, 0, 0, 0], [2, 2, 0, 0, 0],
                        [1, 1, 2, 0, 0], [1, 1, 0, 2, 2], [1, 1, 2, 2, 2]])
    permutation = np.uint16([2, 0, 1])
    np.testing.assert_array_equal(_focus_consistency(permutation[labels], 3),
                                  permutation[_focus_consistency(labels, 3)])


@pytest.mark.parametrize('reverse', [False, True])
@pytest.mark.parametrize('texture_sigma', [0, .5])
def test_dense_texture_is_not_discarded_as_noise(texture_sigma, reverse):
    sharp = np.random.default_rng(20).integers(40, 220, (256, 384, 3), dtype=np.uint8)
    if texture_sigma:
        sharp = cv2.GaussianBlur(sharp, (0, 0), texture_sigma)
    blurred = cv2.GaussianBlur(sharp, (0, 0), 2)
    frames = [sharp, blurred][::-1] if reverse else [sharp, blurred]
    result, source, _, report = focus_fusion(frames, source_indices=True)
    np.testing.assert_array_equal(result,sharp)
    assert np.all(source == (1 if reverse else 0))
    assert report['shared_detail_rescue_frames'] == [1 if reverse else 0]


def test_thin_occluding_foreground_preserves_its_colour_and_background():
    rng = np.random.default_rng(66)
    h, w = 180, 240
    background = cv2.GaussianBlur(rng.integers(20, 230, (h, w, 3), dtype=np.uint8), (0, 0), .8)
    mask = np.zeros((h, w), np.float32)
    cv2.ellipse(mask, (w//2, h//2), (8, 70), 25, 0, 360, 1, -1)
    colour = np.float32([35, 210, 35])
    truth = np.uint8(background*(1-mask[..., None])+colour*mask[..., None])
    near = np.uint8(cv2.GaussianBlur(background, (0, 0), 3)*(1-mask[..., None])+colour*mask[..., None])
    halo = cv2.GaussianBlur(mask, (0, 0), 3)[..., None]
    far = np.uint8(background*(1-halo)+colour*halo)
    result, _, _, _ = focus_fusion([near, far])
    assert np.abs(result.astype(float)-truth).mean() < .6
    inside = cv2.erode(mask, np.ones((3, 3), np.uint8)) > .99
    assert np.abs(result[inside].astype(float)-colour).mean() < 2


def test_lossless_source_tiff_matches_report_and_display_map(tmp_path):
    rng = np.random.default_rng(43)
    sharp = rng.integers(30, 230, (96, 144, 3), dtype=np.uint8)
    blur = cv2.GaussianBlur(sharp, (0, 0), 3)
    paths = []
    for i, name in enumerate(['z.png', 'a.png', 'm.png']):
        image = blur.copy()
        image[:, 48*i:48*(i+1)] = sharp[:, 48*i:48*(i+1)]
        path = tmp_path/name
        assert cv2.imwrite(str(path), image)
        paths.append(path)
    out = tmp_path/'out'
    result = run_workflow('focus', paths, out, max_edge=0, auto_align=False, auto_crop=False)
    assert 'focus_sources.tiff' in result['outputs']
    indices = tifffile.imread(out/'focus_sources.tiff')
    display = cv2.imread(str(out/'focus_map.png'), cv2.IMREAD_GRAYSCALE)
    report = json.loads((out/'focus_report.json').read_text(encoding='utf8'))
    assert indices.dtype == np.uint16 and set(np.unique(indices)) == {0, 1, 2}
    assert report['source_files'] == [path.name for path in paths]
    assert np.bincount(indices.ravel(), minlength=3).tolist() == report['source_pixel_counts']
    np.testing.assert_array_equal(display, np.uint8(indices.astype(np.float32)*127.5))


@pytest.mark.parametrize('shape', [(1, 1, 3), (2, 3, 3), (31, 47, 3)])
def test_small_odd_and_noncontiguous_frames(shape):
    a = np.random.default_rng(9).integers(0, 256, shape, dtype=np.uint8)
    result, _, confidence, _ = focus_fusion([a[:, ::-1], a[:, ::-1]])
    np.testing.assert_array_equal(result, a[:, ::-1])
    assert not confidence.any()
