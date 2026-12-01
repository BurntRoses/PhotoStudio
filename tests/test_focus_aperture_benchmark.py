"""Check the optical control's visibility order against discrete ray examples."""
import importlib
from pathlib import Path

import numpy as np
import pytest


@pytest.fixture
def aperture(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]/'scripts'))
    return importlib.import_module('focus_aperture')


def test_disk_quadrature_has_zero_shift_and_equal_area_radial_moment(aperture):
    points = aperture.aperture_samples()
    np.testing.assert_allclose(points.mean(axis=0), 0, atol=1e-15)
    np.testing.assert_allclose(np.mean(np.sum(points*points, axis=1)), .5, atol=1e-15)
    assert np.all(np.sum(points*points, axis=1) < 1)
    np.testing.assert_array_equal(points[:64], -points[64:])


@pytest.mark.parametrize('count', [True, 0, 1, -2, 3, 2.0])
def test_disk_quadrature_requires_complete_antipodal_pairs(aperture, count):
    with pytest.raises(ValueError):
        aperture.aperture_samples(count)


def test_focused_plane_is_exact_and_input_pixels_remain_read_only(aperture):
    image = np.random.default_rng(14).random((13, 17, 3), dtype=np.float32)
    plane = np.dstack((image, np.ones(image.shape[:2], np.float32)))
    plane.setflags(write=False)
    actual = aperture.render_aperture([plane], [2], 2, 20, aperture.aperture_samples())
    np.testing.assert_array_equal(actual, image)
    np.testing.assert_array_equal(plane[..., :3], image)


def test_visibility_is_composited_per_ray_before_aperture_average(aperture):
    # Integer ray translations permit an independent np.roll reference in the
    # interior. Averaging each plane first gives a different visibility result.
    background = np.zeros((5, 13, 3), np.float32)
    background[:, 6:] = (20, 100, 220)
    alpha = np.zeros((5, 13), np.float32)
    alpha[:, 6] = 1
    foreground = np.float32([200, 40, 20])*alpha[..., None]
    planes = [np.dstack((background, np.ones(alpha.shape, np.float32))), np.dstack((foreground, alpha))]
    rays = np.float64([[-1, 0], [1, 0]])
    actual = aperture.render_aperture(planes, [-1, 1], 0, 1, rays)
    samples = [(np.roll(background, -shift, axis=1), np.roll(foreground, shift, axis=1),
                np.roll(alpha, shift, axis=1)[..., None]) for shift in (-1, 1)]
    expected = np.mean([f+b*(1-a) for b, f, a in samples], axis=0)
    independent = np.mean([f for _, f, _ in samples], axis=0)+np.mean([b for b, _, _ in samples], axis=0)*(1-np.mean([a for _, _, a in samples], axis=0))
    np.testing.assert_array_equal(actual[:, 2:-2], expected[:, 2:-2])
    assert np.max(np.abs(expected[:, 2:-2]-independent[:, 2:-2])) > 10


def test_radiance_average_is_encoded_after_integration(aperture):
    # Half black/half white linear radiance encodes to sRGB 188, not 128.
    np.testing.assert_array_equal(aperture._display(np.full((1, 1, 3), .5, np.float32)),
                                  np.full((1, 1, 3), 188, np.uint8))


def test_boundary_band_uses_depth_transitions_in_native_pixels(aperture):
    labels = np.zeros((8, 12), np.uint8)
    labels[:, 6:] = 1
    expected = np.zeros_like(labels)
    expected[:, 4:8] = 255
    np.testing.assert_array_equal(aperture.boundary_mask(labels, radius=1), expected)


def test_boundary_metrics_keep_local_errors_separate(aperture):
    metrics = importlib.import_module('benchmark_focus_suite').metrics
    truth = np.zeros((8, 12, 3), np.uint8)
    image = truth.copy();image[:, :2] = 20
    mask = np.zeros((8, 12), np.uint8);mask[:, :2] = 255
    result = metrics(image, truth, mask)
    assert result['boundary_pixels'] == 16
    assert result['boundary_mae_8bit'] == 20 and result['boundary_mse_8bit'] == 400
    assert result['mae_8bit'] == pytest.approx(20/6)
    with pytest.raises(RuntimeError, match='Boundary'):
        metrics(image, truth, np.zeros_like(mask))
