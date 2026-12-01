"""Linear RGB denoising with two undecimated B3-spline detail bands.

Independent implementation of the a trous/multiresolution-support approach:
Starck & Murtagh, Astronomical Image and Data Analysis (2006), chapter 2.
No external implementation or model weights are used. Native-tile, per-band MAD
accounts for locally correlated noise; nonstationary noise still needs review.
"""
from __future__ import annotations

import cv2
import numpy as np

from .editing import LUMA
from .task_control import checkpoint

ALGORITHM = 'linear-bspline-soft-threshold-v1'
_KERNEL = np.float32([1, 4, 6, 4, 1]) / 16


def _noise_estimate(rgb: np.ndarray) -> np.ndarray:
    """MAD of native-pixel high pass, calibrated for independent RGB noise.

    Subsample the measurement positions, never their neighbouring pixels. Do
    not select by measured residual/gradient: that biases a noise estimate low.
    Exclude zero padding and bright regions using only local average intensity.
    """
    h, w = rgb.shape[:2]
    if min(h, w) < 3:
        return np.zeros(3, np.float32)
    stride = max(1, int(np.ceil(np.sqrt(h*w / 262144))))
    y, x = np.mgrid[1:h-1:stride, 1:w-1:stride]
    center = rgb[y, x]
    neighbours = [rgb[y-1, x], rgb[y+1, x], rgb[y, x-1], rgb[y, x+1]]
    valid = np.any(center != 0, axis=2)
    mean = center.copy()
    for neighbour in neighbours:
        valid &= np.any(neighbour != 0, axis=2)
        mean += neighbour
    if not np.any(valid):
        return np.zeros(3, np.float32)
    lum = (mean * np.float32(.2)) @ LUMA
    quiet = valid & (lum <= np.quantile(lum[valid], .7))
    if quiet.sum() < 32:
        quiet = valid
    residual = center - sum(neighbours) * np.float32(.25)
    values = residual[quiet]
    median = np.median(values, axis=0)
    return np.asarray(1.4826022185 / np.sqrt(1.25) *
                      np.median(np.abs(values-median), axis=0), np.float32)


def _bands():
    """Undecimated B3-spline kernels with one- and two-pixel spacing."""
    bands = []
    for spacing in (1, 2):
        kernel = np.zeros(4*spacing+1, np.float32)
        kernel[::spacing] = _KERNEL
        bands.append(kernel)
    return bands


_BANDS = _bands()


def _band_noise_estimate(rgb):
    """Measure each band on <=256 native 32px tiles, including correlations.

    Registration/debayering correlates adjacent noise, so white-noise gains
    alone cannot predict astronomical detail-band variance. Sample intact tiles
    with full filter context, rather than interpolating a reduced image.
    """
    h,w=rgb.shape[:2]
    ys=np.unique(np.linspace(0,max(0,h-32),min(16,max(1,h//32))).astype(int))
    xs=np.unique(np.linspace(0,max(0,w-32),min(16,max(1,w//32))).astype(int))
    samples=[[],[]]
    for y in ys:
        checkpoint('估计天文多尺度噪声')
        for x in xs:
            lo,hi=max(0,y-6),min(h,y+38)
            left,right=max(0,x-6),min(w,x+38)
            current=rgb[lo:hi,left:right]
            valid=np.uint8(np.any(current!=0,axis=2))
            valid=cv2.erode(valid,np.ones((13,13),np.uint8),borderType=cv2.BORDER_REPLICATE)>0
            inner=(slice(y-lo,min(y+32,h)-lo),slice(x-left,min(x+32,w)-left))
            for level,kernel in enumerate(_BANDS):
                smooth=cv2.sepFilter2D(current,-1,kernel,kernel,borderType=cv2.BORDER_REPLICATE)
                detail=(current-smooth)[inner]
                if valid[inner].any():samples[level].append(detail[valid[inner]])
                current=smooth
    estimates=[]
    for values in samples:
        if not values:
            estimates.append(np.zeros(3,np.float32));continue
        values=np.concatenate(values)
        median=np.median(values,axis=0)
        estimates.append(np.asarray(1.4826022185*np.median(np.abs(values-median),axis=0),np.float32))
    return estimates


def linear_multiscale_denoise(rgb: np.ndarray, *, strength: float = .65) -> tuple[np.ndarray, dict]:
    """Shrink weak linear detail and retain shared RGB support for strong signal.

    Original, background-corrected and denoised results are separate artifacts.
    No clipping or black-level subtraction is performed. Filtering uses 192-row
    stripes with the complete eighteen-pixel context. All-zero padding is excluded
    from normalized convolutions and remains exactly zero. A zero strength returns
    the source array without filtering or copying; callers must treat it as read-only.
    """
    if (not isinstance(rgb, np.ndarray) or rgb.ndim != 3 or rgb.shape[2] != 3
            or not rgb.size or rgb.dtype not in (np.float32, np.float64)):
        raise ValueError('天文降噪需要有限的线性浮点 RGB 图像')
    if isinstance(strength, bool) or not np.isfinite(strength) or not 0 <= strength <= 1:
        raise ValueError('天文降噪强度必须在 0–1 范围内')
    # Validate without an image-sized Boolean temporary.
    for start in range(0, rgb.shape[0], 192):
        checkpoint('检查线性天文降噪输入')
        if not np.isfinite(rgb[start:start+192]).all():
            raise ValueError('天文降噪需要有限的线性浮点 RGB 图像')
    source = np.asarray(rgb, dtype=np.float32)
    report = {'algorithm': ALGORITHM, 'strength': float(strength), 'applied': False,
              'working_precision': 'float32 linear RGB', 'scales_pixels': [1, 2],
              'noise_model': 'native 32px tile MAD per wavelet band; high-pass MAD is an independent-noise proxy only',
              'limitations': 'Spatial shrinkage; correlated noise and faint structures require inspection. Not sensor-pattern or photometric calibration.'}
    if strength == 0:
        return source, report
    noise = _noise_estimate(source)
    band_noise = _band_noise_estimate(source)
    report['estimated_noise_rgb'] = noise.tolist()
    report['detail_band_sigma_rgb'] = [v.tolist() for v in band_noise]
    if not any(np.any(v > 0) for v in band_noise):
        report['skip_reason'] = 'no measurable noise or insufficient valid neighbourhoods'
        return source, report
    result = np.empty_like(source)
    h = source.shape[0]
    protected, valid_count, invalid_count = [0, 0], 0, 0
    for start in range(0, h, 192):
        stop = min(h, start+192)
        checkpoint(f'线性天文降噪 {stop}/{h} 行')
        lo, hi = max(0, start-18), min(h, stop+18)
        chunk = source[lo:hi]
        valid = np.any(chunk != 0, axis=2)
        inner = slice(start-lo, stop-lo)
        valid_count += int(valid[inner].sum())
        invalid_count += int((~valid[inner]).sum())
        current = chunk
        removed = np.zeros_like(chunk)
        for level, kernel in enumerate(_BANDS):
            smooth = cv2.sepFilter2D(current, -1, kernel, kernel, borderType=cv2.BORDER_REPLICATE)
            if not valid.all():
                weight = cv2.sepFilter2D(valid.astype(np.float32), -1, kernel, kernel,
                                         borderType=cv2.BORDER_REPLICATE)
                smooth /= np.maximum(weight[..., None], 1e-20)
                smooth[~valid] = 0
            detail = current-smooth
            sigma = band_noise[level]
            # Strong structure in any RGB channel protects all three channels.
            # Smoothly restore coefficients between 4 and 7 sigma; unlike plain
            # soft thresholding, bright stars/edges have no constant flux loss.
            snr = np.max(np.abs(detail) / np.maximum(sigma, 1e-20), axis=2)
            support = np.clip((snr-4)/3, 0, 1)
            support = support*support*(3-2*support)
            # Include a structure's negative wavelet lobes in its support.
            # Protecting only positive star cores would retain positive flux
            # while removing negative rings, increasing aperture brightness.
            radius = 4 if level == 0 else 12
            support = cv2.dilate(support, np.ones((2*radius+1,2*radius+1),np.uint8))
            shrink = np.clip(detail, -sigma*np.float32(3*strength), sigma*np.float32(3*strength))
            removed += shrink * (1-support[..., None])
            protected[level] += int(((support[inner] > 0) & valid[inner]).sum())
            current = smooth
        result[start:stop] = chunk[inner]-removed[inner]
        result[start:stop][~valid[inner]] = 0
    after_noise = _noise_estimate(result)
    report.update(applied=True, output_noise_proxy_rgb=after_noise.tolist(),
                  noise_reduction_proxy_ratio_rgb=np.where(noise > 0, 1-after_noise/np.maximum(noise, 1e-20), 0).tolist(),
                  strong_support_fraction=[v/max(valid_count, 1) for v in protected],
                  invalid_pixels_preserved=invalid_count,
                  memory_policy='one float32 output plus 192-row stripes and eighteen-pixel context')
    return result, report
