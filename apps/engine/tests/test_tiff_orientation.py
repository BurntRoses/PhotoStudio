"""Pixel-exact high-bit TIFF orientation and channel regression tests."""
import numpy as np
from PIL import Image
import pytest
import tifffile

from photorecipelab.operations import WorkflowError
from photorecipelab.precision import read_linear16, precision_average


@pytest.mark.parametrize('orientation', range(1, 9))
@pytest.mark.parametrize('compression', [None, 'lzw', 'deflate'])
def test_tiff_orientation_preserves_every_channel(tmp_path, orientation, compression):
    # The uint8 oracle uses Pillow's independently implemented orientation map.
    from PIL import ImageOps
    rgb = np.arange(6 * 10 * 3, dtype=np.uint16).reshape(6, 10, 3) * 257
    source = tmp_path / 'source.tiff'
    tifffile.imwrite(source, rgb, photometric='rgb', compression=compression,
                     extratags=[(274, 'H', 1, orientation, False)])
    oracle = Image.fromarray((rgb // 257).astype(np.uint8))
    oracle.getexif()[274] = orientation
    expected = np.asarray(ImageOps.exif_transpose(oracle)).astype(np.uint16) * 257
    actual, metadata = read_linear16(source, assume_linear_tiff=True)
    assert actual.dtype == np.uint16
    np.testing.assert_array_equal(actual[..., ::-1], expected)
    assert metadata['source_orientation'] == orientation


def test_oriented_tiff_identity_export_keeps_low_bits(tmp_path):
    rgb = np.arange(9 * 13 * 3, dtype=np.uint16).reshape(9, 13, 3) + 700
    source = tmp_path / 'rotated.tiff'
    tifffile.imwrite(source, rgb, photometric='rgb', compression='lzw',
                     extratags=[(274, 'H', 1, 6, False)])
    precision_average([source, source], tmp_path / 'out', assume_linear_tiff=True)
    output = tifffile.imread(tmp_path / 'out' / 'linear_average_16bit.tiff')
    np.testing.assert_array_equal(output, np.rot90(rgb, -1))


def test_planar_tiff_is_normalized_to_bgr(tmp_path):
    rgb = np.arange(5 * 7 * 3, dtype=np.uint16).reshape(5, 7, 3) + 1000
    source = tmp_path / 'planar.tiff'
    tifffile.imwrite(source, np.moveaxis(rgb, -1, 0), photometric='rgb',
                     planarconfig='separate', compression='deflate')
    actual, _ = read_linear16(source, assume_linear_tiff=True)
    np.testing.assert_array_equal(actual[..., ::-1], rgb)


def test_truncated_tiff_reports_workflow_error(tmp_path):
    source = tmp_path / 'truncated.tiff'
    tifffile.imwrite(source, np.ones((20, 30, 3), dtype=np.uint16), photometric='rgb')
    source.write_bytes(source.read_bytes()[:-100])
    with pytest.raises(WorkflowError, match='无法读取 16 位 TIFF'):
        read_linear16(source, assume_linear_tiff=True)


@pytest.mark.parametrize('kind', ['gray', 'float', 'rgba', 'invalid_orientation'])
def test_invalid_precision_tiff_is_rejected(tmp_path, kind):
    source = tmp_path / 'invalid.tiff'
    shape = (5, 7) if kind == 'gray' else (5, 7, 4 if kind == 'rgba' else 3)
    pixels = np.ones(shape, np.float32 if kind == 'float' else np.uint16)
    options = {'photometric': 'minisblack' if kind == 'gray' else 'rgb'}
    if kind == 'invalid_orientation':
        options['extratags'] = [(274, 'H', 1, 9, False)]
    tifffile.imwrite(source, pixels, **options)
    with pytest.raises(WorkflowError):
        read_linear16(source, assume_linear_tiff=True)
