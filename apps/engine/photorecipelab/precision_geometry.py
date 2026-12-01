"""Explicit, quality-gated translational registration of 16-bit linear BGR frames.

The method is intentionally limited to translations. It never applies an
8-bit intermediate to the actual input pixels. It refuses strong parallax,
rotation or low-texture sequences instead of quietly claiming alignment.
"""
from __future__ import annotations

import cv2
import numpy as np


def _proxy(image: np.ndarray, edge: int = 1200):
    if image.dtype != np.uint16 or image.ndim != 3 or image.shape[2] != 3:
        raise ValueError('高位深配准只接受 uint16 BGR 原始像素')
    h, w = image.shape[:2]
    ratio = min(1.0, edge / max(h, w))
    # Only the feature proxy is converted to 32-bit float; the source stays 16-bit.
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY).astype(np.float32)
    if ratio < 1:
        gray = cv2.resize(gray, (max(16, round(w * ratio)), max(16, round(h * ratio))),
                          interpolation=cv2.INTER_AREA)
    p_low, p_high = np.percentile(gray[::3, ::3], [2, 98])
    if p_high-p_low < 180:  # low spatial/tonal structure
        raise ValueError('16 位序列纹理或亮度变化不足，无法安全估计位移')
    gray = np.clip((gray-p_low)/max(1., p_high-p_low), 0., 1.)
    gray = cv2.GaussianBlur(gray, (3, 3), .7)
    # Suppress broad illumination differences, favour scene edges.
    detail = gray - cv2.GaussianBlur(gray, (0, 0), 7.)
    return detail.astype(np.float32), ratio


def register_translation16(reference: np.ndarray, moving: np.ndarray,
                           *, max_shift_fraction: float = .08,
                           minimum_overlap: float = .75):
    """Return unchanged uint16 if near-zero shift, or warped uint16/mask/report.

    Translation proxy requires an after-score improvement and phase response.
    No generic blur or upscaling is presented as recovered details.
    """
    if reference.shape != moving.shape or reference.dtype != np.uint16 or moving.dtype != np.uint16:
        raise ValueError('16 位配准需要同尺寸 uint16 照片；不能隐式缩放')
    h, w = reference.shape[:2]
    if h < 48 or w < 48:
        raise ValueError('配准图像过小')
    ref, scale = _proxy(reference)
    mov, scale2 = _proxy(moving)
    if abs(scale-scale2) > 1e-7:
        raise ValueError('配准采样尺度不一致')
    window = cv2.createHanningWindow((ref.shape[1], ref.shape[0]), cv2.CV_32F)
    # OpenCV multiplies its float inputs by the window in place. Preserve the
    # unwindowed proxies for the independent before/after quality assessment.
    (dx, dy), response = cv2.phaseCorrelate(ref.copy(), mov.copy(), window)
    if not np.isfinite([dx, dy, response]).all() or response < .14:
        raise ValueError(f'配准相关度不足（响应 {response:.3f}），拒绝输出不可靠的对齐结果')
    dx,dy = dx/scale,dy/scale
    if max(abs(dx)/w, abs(dy)/h) > max_shift_fraction:
        raise ValueError('估计位移超出画幅 8%，请检查手持视差、错误帧或拍摄序列')
    if abs(dx)+abs(dy) < .15:
        mask = np.ones((h,w), dtype=bool)
        return moving.copy(), mask, {'method':'phase-correlation-16bit','dx':0.,'dy':0.,
                                     'response':float(response),'overlap':1.,'interpolated':False}
    # phaseCorrelate(ref,mov) gives moving offset relative to reference.
    affine=np.float32([[1,0,-dx],[0,1,-dy]])
    restored=cv2.warpAffine(moving, affine, (w,h),flags=cv2.INTER_LINEAR,
                            borderMode=cv2.BORDER_CONSTANT,borderValue=(0,0,0))
    valid_fraction=cv2.warpAffine(np.ones((h,w),np.float32),affine,(w,h),
                                  flags=cv2.INTER_LINEAR,borderMode=cv2.BORDER_CONSTANT)
    valid = valid_fraction>.999
    overlap=float(valid.mean())
    if overlap<minimum_overlap:
        raise ValueError(f'对齐后重叠覆盖率仅 {overlap:.1%}，拒绝裁掉过多原始信息')
    # Validate meaningful improvement using the same high-pass proxy on overlap.
    before=np.mean((ref-mov)**2)
    after_proxy, _ = _proxy(restored)
    # Cropped validity in proxy space excludes padded black edges.
    ph,pw=ref.shape
    proxy_valid=cv2.resize(valid.astype(np.uint8),(pw,ph),interpolation=cv2.INTER_NEAREST).astype(bool)
    if np.count_nonzero(proxy_valid)<.6*ph*pw:
        raise ValueError('配准有效区域太小')
    after=float(np.mean((ref[proxy_valid]-after_proxy[proxy_valid])**2))
    if before > 1e-6 and after > before*.92:
        raise ValueError(f'配准未可靠改善图像一致性（归一化误差 {before:.5f}→{after:.5f}）')
    report={'method':'phase-correlation-16bit','dx':round(float(dx),4),
            'dy':round(float(dy),4),'response':round(float(response),4),
            'overlap':round(overlap,5),'proxy_mse_before':round(float(before),7),
            'proxy_mse_after':round(float(after),7),'interpolated':True}
    return restored,valid,report


def common_valid_rectangle(mask: np.ndarray):
    """Translation masks have rectangular valid support; reject holes."""
    ys,xs=np.where(mask)
    if not len(xs):
        raise ValueError('对齐后没有公共有效区域')
    x0,x1=int(xs.min()),int(xs.max()+1)
    y0,y1=int(ys.min()),int(ys.max()+1)
    if not np.all(mask[y0:y1,x0:x1]):
        raise ValueError('配准蒙版含有不可安全矩形裁剪的空洞')
    return x0,y0,x1,y1
