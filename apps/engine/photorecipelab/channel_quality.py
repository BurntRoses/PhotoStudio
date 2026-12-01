"""Native-pixel, bounded RGB translation estimation and honest support masks."""
from __future__ import annotations
from itertools import combinations
import cv2
import numpy as np

from .task_control import checkpoint

CHANNELS = {'blue': 0, 'green': 1, 'red': 2}


def _similar(a, b, valid=None):
    aa = a.ravel() if valid is None else a[valid]
    bb = b.ravel() if valid is None else b[valid]
    aa = aa.astype(np.float64); bb = bb.astype(np.float64)
    aa -= aa.mean(); bb -= bb.mean()
    den = np.linalg.norm(aa)*np.linalg.norm(bb)
    return float(aa@bb/den) if den > 1e-9 else 0.


def _highpass(ch):
    x = ch.astype(np.float32)
    return x-cv2.GaussianBlur(x, (0, 0), 2.2)


def region_rect(shape, region):
    h, w = shape[:2]
    if (len(region) != 4 or any(isinstance(v, bool) or not isinstance(v, (int, float))
            or not np.isfinite(v) for v in region)):
        raise ValueError('通道配准区域需要有效的四个相对边界')
    l, t, r, b = region
    if not (0 <= l < r <= 1 and 0 <= t < b <= 1):
        raise ValueError('通道配准区域边界无效')
    rect = [round(l*w), round(t*h), round(r*w), round(b*h)]
    if min(rect[2]-rect[0], rect[3]-rect[1]) < 64:
        raise ValueError('通道配准区域至少需要 64×64 像素')
    return rect


def _feature(ch, mode, *, blur=.7):
    x = cv2.GaussianBlur(ch.astype(np.float32), (0, 0), blur)
    if mode == 'edges':
        x = cv2.magnitude(cv2.Sobel(x, -1, 1, 0, ksize=3), cv2.Sobel(x, -1, 0, 1, ksize=3))
    else:
        x = x-cv2.GaussianBlur(x, (0, 0), 2.2)
    scale = float(x.std())
    if scale < .9:
        raise ValueError('所选参考或移动通道缺少足够共同纹理')
    return np.ascontiguousarray((x-x.mean())/scale, np.float32)


def _patches(channel, rect):
    """At most three native 512px regions; never shrink a 24MP displacement."""
    l, t, r, b = rect; width = r-l; height = b-t
    if max(width, height) <= 768:
        return [rect]
    pw = min(512, width); ph = min(512, height)
    candidates = []
    for y in sorted(set(np.linspace(t, b-ph, 3).astype(int))):
        for x in sorted(set(np.linspace(l, r-pw, 3).astype(int))):
            checkpoint('选择通道配准原像素区域')
            patch = channel[y:y+ph, x:x+pw]
            score = float(cv2.GaussianBlur(_highpass(patch), (3, 3), .7).std())
            candidates.append((score, [int(x), int(y), int(x+pw), int(y+ph)]))
    return [entry[1] for entry in sorted(candidates, key=lambda v: -v[0])[:3]]


def translation_support(shape, dx, dy):
    """Separable bilinear support: O(width+height) floating scratch, not O(area)."""
    h, w = shape[:2]
    row = cv2.warpAffine(np.ones((1, w), np.float32), np.float32([[1, 0, -dx], [0, 1, 0]]),
                         (w, 1), flags=cv2.INTER_LINEAR)[0] >= 1-1e-6
    column = cv2.warpAffine(np.ones((h, 1), np.float32), np.float32([[1, 0, 0], [0, 1, -dy]]),
                            (1, h), flags=cv2.INTER_LINEAR)[:, 0] >= 1-1e-6
    return column[:, None] & row[None, :]


def _score_shift(ref, mov, shift):
    dx, dy = shift; h, w = ref.shape
    matrix = np.float32([[1, 0, -dx], [0, 1, -dy]])
    aligned = cv2.warpAffine(mov, matrix, (w, h), flags=cv2.INTER_LINEAR)
    support = translation_support((h, w), dx, dy)
    support[:5] = False; support[-5:] = False; support[:, :5] = False; support[:, -5:] = False
    if support.mean() < .35:
        return -1., -1.
    return _similar(ref, mov, support), _similar(ref, aligned, support)


def _estimate(ref, mov, max_shift, min_improvement, min_response, *, validation=None):
    h, w = ref.shape
    window = cv2.createHanningWindow((w, h), cv2.CV_32F)
    # phaseCorrelate modifies its float inputs when a window is supplied.
    shift, response = cv2.phaseCorrelate(ref.copy(), mov.copy(), window)
    response = float(response) if np.isfinite(response) else 0.
    candidates = []
    if np.isfinite([*shift, response]).all() and response >= min_response and max(map(abs, shift)) <= max_shift:
        candidates.append((shift, 'phase'))
    seeds = [value[0] for value in candidates] + [(0., 0.)]
    for seed in seeds:
        checkpoint('ECC 亚像素通道精修')
        matrix = np.float32([[1, 0, seed[0]], [0, 1, seed[1]]])
        try:
            _, matrix = cv2.findTransformECC(ref, mov, matrix, cv2.MOTION_TRANSLATION,
                (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 50, 1e-5), None, 3)
        except cv2.error:
            continue
        candidate = tuple(float(v) for v in matrix[:, 2])
        if np.isfinite(candidate).all() and max(map(abs, candidate)) <= max_shift:
            candidates.append((candidate, 'phase-ecc' if seed != (0., 0.) else 'ecc-identity'))
    accepted = []
    for candidate, method in candidates:
        check_ref, check_mov = validation if validation is not None else (ref, mov)
        before, after = _score_shift(check_ref, check_mov, candidate)
        # An absolute 0.012 increase is impossible when a small real colour
        # displacement already correlates above 0.988. Require the requested
        # absolute gain or a substantial reduction of the remaining error.
        # Validate at a separate detail scale from the ECC fitting features.
        improvement = min(min_improvement, .2*max(0., 1-before))
        if after >= .30 and after >= before+improvement and max(map(abs,candidate)) >= .08:
            accepted.append({'dx': candidate[0], 'dy': candidate[1], 'method': method,
                             'correlation_before': before, 'correlation_after': after,
                             'minimum_correlation_gain': improvement, 'response': float(response)})
        elif after >= .50 and max(map(abs, candidate)) < .15 and after >= before-.002:
            accepted.append({'dx': 0., 'dy': 0., 'method': 'identity',
                             'correlation_before': before, 'correlation_after': before, 'response': float(response)})
    if not accepted:
        raise ValueError('通道配准置信度/位移或独立相关性改善不足；请改选共同纹理区域')
    return max(accepted, key=lambda value: value['correlation_after'])


def align_rgb(image: np.ndarray, *, max_shift: float = 15, min_improvement: float = .012,
              min_response: float = .025, reference: str = 'green', feature: str = 'edges',
              region=(0., 0., 1., 1.), return_support=False):
    if image.ndim != 3 or image.shape[2] != 3 or image.dtype != np.uint8 or min(image.shape[:2]) < 64:
        raise ValueError('RGB 配准需要至少 64 像素的 8-bit 三通道图像')
    if (not np.isfinite([max_shift, min_improvement, min_response]).all() or not 1 <= max_shift <= 40
            or not 0 <= min_improvement <= .2 or not 0 <= min_response <= 1):
        raise ValueError('RGB 配准位移/改善阈值越界')
    if reference not in CHANNELS or feature not in {'edges', 'highpass'}:
        raise ValueError('请选择有效的参考通道和匹配特征')
    rect = region_rect(image.shape, region); ref_index = CHANNELS[reference]
    ref_channel = image[:, :, ref_index]; patches = _patches(ref_channel, rect)
    prepared = []
    for box in patches:
        x0, y0, x1, y1 = box
        try:
            part = ref_channel[y0:y1, x0:x1]
            prepared.append((box, _feature(part, feature), _feature(part, feature, blur=1.4)))
        except ValueError: continue
    if not prepared:
        raise ValueError('所选参考通道区域缺少足够纹理')
    h, w = image.shape[:2]; composite = image.copy(); valid = np.ones((h, w), bool); infos = []
    for name, index in CHANNELS.items():
        if index == ref_index: continue
        checkpoint('估计 '+name+' 通道位移')
        src = image[:, :, index]; estimates = []; failures = []
        for box, ref, check_ref in prepared:
            x0, y0, x1, y1 = box
            try:
                mov = _feature(src[y0:y1, x0:x1], feature)
                similarity = _similar(ref, mov)
                if np.array_equal(src[y0:y1, x0:x1], ref_channel[y0:y1, x0:x1]):
                    value = {'dx': 0., 'dy': 0., 'response': 1., 'correlation_before': similarity,
                             'correlation_after': similarity, 'method': 'identity'}
                else:
                    check_mov = _feature(src[y0:y1, x0:x1], feature, blur=1.4)
                    value = _estimate(ref, mov, max_shift, min_improvement, min_response,
                                      validation=(check_ref,check_mov))
                estimates.append({**value, 'rect_xyxy': box})
            except ValueError as exc:
                failures.append({'rect_xyxy': box, 'reason': str(exc)})
        if not estimates:
            raise ValueError(f'{name} 通道配准置信度/位移不足；请检查共同纹理或扩大最大位移')
        offsets = np.float64([[e['dx'], e['dy']] for e in estimates])
        groups = []
        for count in range(len(estimates), 0, -1):
            for group in combinations(range(len(estimates)), count):
                if all(np.max(np.abs(offsets[a]-offsets[b])) <= .75 for a, b in combinations(group, 2)):
                    groups.append(group)
            if groups: break
        chosen = max(groups, key=lambda group: sum(estimates[i]['correlation_after'] for i in group))
        if len(prepared) > 1 and len(chosen) < 2:
            raise ValueError(f'{name} 不同区域位移不一致；可能存在局部运动或旋转，请选择稳定区域')
        accepted = [estimates[i] for i in chosen]
        dx, dy = np.median([[e['dx'], e['dy']] for e in accepted], axis=0)
        if dx == 0 and dy == 0:
            method = 'identity'
        else:
            matrix = np.float32([[1, 0, -dx], [0, 1, -dy]])
            composite[:, :, index] = cv2.warpAffine(src, matrix, (w, h), flags=cv2.INTER_LINEAR,
                                                   borderMode=cv2.BORDER_CONSTANT, borderValue=0)
            valid &= translation_support((h, w), dx, dy)
            method = 'native-region-phase-ecc'
        infos.append({'channel': name, 'dx': float(dx), 'dy': float(dy), 'method': method,
            'response': float(np.median([e['response'] for e in accepted])),
            'correlation_before': float(np.mean([e['correlation_before'] for e in accepted])),
            'correlation_after': float(np.mean([e['correlation_after'] for e in accepted])),
            'patch_estimates': estimates, 'patch_failures': failures,
            'consensus_patches': len(chosen)})
    # Translation support is rectangular. Avoid np.where(valid), whose two
    # int64 coordinate arrays would cost ~384 MB for a 24MP full mask.
    xs = np.flatnonzero(valid.any(axis=0)); ys = np.flatnonzero(valid.any(axis=1))
    if not len(xs) or not len(ys):
        raise ValueError('通道对齐后没有公共有效区域')
    x0, x1 = int(xs[0]), int(xs[-1]+1); y0, y1 = int(ys[0]), int(ys[-1]+1)
    def chroma(img):
        return np.maximum(cv2.absdiff(img[:, :, ref_index], img[:, :, (ref_index+1)%3]),
                          cv2.absdiff(img[:, :, ref_index], img[:, :, (ref_index+2)%3]))
    before = chroma(image); after = chroma(composite)
    heat = cv2.applyColorMap(np.uint8(np.minimum(after.astype(np.uint16)*2, 255)), cv2.COLORMAP_TURBO)
    heat[~valid] = (0, 0, 180)
    report = {'algorithm': 'native-region-phase-ecc-rgb-translation-v3', 'reference_channel': reference,
        'feature': feature, 'channel_transforms': infos, 'region_xyxy': rect, 'sampled_rectangles_xyxy': patches,
        'sampling': 'up to three native-pixel 512px patches; no resizing; full selected ROI when <=768px',
        'quality_check': 'ECC fits blur0.7 features; correlation checked on blur1.4 features; requested absolute gain or 20% remaining-error reduction',
        'identity_tolerance_px': .15,
        'minimum_supported_translation_px': .08,
        'valid_area_fraction': float(valid.mean()), 'suggested_crop_xywh': [x0, y0, x1-x0, y1-y0],
        'border': 'constant zero; only full bilinear support is valid; no reflected content',
        'mean_chroma_difference_before': float(before[valid].mean()),
        'mean_chroma_difference_after': float(after[valid].mean()),
        'limitations': ['Only global translation; no scale, rotation or radial chromatic aberration',
            'Shared edges are required; colour differences are not registration ground truth',
            'Sparse sampled regions can miss local motion; inspect the full image and valid mask']}
    result = (composite, heat, report)
    return (*result, np.uint8(valid)*255) if return_support else result
