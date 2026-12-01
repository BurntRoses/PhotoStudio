"""Smooth shading must not hide motion of small photographic details."""
import cv2
import numpy as np
import pytest

from photorecipelab import registration_identity as identity
from photorecipelab.advanced import _align_pair, _norm_correlation
from photorecipelab.task_control import WorkflowCancelled, task_context


def scene(seed=711, contrast=8, shape=(512, 768)):
    h, w = shape
    y, x = np.indices(shape)
    base = (70+110*x/w+20*np.sin(y/130)).astype(np.float32)
    base += cv2.GaussianBlur(np.random.default_rng(seed).normal(0, contrast, shape).astype(np.float32),
                             (0, 0), 1)
    image = np.repeat(np.uint8(np.clip(base+.5, 0, 255))[..., None], 3, axis=2)
    for index in range(15):
        x, y = w//2-84+index % 5*15, h//2-76+index//5*20
        cv2.line(image, (x, y), (x+8, y+10), (50, 110, 155), 1)
    return image


def transform(kind, shape):
    h, w = shape[:2]
    matrix = np.eye(2, 3, dtype=np.float32)
    if kind == 'integer':
        matrix[:, 2] = [2, 1]
    elif kind == 'subpixel':
        matrix[:, 2] = [.5, .4]
    elif kind == 'rotation':
        matrix = cv2.getRotationMatrix2D((w/2, h/2), .12, 1)
    elif kind == 'scale':
        matrix = cv2.getRotationMatrix2D((w/2, h/2), 0, 1.003)
    elif kind == 'skew':
        matrix[0, 1] = .002
        matrix[0, 2] = -.002*h/2
    return matrix


@pytest.mark.parametrize('seed', [711, 1563, 7199])
@pytest.mark.parametrize('contrast', [4, 8, 16])
@pytest.mark.parametrize('kind', ['integer', 'subpixel', 'rotation', 'scale', 'skew'])
def test_high_luminance_correlation_requires_measured_geometry(seed, contrast, kind):
    reference = scene(seed, contrast)
    matrix = transform(kind, reference.shape)
    current = cv2.warpAffine(reference, matrix, reference.shape[1::-1], borderMode=cv2.BORDER_REFLECT_101)
    before = _norm_correlation(reference, current, np.full(reference.shape[:2], 255, np.uint8))
    output, valid, report = _align_pair(reference, current, 'auto')
    assert report['method'] != 'identity'
    actual = np.vstack([report['transform'], [0, 0, 1]])
    if not report['transform_inverse']:
        actual = np.linalg.inv(actual)
    points = np.float64([[30, 30], [384, 30], [737, 30], [30, 256], [384, 256],
                        [737, 256], [30, 481], [384, 481], [737, 481]])
    errors = np.linalg.norm(points@(actual[:2, :2]-matrix[:2, :2]).T+actual[:2, 2]-matrix[:2, 2], axis=1)
    # Mean point error measures geometry independently of luminance or the
    # unavoidable second interpolation in rotated/subpixel test observations.
    assert errors.mean() < .25 and errors.max() < .5
    if kind != 'integer' or contrast < 16:
        assert before >= .995, 'control must expose the former bypass'
    if kind == 'integer':
        region = np.s_[170:255, 290:380]
        assert np.abs(output[region].astype(float)-reference[region]).mean() < .25*np.abs(
            current[region].astype(float)-reference[region]).mean()
    assert np.all((valid == 0) | (valid == 255))


@pytest.mark.parametrize('gain,offset', [(1.12, 3), (2.1, 0)])
def test_aligned_photometric_change_keeps_exact_source_bytes(gain, offset):
    reference = scene()
    current = np.uint8(np.clip(reference.astype(float)*gain+offset+.5, 0, 255))
    output, valid, report = _align_pair(reference, current, 'auto')
    assert report['method'] == 'identity' and report['identity_displacement_px'] <= .15
    np.testing.assert_array_equal(output, current)
    assert np.all(valid == 255)


def test_exact_source_bypasses_fit_without_resampling(monkeypatch):
    reference = scene()
    def forbidden(*args):
        raise AssertionError('exact bytes need no geometry fit')
    monkeypatch.setattr(identity, 'estimate', forbidden)
    source = reference.copy()
    source.setflags(write=False)
    output, valid, report = _align_pair(reference, source, 'auto')
    assert report['method'] == 'identity' and np.all(valid == 255)
    np.testing.assert_array_equal(output, source)
    output[:] = 0
    np.testing.assert_array_equal(source, reference)


def test_clipped_random_bracket_keeps_source_bytes_and_full_support():
    reference = np.random.default_rng(123).integers(15, 240, (210, 260, 3), dtype=np.uint8)
    current = np.uint8(np.clip(reference.astype(float)*1.8, 0, 255))
    # Scattered clipped pixels leave too few complete analysis footprints;
    # the independently estimated RANSAC pose must still avoid a false crop.
    with pytest.raises(ValueError, match='共同细节不足'):
        identity.estimate(reference, current)
    output, valid, report = _align_pair(reference, current, 'auto')
    assert report['method'] == 'identity' and report['inliers'] >= 30
    assert report['identity_displacement_px'] <= .15
    np.testing.assert_array_equal(output, current)
    assert np.all(valid == 255)


def test_native_corner_units_cover_large_odd_analysis_dimensions():
    reference = scene(815, 12, (1201, 1703))
    matrix = np.float32([[1, 0, 1.7], [0, 1, -.9]])
    current = cv2.warpAffine(reference, matrix, reference.shape[1::-1], borderMode=cv2.BORDER_REFLECT_101)
    actual, report = identity.estimate(reference[:, ::-1], current[:, ::-1])
    assert max(report['analysis_size']) == 1100
    assert np.linalg.norm(actual[:, 2]-[-1.7, -.9]) < .15
    assert report['identity_displacement_px'] > 1.5


@pytest.mark.parametrize('shape', [(1201, 4001), (1601, 6001)])
def test_strong_analysis_reduction_preserves_small_native_motion(shape):
    reference = scene(815, 12, shape)
    matrix = np.float32([[1, 0, 1.7], [0, 1, -.9]])
    current = cv2.warpAffine(reference, matrix, reference.shape[1::-1], borderMode=cv2.BORDER_REFLECT_101)
    actual, report = identity.estimate(reference, current)
    h, w = shape
    points = np.float64([(x, y) for y in (30, h/2, h-31) for x in (30, w/2, w-31)])
    errors = np.linalg.norm(points@(actual[:, :2]-matrix[:, :2]).T+actual[:, 2]-matrix[:, 2], axis=1)
    assert errors.mean() < .25 and errors.max() < .5
    assert max(report['analysis_size']) == 1100


@pytest.mark.parametrize('matrix', [np.float32([[-1, 0, 0], [0, 1, 0]]),
    np.float32([[1.2, 0, 0], [0, 1, 0]]), np.float32([[1, 0, 400], [0, 1, 0]]),
    np.full((2, 3), np.nan, np.float32)])
def test_unphysical_or_nonfinite_fit_is_rejected(monkeypatch, matrix):
    monkeypatch.setattr(cv2, 'findTransformECC', lambda *args, **kwargs: (1., matrix))
    reference = scene()
    with pytest.raises(ValueError):
        identity.estimate(reference, reference)


def test_cancel_before_native_fit(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError('cancel before expensive native work')
    monkeypatch.setattr(cv2, 'findTransformECC', forbidden)
    def cancel(message):
        if message == '核验高相似度照片的实际位移':
            raise WorkflowCancelled()
    reference = scene()
    with task_context(cancel), pytest.raises(WorkflowCancelled):
        identity.estimate(reference, reference)


def test_corner_check_accounts_for_rotation_and_scale_at_native_edges():
    matrix = np.float64([[1.0001, 0, 0], [0, 1, 0]])
    assert identity.corner_displacement(matrix, (4000, 6000)) > .59
    assert identity.corner_displacement(matrix, (100, 100)) < .01


def test_complementary_focus_alignment_improves_known_all_focus_truth(tmp_path):
    from photorecipelab.operations import _load_all_uncached
    from photorecipelab.quality_fusion import focus_fusion
    truth = scene(2029)
    blur = cv2.GaussianBlur(truth, (0, 0), 2)
    first, second = blur.copy(), blur.copy()
    first[:, :384] = truth[:, :384]
    second[:, 384:] = truth[:, 384:]
    second = cv2.warpAffine(second, np.float32([[1, 0, 2], [0, 1, 1]]),
                            truth.shape[1::-1], borderMode=cv2.BORDER_REFLECT_101)
    paths = [tmp_path/'near.png', tmp_path/'far.png']
    for path, image in zip(paths, [first, second]):
        assert cv2.imwrite(str(path), image)
    images, geometry, masks = _load_all_uncached(paths, 768, 'auto', False, reference_index=0, with_masks=True)
    output = focus_fusion(images, reference_index=0, valid_masks=masks)[0]
    unchanged = focus_fusion([first, second], reference_index=0)[0]
    region = np.s_[20:-20, 20:-20]
    error = lambda image: np.abs(image[region].astype(float)-truth[region]).mean()
    assert geometry['registration'][1]['method'] == 'detail_ecc'
    assert error(output) < .01 and error(output) < .05*error(unchanged)


@pytest.mark.parametrize('shape', [(512, 768), (901, 1600)])
def test_resized_similarity_excludes_the_complete_missing_footprint(shape):
    rng = np.random.default_rng(912)
    reference = cv2.GaussianBlur(rng.integers(20, 230, (*shape, 3), dtype=np.uint8), (0, 0), 1)
    valid = np.full(shape, 255, np.uint8)
    valid[:3] = 0
    valid[:, -11:] = 0
    current = reference.copy()
    current[valid == 0] = 0
    score = _norm_correlation(reference, current, valid)
    assert score > .99999
    current[valid == 0] = rng.integers(0, 256, (np.count_nonzero(valid == 0), 3), dtype=np.uint8)
    assert abs(_norm_correlation(reference, current, valid)-score) < 1e-6


def test_geometry_cache_fingerprints_identity_estimator(tmp_path, monkeypatch):
    from pathlib import Path
    from photorecipelab.geometry_cache import _key
    path = tmp_path/'source.png'
    assert cv2.imwrite(str(path), scene())
    first = _key([path], 768, 'auto', False, True)
    read = Path.read_bytes
    def changed(source):
        data = read(source)
        return data+b'\n# new geometric evidence\n' if source.name == 'registration_identity.py' else data
    monkeypatch.setattr(Path, 'read_bytes', changed)
    assert _key([path], 768, 'auto', False, True) != first
