"""Pure scalar/vector functions for temporal compositing, no image I/O.

The sRGB transfer function approximates light-linear compositing for already
processed 8-bit SDR photos. It is not calibrated sensor radiance processing.
"""
from __future__ import annotations

import numpy as np


def srgb_to_linear(values: np.ndarray) -> np.ndarray:
    v = np.clip(values.astype(np.float32) / 255., 0., 1.)
    return np.where(v <= .04045, v / 12.92, ((v + .055) / 1.055) ** 2.4)


def linear_to_srgb(values: np.ndarray) -> np.ndarray:
    v = np.clip(values.astype(np.float32), 0., 1.)
    return np.where(v <= .0031308, v * 12.92, 1.055 * np.power(v, 1 / 2.4) - .055) * 255.


def ease_weights(t: np.ndarray, mode: str = 'smooth') -> np.ndarray:
    if mode not in {'smooth', 'linear'}:
        raise ValueError('未知的时间插值模式')
    t = np.clip(np.asarray(t, dtype=np.float32), 0., 1.)
    return t * t * (3 - 2 * t) if mode == 'smooth' else t
