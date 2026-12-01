"""Known local noise, complementary details, and real support boundaries."""
import cv2
import json
import numpy as np
import pytest

from photorecipelab.focus_local_noise import local_noise_fields
from photorecipelab.focus_photometry import _MappedFrame
from photorecipelab.quality_fusion import focus_fusion
from photorecipelab.task_control import WorkflowCancelled, task_context


def texture(shape=(192, 288), size=2):
    y, x = np.indices(shape)
    return np.repeat(np.where((x//size+y//size) % 2, 60, 190)[..., None], 3, axis=2).astype(np.uint8)


def regional_image(seed=5901, shape=(192, 288), size=1):
    sharp = texture(shape, size)
    sigma = np.full(sharp.shape, 2.)
    sigma[:, shape[1]//2:] = 20
    return np.uint8(np.clip(sharp.astype(float)+np.random.default_rng(seed).normal(0, 1, sharp.shape)*sigma+.5, 0, 255))


def complementary(side='right', reverse=False, seed=5901):
    truth = texture()
    blurred = cv2.GaussianBlur(truth, (0, 0), 2)
    images = [blurred.copy(), blurred.copy()]
    images[0][:, :187], images[1][:, 101:] = truth[:, :187], truth[:, 101:]
    sigma = np.full(truth.shape, 2.)
    sigma[:, :144] = 20 if side == 'left' else 2
    sigma[:, 144:] = 20 if side == 'right' else 2
    rng = np.random.default_rng(seed)
    images = [np.uint8(np.clip(image.astype(float)+rng.normal(0, 1, image.shape)*sigma+.5, 0, 255)) for image in images]
    if reverse:
        images.reverse()
    return truth, images


@pytest.mark.parametrize('side', ['left', 'right'])
@pytest.mark.parametrize('reverse', [False, True])
@pytest.mark.parametrize('seed', [682, 5901])
def test_regional_noise_keeps_complementary_clear_periodic_regions(side, reverse, seed):
    truth, images = complementary(side, reverse, seed)
    originals = [image.copy() for image in images]
    for image in images:
        image.setflags(write=False)
    output, source, _, report = focus_fusion(images, source_indices=True)
    assert np.abs(output.astype(float)-truth).mean() < 10
    assert np.mean(source[20:-20, 20:70] == int(reverse)) > .98
    assert np.mean(source[20:-20, 220:270] == 1-int(reverse)) > .98
    assert report['local_noise_estimation']['regional_variation_bgr'] == [True]*3
    for before, after in zip(originals, images):
        np.testing.assert_array_equal(before, after)


def test_local_full_difference_variance_retains_conservative_noise_scale():
    image = regional_image()
    fields, report = local_noise_fields([image], [None], [np.full(3, .2, np.float32)])
    assert fields[0] is not None
    sigma = np.sqrt(fields[0][:, :2])*255
    # The full difference variance bounds a single image; it deliberately
    # retains sqrt(2) times the independent per-pixel sigma, not sigma itself.
    assert np.all((sigma > 2.3) & (sigma < 3.4))
    assert report['regional_variation_bgr'] == [True]*3


@pytest.mark.parametrize('kind', ['white', 'rows', 'colour_only'])
def test_stationary_or_row_noise_does_not_invent_regional_variation(kind):
    image = texture(size=1).astype(float)
    sigma = np.full(image.shape, 12.)
    if kind == 'rows':
        sigma[:] = 2
        sigma[::4] = 20
    elif kind == 'colour_only':
        sigma[:] = [2, 8, 20]
    image = np.uint8(np.clip(image+np.random.default_rng(927).normal(0, 1, image.shape)*sigma+.5, 0, 255))
    fields, report = local_noise_fields([image], [None], [np.full(3, .2, np.float32)])
    assert fields == [None]
    assert not any(report['regional_variation_bgr'])


def test_noise_model_does_not_mix_colour_channels():
    image = regional_image()
    image[..., 1] = texture(size=1)[..., 1]
    image[..., 2] = 125
    fields, report = local_noise_fields([image], [None], [np.full(3, .2, np.float32)])
    assert fields[0] is not None
    assert report['regional_variation_bgr'] == [True, False, False]
    np.testing.assert_array_equal(fields[0][..., 1:], np.full((4, 4, 2), .2, np.float32))


def test_unknown_stencil_values_cannot_change_the_local_model():
    image = regional_image(shape=(256, 384))
    mask = np.full(image.shape[:2], 255, np.uint8)
    mask[24:64, 90:111] = 0
    mask[:, -12:] = 0
    changed = image.copy()
    image[mask == 0] = 0
    changed[mask == 0] = 255
    a = local_noise_fields([image], [mask], [np.full(3, .2, np.float32)])
    b = local_noise_fields([changed], [mask], [np.full(3, .2, np.float32)])
    np.testing.assert_array_equal(a[0][0], b[0][0])
    assert a[1] == b[1]


def test_frame_without_native_support_keeps_its_own_floor():
    image = regional_image()
    fields, report = local_noise_fields([image, image], [None, np.zeros(image.shape[:2], np.uint8)],
                                      [np.full(3, .2, np.float32)]*2)
    assert fields[0] is not None and fields[1] is None
    assert report['frames'][1]['tested_cells_bgr'] == [0]*3


def test_mapped_frame_uses_exact_lut_pixels_for_local_measurements():
    image = regional_image()
    lookup = np.uint8(np.arange(256)*.9+.5)
    estimates = [np.full(3, .2, np.float32)]
    a = local_noise_fields([_MappedFrame(image, lookup)], [None], estimates)
    b = local_noise_fields([cv2.LUT(image, lookup)], [None], estimates)
    np.testing.assert_array_equal(a[0][0], b[0][0])
    assert a[1] == b[1]


@pytest.mark.parametrize('shape', [(2, 3), (31, 47), (84, 84)])
def test_insufficient_native_samples_keep_global_floor(shape):
    fields, report = local_noise_fields([texture(shape)], [None], [np.full(3, .2, np.float32)])
    assert fields == [None]
    assert report['frames'][0]['tested_cells_bgr'] == [0]*3


def test_sampling_stays_bounded_for_high_resolution_lazy_frames():
    class LazyFrame:
        shape = (4000, 6000, 3)
        samples = 0

        def __getitem__(self, key):
            y, x = key
            values = np.where((y+x) % 2, 60, 190)
            assert values.size <= 16384
            self.samples += values.size
            return np.repeat(values[..., None], 3, axis=2).astype(np.uint8)

    image = LazyFrame()
    fields, _ = local_noise_fields([image], [None], [np.full(3, .2, np.float32)])
    assert fields == [None]
    assert image.samples <= 5*9*16384


def test_local_measurements_are_cancellable():
    def cancel(message):
        if message == '核对分区重复细节与噪声差异':
            raise WorkflowCancelled()

    with task_context(cancel), pytest.raises(WorkflowCancelled):
        local_noise_fields([regional_image()], [None], [np.full(3, .2, np.float32)])


@pytest.mark.parametrize('manual', [False, True])
def test_local_model_candidate_is_confirmed_without_remeasurement(tmp_path, monkeypatch, manual):
    from photorecipelab.operations import run_workflow
    from photorecipelab.focus_review import export_confirmed
    _, images = complementary()
    paths = []
    for index, image in enumerate(images):
        path = tmp_path/f'{index}.png'
        assert cv2.imwrite(str(path), image)
        paths.append(path)
    folder = tmp_path/'preview'
    result = run_workflow('focus', paths, folder, max_edge=0, auto_align=False, auto_crop=False,
                          parameters={'focus_stage': 'preview'})
    report = json.loads((folder/'focus_report.json').read_text())
    assert any(any(frame['capped_cells_bgr']) for frame in report['local_noise_estimation']['frames'])
    for path in paths:
        path.unlink()

    def forbidden(*args, **kwargs):
        raise AssertionError('Confirmation must use the frozen candidate and sources')

    for module, name in [('operations', 'read_image'), ('operations', '_load_all'),
                         ('quality_fusion', 'focus_fusion'), ('focus_noise', 'refine_noise'),
                         ('focus_local_noise', 'local_noise_fields'), ('focus_photometry', 'match_brightness')]:
        monkeypatch.setattr(f'photorecipelab.{module}.{name}', forbidden)
    dest = tmp_path/'confirmed'
    patches = [{'frame': 0, 'rect': [20, 30, 40, 33]}] if manual else None
    export_confirmed(folder, result['focus_preparation'], dest, 'parent', patches)
    if not manual:
        assert (dest/'focus_stack.png').read_bytes() == (folder/'focus_candidate.png').read_bytes()
    else:
        output = cv2.imread(str(dest/'focus_stack.png'))
        candidate = cv2.imread(str(folder/'focus_candidate.png'))
        source = cv2.imread(str(folder/'focus_frames/0000.png'))
        selected = np.zeros(output.shape[:2], bool)
        selected[30:63, 20:60] = True
        np.testing.assert_array_equal(output[selected], source[selected])
        np.testing.assert_array_equal(output[~selected], candidate[~selected])
