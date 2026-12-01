"""sRGB-linear relative metering and bounded 8-bit exposure correction.

Uses the standard sRGB transfer function (W3C CSS Color 4), via scene_core.
These are processed SDR photos, not calibrated RAW sensor radiance.
"""
from __future__ import annotations
import math
import cv2
import numpy as np
from .scene_core import srgb_to_linear, linear_to_srgb
from .task_control import checkpoint

CENTRAL_REGION = (.2, .2, .8, .8)
_DECODE = srgb_to_linear(np.arange(256, dtype=np.uint8))


def metering_rect(shape, region=CENTRAL_REGION):
    left, top, right, bottom = region
    if (not np.isfinite(region).all() or
            not 0 <= left < right <= 1 or not 0 <= top < bottom <= 1):
        raise ValueError('测光区域的左/上边界必须小于右/下边界，且在 0–1 内')
    h, w = shape[:2]
    if tuple(region) == CENTRAL_REGION:
        x1, x2 = int(w//2-w*.3), int(w//2+w*.3)
        y1, y2 = int(h//2-h*.3), int(h//2+h*.3)
    else:
        x1, y1, x2, y2 = int(left*w), int(top*h), int(right*w), int(bottom*h)
    if min(x2-x1, y2-y1) < 8:
        raise ValueError('测光区域每边至少需要 8 像素')
    return [x1, y1, x2-x1, y2-y1]


def measure_luminance(image, *, colour_space='linear', region=CENTRAL_REGION):
    from .temporal_quality import _verify_frame
    _verify_frame(image)
    if colour_space not in {'linear', 'srgb'}:
        raise ValueError('去闪烁曝光空间无效')
    x, y, w, h = metering_rect(image.shape, region)
    checkpoint('测量去闪烁参考区域')
    stride = max(2, math.ceil(math.sqrt(w*h/262144))) if colour_space == 'linear' else 2
    sample = image[y:y+h:stride, x:x+w:stride]
    if colour_space == 'linear':
        values = _DECODE[sample] @ np.float32([.0722, .7152, .2126])
        good = (values > _DECODE[8]) & (sample.max(axis=2) < 247)
        floor = float(_DECODE[1])
    else:
        values = cv2.cvtColor(sample, cv2.COLOR_BGR2GRAY)
        good = (values > 8) & (values < 247)
        floor = 1.
    reliable = int(good.sum()) >= max(4, .08*good.size)
    selected = values[good] if reliable else values.ravel()
    level = float(np.median(selected))
    return float(np.log2(max(floor, level))), {
        'rect': [x, y, w, h], 'sample_stride': stride, 'sample_pixels': int(good.size),
        'usable_fraction': float(good.mean()), 'reliable': bool(reliable),
        'median_luminance': level,
    }


def exposure_lut(ev, colour_space='linear'):
    if colour_space not in {'linear', 'srgb'} or not np.isfinite(ev) or abs(ev) > 1:
        raise ValueError('去闪烁补偿必须在 ±1 档内，曝光空间必须有效')
    codes = np.arange(256, dtype=np.float32)
    mapped = (linear_to_srgb(_DECODE * (2.**float(ev))) if colour_space == 'linear'
              else codes * (2.**float(ev)))
    return np.uint8(np.clip(mapped+.5, 0, 255))


def correct_exposure(image, ev, *, colour_space='linear'):
    lut = exposure_lut(ev, colour_space)
    return image if ev == 0 else cv2.LUT(image, lut)


def correction_preview(indices, frames, ev, *, region, colour_space):
    """Before/after checks; resize only after actual full-size correction."""
    rows = []
    for index, image in zip(indices, frames):
        checkpoint('生成去闪烁检查预览')
        corrected = correct_exposure(image, ev[index], colour_space=colour_space)
        panels = []
        for label, frame in [('before', image), ('after', corrected)]:
            h, w = frame.shape[:2]; scale = min(440/w, 240/h, 1.)
            small = cv2.resize(frame, (max(1, round(w*scale)), max(1, round(h*scale))), interpolation=cv2.INTER_AREA)
            x, y, cw, ch = metering_rect(frame.shape, region)
            cv2.rectangle(small, (round(x*scale), round(y*scale)),
                          (round((x+cw-1)*scale), round((y+ch-1)*scale)), (70, 240, 70), 1)
            panel = np.full((280, 460, 3), 24, np.uint8)
            panel[35:35+small.shape[0], 10:10+small.shape[1]] = small
            unit = 'EV' if colour_space == 'linear' else 'log2 code'
            cv2.putText(panel, f'{index}: {label} / {ev[index]:+.3f} {unit}',
                        (10, 23), cv2.FONT_HERSHEY_SIMPLEX, .48, (230, 230, 230), 1, cv2.LINE_AA)
            panels.append(panel)
        rows.append(np.hstack(panels))
    return np.vstack(rows)
