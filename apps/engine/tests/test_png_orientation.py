"""Native PNG16 pixels must share the orientation used by previews and crops."""
import hashlib
import json
import struct
import zlib

import cv2
import numpy as np
from PIL import Image, ImageOps
import pytest
import tifffile

from photorecipelab.editing import read_working, srgb_to_linear, develop


def oriented_png(path, pixels, orientation):
    native = pixels[..., ::-1] if pixels.ndim == 3 else pixels
    encoded = cv2.imencode('.png', native)[1].tobytes()
    exif = Image.Exif()
    exif[274] = orientation
    payload = exif.tobytes()[6:]  # PNG eXIf stores TIFF bytes without Exif\0\0.
    chunk = b'eXIf' + payload
    path.write_bytes(encoded[:33] + struct.pack('>I', len(payload)) + chunk
                     + struct.pack('>I', zlib.crc32(chunk)) + encoded[33:])


def oriented_pixels(pixels, orientation):
    # Independent Pillow transpose of integer location IDs; no RGB quantizing.
    locations = Image.fromarray(np.arange(17 * 23, dtype=np.int32).reshape(17, 23))
    locations.getexif()[274] = orientation
    indices = np.asarray(ImageOps.exif_transpose(locations))
    return pixels.reshape(-1, *pixels.shape[2:])[indices]


@pytest.mark.parametrize('orientation', range(1, 9))
@pytest.mark.parametrize('colour', [False, True])
def test_native_png16_orientation_preserves_channels_low_bits_and_source(tmp_path, orientation, colour):
    shape = (17, 23, 3) if colour else (17, 23)
    pixels = np.arange(np.prod(shape), dtype=np.uint16).reshape(shape) * 41 + 700
    path = tmp_path / '高位深旋转.png'
    oriented_png(path, pixels, orientation)
    before = path.read_bytes()
    expected = oriented_pixels(pixels, orientation)
    if not colour:
        expected = np.repeat(expected[..., None], 3, axis=2)
    actual, metadata = read_working(path)
    np.testing.assert_array_equal(actual, srgb_to_linear(expected.astype(np.float32) / 65535))
    assert metadata['source_bit_depth'] == 16 and actual.dtype == np.float32
    assert metadata['decoder'] == 'OpenCV uint16 + Pillow metadata'
    assert [metadata['width'], metadata['height']] == list(expected.shape[1::-1])
    assert np.unique(actual).size > 256
    assert path.read_bytes() == before
    # TIFF uses the same native orientation helper; preserve that decoder too.
    tiff = tmp_path / 'same.tiff'
    tifffile.imwrite(tiff, pixels, photometric='rgb' if colour else 'minisblack',
                     extratags=[(274, 'H', 1, orientation, False)])
    np.testing.assert_array_equal(read_working(tiff)[0], actual)


def test_orientation_precedes_linear_resize_and_identity_export(tmp_path):
    pixels = np.arange(17 * 23 * 3, dtype=np.uint16).reshape(17, 23, 3) * 41 + 700
    path = tmp_path / 'input.png'
    oriented_png(path, pixels, 6)
    expected = oriented_pixels(pixels, 6)
    actual, _ = read_working(path, 13)
    np.testing.assert_array_equal(actual, cv2.resize(srgb_to_linear(expected.astype(np.float32) / 65535),
                                  (10, 13), interpolation=cv2.INTER_AREA))
    develop(path, tmp_path / 'develop', edge=0)
    exported = tifffile.imread(tmp_path / 'develop/develop.tiff')
    assert exported.shape == expected.shape and exported.dtype == np.uint16
    assert np.max(np.abs(exported.astype(int) - expected.astype(int))) <= 4


def test_png16_orientation_reaches_super_resolution_and_display_decode_cache(tmp_path):
    from photorecipelab.decode_cache import cache_context
    from photorecipelab.operations import read_image
    from photorecipelab.resolution import super_resolve
    pixels = np.arange(17 * 23 * 3, dtype=np.uint16).reshape(17, 23, 3) * 41 + 700
    path = tmp_path / 'input.png'
    oriented_png(path, pixels, 6)
    expected = oriented_pixels(pixels, 6)
    cache = tmp_path / 'decoded'
    cache.mkdir()
    # Seed the wrong orientation produced by the previous decoder version.
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    old_key = hashlib.sha256(f'display-bgr8-2026-11-04-icc-cms-v4:.png:0:{digest}'.encode()).hexdigest()
    np.save(cache / (old_key + '.npy'), np.zeros(pixels.shape, np.uint8))
    with cache_context(cache):
        first, second = read_image(path, 0), read_image(path, 0)
    np.testing.assert_array_equal(first, second)
    np.testing.assert_allclose(first[..., ::-1], np.uint8(expected.astype(np.float32) / 65535 * 255 + .5), atol=1)
    super_resolve(path, tmp_path / 'sr', max_edge=0, strength=0, stage='preview')
    result = tifffile.imread(tmp_path / 'sr/super_resolution.tiff')
    enlarged = cv2.resize(expected.astype(np.float32) / 65535, (34, 46), interpolation=cv2.INTER_LANCZOS4)
    np.testing.assert_allclose(result.astype(np.float32) / 65535, np.clip(enlarged, 0, 1), atol=2/65535)


def test_edit_preview_ignores_previous_decoder_cache_and_reuses_oriented_result(tmp_path, monkeypatch):
    from photorecipelab.edit_preview import PreviewService
    from photorecipelab.decode_cache import CACHE_VERSION as PREVIOUS_WORKING_CACHE_VERSION
    from photorecipelab.editing import validate_recipe
    pixels = np.arange(17 * 23 * 3, dtype=np.uint16).reshape(17, 23, 3) * 41 + 700
    path = tmp_path / 'input.png'
    oriented_png(path, pixels, 6)
    recipe = validate_recipe()
    service = PreviewService(tmp_path / 'previews')
    stat = path.stat()
    old_key = hashlib.sha256(json.dumps([PREVIOUS_WORKING_CACHE_VERSION, str(path), stat.st_size, stat.st_mtime_ns,
                            recipe, 0, ''], sort_keys=True).encode()).hexdigest()
    previous = service.root / (old_key + '.jpg')
    Image.fromarray(np.zeros(pixels.shape, np.uint8)).save(previous)
    calls = []
    def direct(function, *args, timeout):
        calls.append(function)
        return function(*args)
    monkeypatch.setattr(service.worker, 'call', direct)
    try:
        preview = service.preview(path, recipe, 0)
        assert preview != previous
        with Image.open(preview) as image:
            assert image.size == (17, 23)
        assert service.preview(path, recipe, 0) == preview
        assert len(calls) == 1
    finally:
        service.close()


def test_filmstrip_preview_ignores_old_display_cache_and_reuses_oriented_result(tmp_path, monkeypatch):
    import importlib
    api = importlib.import_module('photorecipelab.app')
    pixels = np.arange(17 * 23 * 3, dtype=np.uint16).reshape(17, 23, 3) * 41 + 700
    path = tmp_path / 'input.png'
    oriented_png(path, pixels, 6)
    previews = tmp_path / 'filmstrip'
    previews.mkdir()
    previous = previews / '0-850-display-v1.jpg'
    Image.fromarray(np.zeros(pixels.shape, np.uint8)).save(previous)
    decode = api.read_image
    calls = []
    def measured(*args):
        calls.append(args)
        return decode(*args)
    monkeypatch.setattr(api, 'read_image', measured)
    response = api._preview_file(path, previews, '0', 850, False)
    assert response.path != previous
    with Image.open(response.path) as image:
        assert image.size == (17, 23)
    assert api._preview_file(path, previews, '0', 850, False).path == response.path
    assert len(calls) == 1
