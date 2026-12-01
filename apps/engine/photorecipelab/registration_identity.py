"""Check near-identical luminance pairs using bounded geometric detail."""
import cv2
import numpy as np

from .task_control import checkpoint


def _correlation(a, b, valid):
    if np.count_nonzero(valid) < 200:
        raise ValueError('用于核验配准的共同细节不足')
    a, b = a[valid].astype(np.float64), b[valid].astype(np.float64)
    a -= a.mean()
    b -= b.mean()
    denominator = np.linalg.norm(a)*np.linalg.norm(b)
    if denominator <= 1e-8:
        raise ValueError('用于核验配准的纹理不足')
    return float(a@b/denominator)


def corner_displacement(matrix, shape):
    h, w = shape[:2]
    corners = np.float64([[0, 0], [w-1, 0], [0, h-1], [w-1, h-1]])
    displacement = corners@(matrix[:, :2]-np.eye(2)).T+matrix[:, 2]
    return float(np.max(np.linalg.norm(displacement, axis=1)))


def estimate(reference, current):
    """Return native reference-to-source affine and measured detail evidence.

    A high full-frame luminance correlation is not a zero-motion test. Remove
    slow shading for the fit, and check the result at a separate detail scale.
    Missing/clipped samples are excluded; input RGB is never resampled here.
    """
    h, w = reference.shape[:2]
    scale = min(1., 1100/max(h, w))
    size = (max(16, round(w*scale)), max(16, round(h*scale)))
    def gray(image):
        # Point sampling aliases native texture when large photos are reduced;
        # averaging the footprint preserves subpixel geometric evidence.
        return cv2.resize(cv2.cvtColor(image, cv2.COLOR_BGR2GRAY), size,
                          interpolation=cv2.INTER_AREA).astype(np.float32)/255.
    ref, cur = gray(reference), gray(current)
    support = np.uint8((cur > 5/255.) & (cur < 250/255.))*255
    support = cv2.erode(support, np.ones((7, 7), np.uint8))
    if np.count_nonzero(support) < 200:
        raise ValueError('用于核验配准的未截断像素不足')
    highpass = lambda image, sigma: image-cv2.GaussianBlur(image, (0, 0), sigma)
    # Shared coarse structure is less sensitive to complementary defocus.
    # Validate at another scale below rather than reusing the fitting score.
    fit_ref = cv2.GaussianBlur(ref, (0, 0), 1.5)
    fit_cur = cv2.GaussianBlur(cur, (0, 0), 1.5)
    checkpoint('核验高相似度照片的实际位移')
    fit, matrix = cv2.findTransformECC(highpass(fit_ref, 8), highpass(fit_cur, 8),
        np.eye(2, 3, dtype=np.float32), cv2.MOTION_AFFINE,
        (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 100, 1e-6),
        inputMask=support, gaussFiltSize=1)
    if not np.isfinite(matrix).all() or not np.isfinite(fit) or fit < .5:
        raise ValueError('高相似度照片的细节拟合不可靠')
    native = matrix.astype(np.float64)
    sx, sy = size[0]/w, size[1]/h
    # Resize samples pixel centres: q=S*x+(S-1)/2. Conjugate both the
    # linear part and translation, including that half-pixel offset.
    offset = (np.float64([sx, sy])-1)/2
    native[:, 2] = (matrix[:, :2]@offset+matrix[:, 2]-offset)/[sx, sy]
    native[0, 1] *= sy/sx
    native[1, 0] *= sx/sy
    singular = np.linalg.svd(native[:, :2], compute_uv=False)
    if (np.linalg.det(native[:, :2]) <= 0 or singular.min() <= .85 or singular.max() >= 1.15
            or singular.max()/singular.min() > 1.12
            or abs(np.degrees(np.arctan2(native[1, 0], native[0, 0]))) > 18
            or max(abs(native[0, 2])/w, abs(native[1, 2])/h) > .42):
        raise ValueError('细节核验变换超出平面配准范围')
    maximum = corner_displacement(native, (h, w))
    # Validate with another high-pass/blur scale than the fitting input. Warp
    # only this bounded analysis plane, never an already warped RGB source.
    a = highpass(cv2.GaussianBlur(ref, (0, 0), 2.5), 4.4)
    b = highpass(cv2.GaussianBlur(cur, (0, 0), 2.5), 4.4)
    flags = cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP
    moved = cv2.warpAffine(b, matrix, size, flags=flags)
    moved_support = cv2.warpAffine(support.astype(np.float32)/255., matrix, size, flags=flags)
    valid = ((support == 255) & (moved_support >= 1-1e-6)
             & (ref > 5/255.) & (ref < 250/255.))
    valid = cv2.erode(np.uint8(valid), np.ones((7, 7), np.uint8)) > 0
    before, after = _correlation(a, b, valid), _correlation(a, moved, valid)
    # Require a reduction of the remaining detail disagreement. An absolute
    # .01 gain would reject small real skew when detail already correlates .99.
    if after < .5 or (maximum > .15 and after < before+.1*max(1-before, .001)):
        raise ValueError('细节核验的几何改善不足')
    return native.astype(np.float32), {
        'geometry_check': 'bounded affine ECC blur1.5/high-pass8; checked on blur2.5/high-pass4.4; native corner displacement',
        'identity_displacement_px': maximum,
        'detail_correlation_before': before, 'detail_correlation_after': after,
        'detail_fit_correlation': float(fit), 'analysis_size': list(size)}
