"""Conservative repeating-detail noise bounds in a small native-pixel grid.

Spatially varying noise cannot be represented by one frame-wide floor. Only
use local bounds when a repeating frame demonstrates regional variation; a
different frame may lack that evidence because its noisy region is defocused.
This remains an empirical display-code model, not camera noise calibration.
"""
import numpy as np

from .focus_noise import _samples
from .task_control import checkpoint


def _tiles(values, ny, nx):
    tail = values.shape[2:]
    return values.reshape(4, ny, 4, nx, *tail).transpose(
        0, 2, 1, 3, *range(4, 4+len(tail))).reshape(16, ny*nx, *tail)


def _measure(image, mask, noise):
    h, w = image.shape[:2]
    grid = np.tile(noise, (16, 1))
    tested = np.zeros((16, 3), bool)
    measured = np.zeros((16, 3), np.float64)
    varying = np.zeros(3, bool)
    ny, nx = min(h//4-6, 32), min(w//4-6, 32)
    if ny < 1 or nx < 1 or ny*nx < 256 or not np.any(noise > (2/255.)**2):
        return grid, tested, varying
    ys = np.concatenate([np.linspace(i*h//4+1, (i+1)*h//4-6, ny, dtype=int) for i in range(4)])
    xs = np.concatenate([np.linspace(i*w//4+1, (i+1)*w//4-6, nx, dtype=int) for i in range(4)])
    anchor, observed = _samples(image, mask, ys, xs)
    anchor, observed = _tiles(anchor, ny, nx), _tiles(observed, ny, nx)
    active = np.tile(noise > (2/255.)**2, (16, 1))
    for dy, dx in [(0, 3), (0, 4), (3, 0), (4, 0)]:
        checkpoint('核对分区重复细节与噪声差异')
        shifted, valid = _samples(image, mask, ys+dy, xs+dx)
        valid = _tiles(valid, ny, nx) & observed
        selected = np.flatnonzero((valid.sum(axis=1) >= 256) & active.any(axis=1))
        if not selected.size:
            continue
        valid = valid[selected, :, None]
        a = np.where(valid, anchor[selected], 0).astype(np.float64)
        b = np.where(valid, _tiles(shifted, ny, nx)[selected], 0).astype(np.float64)
        energy = np.sqrt(np.sum(a*a, axis=1)*np.sum(b*b, axis=1))
        correlation = np.sum(a*b, axis=1)/np.maximum(energy, 1e-12)
        channels = active[selected] & (np.abs(correlation) > .95)
        eligible = active[selected] & (np.abs(correlation) > .8)
        if not eligible.any():
            continue
        residual = np.where(valid, a-b*np.sign(correlation[:, None, :]), np.nan)
        residual -= np.nanmedian(residual, axis=1)[:, None, :]
        absolute = np.abs(residual)
        mad = np.nanmedian(absolute, axis=1)
        stationary = np.nanquantile(absolute, .9, axis=1) <= 3*np.maximum(mad, 1.)
        # Retain the FULL difference variance (gain 6), twice an independent
        # equal-noise frame's variance. Residual signal only raises this bound.
        variance = np.nanmean(residual*residual, axis=1)/(36*255.**2)
        accepted = eligible & stationary & ~tested[selected]
        part = tested[selected]; part |= accepted; tested[selected] = part
        part = measured[selected]; np.copyto(part, variance, where=accepted); measured[selected] = part
        use = channels & stationary & (noise > 3*variance)
        part = grid[selected]; np.copyto(part, variance, where=use); grid[selected] = part
        active[selected] &= ~channels
        if not active.any():
            break
    for channel in range(3):
        values = measured[tested[:, channel], channel]
        varying[channel] = (len(values) >= 8 and
            np.quantile(values, .75) > 4*max(np.quantile(values, .25), (2/255.)**2))
    return grid, tested, varying


def local_noise_fields(images, masks, estimates):
    """Return optional 4x4xBGR floors, with no full-size noise-map storage."""
    measured = []
    for index, (image, mask, estimate) in enumerate(zip(images, masks, estimates)):
        checkpoint(f'检查局部焦点噪声 {index+1}/{len(images)}')
        measured.append(_measure(image, mask, estimate))
    varying = np.any([item[2] for item in measured], axis=0)
    fields, records = [], []
    for estimate, (grid, tested, evidence) in zip(estimates, measured):
        for channel in range(3):
            if not varying[channel] or tested[:, channel].sum() < 8:
                grid[:, channel] = estimate[channel]
        capped = grid < estimate
        fields.append(grid.reshape(4, 4, 3) if capped.any() else None)
        records.append({'regional_variation_bgr': evidence.tolist(),
            'tested_cells_bgr': tested.sum(axis=0).tolist(),
            'capped_cells_bgr': capped.sum(axis=0).tolist(),
            'grid_sigma_bound_bgr_8bit': (np.sqrt(grid.reshape(4, 4, 3))*255).tolist()
                if capped.any() else None})
    return fields, {'frames': records, 'regional_variation_bgr': varying.tolist(),
        'method': 'native 4x4 cells; <=32x32 disjoint-stencil sample pairs per cell',
        'policy': '>=256 valid pairs/cell; abs signed correlation>.8 and stationary residual for variation evidence; >=8 cells and p75>4x max(p25,4DN^2); apply only abs correlation>.95 and existing variance>3x full residual variance/36; >=8 tested cells per corrected frame/channel',
        'limits': 'piecewise-constant display-code bounds; correlated noise, small noisy regions and unrecognized structure can still fail; no physical depth or noise calibration'}
