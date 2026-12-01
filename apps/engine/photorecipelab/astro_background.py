"""Independent linear-RGB background estimation, before display stretching.

Only additive backgrounds are modelled. This is not white balance, photometric
colour calibration, flat-field correction, or an astronomical object detector.
"""
from __future__ import annotations

import cv2
import numpy as np

from .task_control import checkpoint
from .image_io import imwrite

LUMA = np.float32([.2126, .7152, .0722])


def region_rect(region, width, height):
    """Validate fractional selection before calibration or after decoding."""
    if (not isinstance(region, (list, tuple)) or len(region) != 4 or
            any(isinstance(v, bool) or not isinstance(v, (int, float)) or not np.isfinite(v) for v in region)):
        raise ValueError('请选择有效的背景左、上、右、下边界')
    left, top, right, bottom = region
    if not (0 <= left < right <= 1 and 0 <= top < bottom <= 1):
        raise ValueError('背景区域的左/上边界必须小于右/下边界')
    x, y, x2, y2 = round(left*width), round(top*height), round(right*width), round(bottom*height)
    if min(x2-x, y2-y) < 8:
        raise ValueError('背景区域至少需要 8×8 像素，请扩大选择范围')
    return [x, y, x2-x, y2-y]


def process_background(rgb, parameters, dest, prefix, *, default='off'):
    """Shared processing/output adapter for stacking and re-rendering a FITS."""
    from pathlib import Path
    mode = parameters.get('background_mode', default)
    region = [parameters.get('background_'+k, v) for k, v in
              [('left', 0.), ('top', 0.), ('right', .2), ('bottom', .2)]]
    corrected, report = neutralize_background(rgb, mode=mode, region=region)
    outputs = []
    if mode != 'off':
        dest = Path(dest)
        overlay = prefix+'_background_samples.png'
        if not imwrite(dest/overlay, background_preview(rgb, report)):
            raise ValueError('无法写入背景采样预览')
        outputs.append(overlay)
    return corrected, report, outputs


def _patch(rgb, rect):
    x, y, w, h = rect
    # Sample original pixels, never resize noise before measuring medians.
    stride = max(1, int(np.ceil(np.sqrt(w*h/262144))))
    pixels = rgb[y:y+h:stride, x:x+w:stride].reshape(-1, 3)
    usable = np.any(pixels != 0, axis=1)  # Registration's exact-zero padding.
    if usable.mean() < .9 or usable.sum() < 9:
        return None
    pixels = pixels[usable]
    median = np.median(pixels, axis=0)
    lum = pixels @ LUMA
    return median, float(np.median(np.abs(lum-np.median(lum))))


def _grid(rgb):
    h, w = rgb.shape[:2]
    side = max(3, min(25, min(h, w)//12))
    samples = []
    if min(h, w) < 16:
        return samples
    margin = max(side//2+1, int(min(h, w)*.06))
    xs = np.linspace(margin, w-1-margin, min(16, max(2, w//side)))
    ys = np.linspace(margin, h-1-margin, min(16, max(2, h//side)))
    for y in ys:
        checkpoint('检查线性背景采样')
        for x in xs:
            rect = [int(round(x))-side//2, int(round(y))-side//2, side, side]
            measured = _patch(rgb, rect)
            if measured is not None:
                median, structure = measured
                samples.append({'rect': rect, 'rgb': median.tolist(), 'structure': structure,
                                'position': [float(2*x/max(w-1, 1)-1), float(2*y/max(h-1, 1)-1)]})
    return samples


def neutralize_background(rgb: np.ndarray, *, mode: str = 'auto', region=None):
    """Return corrected float RGB and an inspectable sampling/model report.

    A neutral common pedestal preserves the model's central luminance. Negative
    values remain in the corrected linear result; only rendering clips them.
    Pixel-to-pixel source flux differences survive constant neutralization.
    Automatic samples are proposals, and may include real extended nebulosity.
    """
    if (rgb.ndim != 3 or rgb.shape[2] != 3 or not rgb.size or
            not np.issubdtype(rgb.dtype, np.floating) or not np.isfinite(rgb).all()):
        raise ValueError('背景处理中需要有效的线性浮点 RGB 图像')
    if mode not in {'off', 'auto', 'region', 'gradient'}:
        raise ValueError('背景处理模式无效')
    report = {'algorithm': 'linear-additive-background-v1', 'requested_mode': mode,
              'applied': False, 'samples': [], 'working_space': 'source linear RGB',
              'limitations': 'Assumes selected sky is neutral; not photometric colour calibration. Extended nebulosity and correlated gradients require sample review.'}
    if mode == 'off':
        return rgb, report
    h, w = rgb.shape[:2]
    if mode == 'region':
        rect = region_rect(region, w, h)
        measured = _patch(rgb, rect)
        if measured is None:
            raise ValueError('背景区域包含过多无效黑边，请先裁切或另选背景')
        background, structure = measured
        samples = [{'rect': rect, 'rgb': background.tolist(), 'structure': structure, 'selected': True}]
        chosen = np.ones(1, bool)
        model = np.zeros((3, 3), np.float64)
        model[0] = background
        report['region'] = list(region)
    else:
        samples = _grid(rgb)
        if len(samples) < 8:
            report['reason'] = '可用背景样本不足，保留原图；请先裁切有效星野或选择背景区域'
            return rgb, report
        values = np.asarray([s['rgb'] for s in samples], np.float64)
        structure = np.asarray([s['structure'] for s in samples])
        location = np.median(structure)
        scatter = 1.4826*np.median(np.abs(structure-location))
        eligible = structure <= location+2.5*max(scatter, 1e-12)
        lum = values @ LUMA
        chosen = eligible & (lum <= np.quantile(lum[eligible], .35))
        model = np.zeros((3, 3), np.float64)
        model[0] = np.median(values[chosen], axis=0)
        if mode == 'gradient':
            middle = np.median(lum[eligible])
            deviation = 1.4826*np.median(np.abs(lum[eligible]-middle))
            active = eligible & (lum <= middle+1.5*max(deviation, 1e-12))
            points = np.asarray([s['position'] for s in samples])
            design = np.column_stack([np.ones(len(samples)), points])
            fitted = False
            for _ in range(6):
                checkpoint('拟合一阶线性背景')
                if (active.sum() < 12 or np.any(np.ptp(points[active], axis=0) < 1.) or
                        np.linalg.cond(design[active]) > 20):
                    break
                fit = np.linalg.lstsq(design[active], values[active], rcond=None)[0]
                residual = values-design @ fit
                center = np.median(residual[active], axis=0)
                sigma = np.maximum(1.4826*np.median(np.abs(residual[active]-center), axis=0), 1e-10)
                keep = eligible & np.all((residual-center >= -3*sigma) & (residual-center <= 2*sigma), axis=1)
                model, chosen, fitted = fit, active.copy(), True
                if np.array_equal(active, keep):
                    break
                active = keep
            if not fitted:
                report['fallback'] = '一阶拟合覆盖不足，改为常量背景中和'
            else:
                report['model'] = 'plane'
        for sample, selected in zip(samples, chosen):
            sample['selected'] = bool(selected)
    report.setdefault('model', 'constant')
    target = float(model[0] @ LUMA)
    corrected = rgb.astype(np.float32, copy=True)
    # Bounded stripe scratch; no additional full RGB background image.
    x = np.linspace(-1, 1, w, dtype=np.float32)
    for start in range(0, h, 128):
        checkpoint('在线性光中修正背景')
        stop = min(h, start+128)
        y = (2*np.arange(start, stop, dtype=np.float32)/max(h-1, 1)-1)[:, None, None]
        background = (model[0].astype(np.float32) + x[None, :, None]*model[1].astype(np.float32)
                      + y*model[2].astype(np.float32))
        corrected[start:stop] -= background-np.float32(target)
        padding = ~np.any(rgb[start:stop] != 0, axis=2)
        corrected[start:stop][padding] = 0
    report.update(applied=True, samples=samples, selected_samples=int(chosen.sum()),
                  coefficients_rgb=model.tolist(), coordinate_system='constant + x*(-1..1) + y*(-1..1)',
                  target_pedestal=target, review_required=mode != 'region',
                  negative_channel_fraction=float((corrected < 0).mean()),
                  source_colour_calibrated=False)
    return corrected, report


def background_preview(rgb: np.ndarray, report: dict) -> np.ndarray:
    """Bounded 8-bit BGR sampling overlay; green chosen, orange rejected."""
    h, w = rgb.shape[:2]
    scale = min(1., 1200/max(h, w))
    small = cv2.resize(rgb, (max(1, round(w*scale)), max(1, round(h*scale))), interpolation=cv2.INTER_AREA)
    small = np.maximum(small, 0)
    lum = small @ LUMA
    white = max(float(np.quantile(lum, .998)), 1e-7)
    gain = np.arcsinh(lum/white*12)/np.arcsinh(12)/np.maximum(lum, 1e-12)
    from .editing import linear_to_srgb
    display = np.uint8(np.clip(linear_to_srgb(small*gain[..., None])*255+.5, 0, 255))[..., ::-1].copy()
    for sample in report['samples']:
        x, y, rw, rh = sample['rect']
        cv2.rectangle(display, (round(x*scale), round(y*scale)),
                      (round((x+rw)*scale), round((y+rh)*scale)),
                      (70, 230, 80) if sample.get('selected') else (30, 150, 245), 1)
    return display
