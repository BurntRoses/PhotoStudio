"""Noise-aware SDR sharpening and complete float32 Wiener-Hunt restoration.

Single-frame enhancement preserves geometry and integer RGB differences.
Local filtering uses stripes; motion inversion retains the entire response.
"""
from __future__ import annotations

import math
import cv2
import numpy as np

from .task_control import checkpoint


def _validate(img):
    if img.dtype != np.uint8 or img.ndim != 3 or img.shape[2] != 3:
        raise ValueError('仅支持 8-bit 三通道图像')
    if min(img.shape[:2]) < 48:
        raise ValueError('图像尺寸不足，无法安全修复')


def _bounded(value, low, high):
    return (isinstance(value, (int, float, np.integer, np.floating))
            and not isinstance(value, (bool, np.bool_)) and math.isfinite(value) and low <= value <= high)


def motion_psf(length: float, angle: float) -> np.ndarray:
    """Centered line with bilinear subpixel integration, including even lengths.

    Length follows the discrete-pixel convention: its endpoints span length-1
    pixel centers. Angle is clockwise from the image x axis (y points down).
    """
    if not (_bounded(length, 2, 25) and _bounded(angle, -180, 180)):
        raise ValueError('拖影长度和角度超出范围')
    width = 2*math.ceil(length/2)+3; mid = width//2
    psf = np.zeros((width, width), np.float64)
    samples = max(128, math.ceil(length*64))
    t = np.linspace(-(length-1)/2, (length-1)/2, samples)
    theta = math.radians((float(angle)+90)%180-90)
    x = mid+t*math.cos(theta); y = mid+t*math.sin(theta)
    xi = np.floor(x).astype(int); yi = np.floor(y).astype(int)
    fx = x-xi; fy = y-yi
    for xx, yy, weight in [(xi, yi, (1-fx)*(1-fy)), (xi+1, yi, fx*(1-fy)),
                            (xi, yi+1, (1-fx)*fy), (xi+1, yi+1, fx*fy)]:
        np.add.at(psf, (yy, xx), weight/samples)
    psf = (psf+psf[::-1,::-1])*.5
    psf /= psf.sum()
    return psf.astype(np.float32)


def _noise_sigma(gray, *, valid_mask=None):
    """MAD of native 3x3 mixed second differences, at <=65k positions."""
    h, w = gray.shape
    stride = max(1, math.ceil(math.sqrt((h-4)*(w-4)/65536)))
    residual = np.zeros_like(gray[2:h-2:stride, 2:w-2:stride], np.float32)
    observed = np.ones(residual.shape, bool) if valid_mask is not None else None
    for dy, wy in [(-1, 1), (0, -2), (1, 1)]:
        for dx, wx in [(-1, 1), (0, -2), (1, 1)]:
            residual += (wy*wx)*gray[2+dy:h-2+dy:stride, 2+dx:w-2+dx:stride].astype(np.float32)
            if observed is not None:
                observed &= valid_mask[2+dy:h-2+dy:stride, 2+dx:w-2+dx:stride]>0
    if observed is not None:
        residual=residual[observed]
        if not residual.size:return 0.
    residual -= np.median(residual)
    return float(np.median(np.abs(residual))/(6*.67448975*255))


def _motion_inverse(gray, psf, regularization):
    """Complete float32 Wiener-Hunt solve, without truncating its impulse tail.

    The centered PSF is centrosymmetric, hence its OTF is real. Keep one real
    transfer plane, multiply each complex image spectrum stripe in place, then
    release it before inverse DFT. Reflect extension owns the boundary model;
    a raised-cosine taper affects only synthetic padding at the outer seam.
    """
    h, w = gray.shape; margin = max(32, 4*max(psf.shape))
    height = cv2.getOptimalDFTSize(h+2*margin); width = cv2.getOptimalDFTSize(w+2*margin)
    top = (height-h)//2; left = (width-w)//2
    checkpoint('建立完整维纳频率响应')
    kernel = np.zeros((height, width), np.float32); ph, pw = psf.shape
    # Circular placement avoids allocating a rolled full-size kernel.
    for yy in range(ph):
        for xx in range(pw):kernel[(yy-ph//2)%height, (xx-pw//2)%width] = psf[yy,xx]
    transfer = cv2.dft(kernel, flags=cv2.DFT_COMPLEX_OUTPUT)
    del kernel
    inverse = transfer[:,:,0].copy(); del transfer
    horizontal = (2-2*np.cos(2*np.pi*np.arange(width, dtype=np.float32)/width))[None,:]
    noise_energy = 0.
    for y in range(0,height,128):
        checkpoint('计算完整维纳正则响应')
        end=min(height,y+128); part=inverse[y:end]
        vertical = (2-2*np.cos(2*np.pi*np.arange(y,end,dtype=np.float32)/height))[:,None]
        # Identity floor also damps zeros near DC in long motion PSFs. Pure
        # Laplacian regularization leaves these almost unconstrained, producing
        # severe wide ringing even with the correct long-PSF parameters.
        penalty = 1+(vertical+horizontal)**2
        part *= (1+regularization)/(part**2+regularization*penalty)
        noise_energy += float(np.sum((part-1)**2, dtype=np.float64))
    checkpoint('扩展真实边缘并执行单精度频率变换')
    extended = cv2.copyMakeBorder(gray,top,height-h-top,left,width-w-left,cv2.BORDER_REFLECT_101).astype(np.float32)
    extended *= 1/255
    # Match periodic outer seams without attenuating any measured image pixel.
    taper = min(32, top, left)
    ramp = np.float32(.5-.5*np.cos(np.pi*np.arange(taper,dtype=np.float32)/taper))
    mean = float(np.mean(gray, dtype=np.float64)/255)
    for index,weight in enumerate(ramp):
        extended[index] = mean+weight*(extended[index]-mean)
        extended[-index-1] = mean+weight*(extended[-index-1]-mean)
        extended[:,index] = mean+weight*(extended[:,index]-mean)
        extended[:,-index-1] = mean+weight*(extended[:,-index-1]-mean)
    spectrum = cv2.dft(extended, flags=cv2.DFT_COMPLEX_OUTPUT); del extended
    for y in range(0,height,128):
        checkpoint('应用完整频域恢复响应')
        spectrum[y:y+128] *= inverse[y:y+128,:,None]
    del inverse
    checkpoint('执行单精度逆变换')
    candidate = cv2.idft(spectrum, flags=cv2.DFT_REAL_OUTPUT|cv2.DFT_SCALE); del spectrum
    info = {'algorithm':'full-grid-Wiener-Hunt-identity-plus-Laplacian', 'regularization':regularization,
        'frequency_shape':[height,width], 'precision':'OpenCV float32 complex DFT',
        'impulse_truncation':False, 'dc_gain':1.,
        'delta_white_noise_gain':math.sqrt(noise_energy/(height*width)),
        'boundary':'reflect101; cosine seam taper confined to synthetic padding',
        'padding':[left,top,width-w-left,height-h-top], 'taper_width':taper}
    return candidate[top:top+h,left:left+w], info


def _gradient_noise_gain():
    impulse = np.zeros((21, 21), np.float32); impulse[10, 10] = 1
    blurred = cv2.GaussianBlur(impulse, (7, 7), .72)
    return float(np.sum(cv2.Sobel(blurred, -1, 1, 0)**2+cv2.Sobel(blurred, -1, 0, 1)**2))


_GRADIENT_GAIN = _gradient_noise_gain()


def _restore_chunk(luma, *, mode, strength, sigma, noise_protect, candidate, inverse_info):
    smooth = cv2.GaussianBlur(luma, (7, 7), .72)
    dx = cv2.Sobel(smooth, -1, 1, 0); dy = cv2.Sobel(smooth, -1, 0, 1)
    energy = cv2.GaussianBlur(dx*dx+dy*dy, (11, 11), 1.5)
    variance = sigma*sigma*_GRADIENT_GAIN*noise_protect
    reliable = np.clip((energy-2.5*variance)/(energy+variance+1e-8), 0, 1)
    tone = np.clip(luma/.075, 0, 1)*np.clip((1-luma)/.075, 0, 1)
    if mode == 'conservative':
        detail = luma-cv2.GaussianBlur(luma, (9, 9), 1.05)
        detail = np.sign(detail)*np.maximum(np.abs(detail)-2*sigma*noise_protect*(1-reliable), 0)
        gate = np.clip((np.sqrt(energy)-.025)/.16, 0, 1)*reliable*tone
        delta = detail*strength*.72*gate
    else:
        delta = candidate-luma
        threshold = sigma*inverse_info['delta_white_noise_gain']*noise_protect*(1-reliable)
        delta = np.sign(delta)*np.maximum(np.abs(delta)-threshold, 0)
        gate = reliable*tone
        delta *= gate*(.8*strength)
    return np.clip(delta, -.24, .24), gate


def restore_luma(image: np.ndarray, *, mode='conservative', length=7, angle=0,
                 strength=.65, noise_protect=1., regularization=.0015,
                 stripe_rows=128, return_gate=False):
    _validate(image)
    if (mode not in {'conservative', 'motion'} or not _bounded(strength, 0, 1.5)
            or not _bounded(noise_protect, 0, 1) or not _bounded(regularization, .0001, .1)
            or not _bounded(length, 2, 25) or not _bounded(angle, -180, 180)
            or type(stripe_rows) is not int or stripe_rows < 16):
        raise ValueError('补偿模式、强度、噪声保护或正则强度无效')
    h, w = image.shape[:2]
    report = {'algorithm': 'noise-aware-luma-Wiener-Hunt' if mode == 'motion' else 'noise-aware-luma-unsharp',
        'mode': mode, 'strength': float(strength), 'noise_protect': float(noise_protect),
        'working_space': '8-bit display BGR; rounded BT.601 code-value luminance',
        'chroma': 'common integer RGB offset, bounded by all channels; no colour roundtrip',
        'source_is_preserved': True, 'resampling': 'none',
        'limitations': ['8-bit SDR only', 'Cannot recover fully lost defocus or strong motion blur',
            'Incorrect PSF may produce halos; always inspect details at 100%',
            'MAD assumes independent fine-scale noise; texture and correlated noise can bias protection',
            'Uniform supplied-PSF Wiener-Hunt; not spatially varying or blind deblurring']}
    change = np.zeros((h, w), np.uint8); protection = np.zeros_like(change)
    if strength == 0:
        report.update(applied=False, bypass='zero strength; no colour conversion, noise analysis or filtering',
                      noise_sigma_code_values=None, changed_pixel_fraction=0., maximum_luma_change=0., motion_psf=None)
        result = (image.copy(), change, report)
        return (*result, protection) if return_gate else result
    checkpoint('估计原像素亮度噪声')
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY); sigma = _noise_sigma(gray)
    candidate = None; inverse_info = None
    if mode == 'motion':
        checkpoint('建立居中亚像素拖影模型')
        candidate, inverse_info = _motion_inverse(gray, motion_psf(length,angle), regularization)
    halo = 16
    result = image.copy(); changed_count = 0; gamut_count = 0; maximum = 0
    for y in range(0, h, stripe_rows):
        checkpoint(f'处理恢复条带 {min(h, y+stripe_rows)}/{h}')
        end = min(h, y+stripe_rows); top = max(0, y-halo); bottom = min(h, end+halo)
        luma = gray[top:bottom].astype(np.float32)/255
        delta, gate = _restore_chunk(luma, mode=mode, strength=strength, sigma=sigma,
            noise_protect=noise_protect, candidate=candidate[top:bottom] if candidate is not None else None, inverse_info=inverse_info)
        part = slice(y-top, end-top)
        code = np.rint(delta[part]*255).astype(np.int16)
        original = image[y:end]
        limited = np.minimum(np.maximum(code, -original.min(axis=2).astype(np.int16)),
                             255-original.max(axis=2).astype(np.int16))
        gamut_count += int(np.count_nonzero(limited != code))
        changed_count += int(np.count_nonzero(limited)); maximum = max(maximum, int(np.max(np.abs(limited))))
        result[y:end] = np.uint8(original.astype(np.int16)+limited[:, :, None])
        change[y:end] = np.uint8(np.minimum(np.abs(limited)*4, 255))
        protection[y:end] = np.uint8(np.clip(gate[part]*255+.5, 0, 255))
    report.update(applied=bool(changed_count), noise_sigma_code_values=sigma*255,
        changed_pixel_fraction=changed_count/(h*w), maximum_luma_change=maximum/255,
        gamut_limited_fraction=gamut_count/(h*w), memory_strategy='full float32 DFT then native-width gate stripes' if mode=='motion' else 'native-width stripes with real shared halo',
        stripe_rows=stripe_rows, halo_rows=halo, inverse_filter=inverse_info,
        motion_psf={'length':float(length), 'angle':float(angle), 'endpoint_span_pixels':float(length)-1,
                    'angle_coordinates':'clockwise from +x, image +y downward', 'regularization':regularization,
                    'integration':'64 samples per pixel, bilinear weights, centered, unit sum'} if mode == 'motion' else None)
    output = (result, change, report)
    return (*output, protection) if return_gate else output
