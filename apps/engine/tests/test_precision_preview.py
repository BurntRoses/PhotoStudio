"""Exhaustive preview transfer regression and independent color reference."""
import numpy as np

from photorecipelab.precision import _linear_to_srgb8


def test_preview_matches_srgb_reference_for_all_uint16_code_values():
    values = np.arange(65536, dtype=np.uint16)
    actual = _linear_to_srgb8(values)
    assert actual.dtype == np.uint8
    assert actual[0] == 0 and actual[-1] == 255
    assert np.all(np.diff(actual.astype(np.int16)) >= 0)
    # Double-precision IEC sRGB reference bounds quantization to half a code.
    # SIMD/libm float32 power can fall on either side of a rounding boundary;
    # a platform-specific byte hash is not a portable color accuracy criterion.
    linear = values.astype(np.float64) / 65535
    reference = np.where(linear <= 0.0031308, linear * 12.92,
                         1.055 * linear ** (1 / 2.4) - 0.055) * 255
    assert np.max(np.abs(actual - reference)) <= 0.5001


def test_preview_keeps_channel_order_and_noncontiguous_input():
    source = np.array([[[0, 65535, 32768], [65535, 0, 0]],
                       [[0, 65535, 0], [0, 0, 65535]]], dtype=np.uint16)
    original = source.copy()
    expected = np.array([[[0, 255, 188], [255, 0, 0]],
                         [[0, 255, 0], [0, 0, 255]]], dtype=np.uint8)
    np.testing.assert_array_equal(_linear_to_srgb8(source[:, ::-1]), expected[:, ::-1])
    np.testing.assert_array_equal(source, original)
