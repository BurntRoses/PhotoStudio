"""Temporal photography compositing with explicit photometric safeguards.

Original local-first implementation, based on simple descriptive temporal
statistics. Neither mode claims to recover RAW linear radiance or missing detail.
"""
from __future__ import annotations

import cv2
import numpy as np
from .task_control import checkpoint


def _check(images: list[np.ndarray]) -> None:
    if len(images) < 2 or len({im.shape for im in images}) != 1:
        raise ValueError('时间序列至少需要两张同尺寸照片')
    for image in images:_check_frame(image)


def _luminance(image: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)


def _midtones(image: np.ndarray) -> float:
    gray = _luminance(image)
    # Sample a fixed fraction of a midtone distribution. Unlike global mean,
    # this is more resistant to isolated headlights / specular highlights.
    data = gray[(gray > 12) & (gray < 243)]
    return float(np.median(data)) if data.size > gray.size * .04 else float(np.median(gray))


def temporal_average(images: list[np.ndarray], *, exposure_match: str = 'off', colour_space: str = 'linear',
                     meter_region=(0.,0.,1.,1.),stripe_rows=128,valid_masks=None) -> tuple[np.ndarray, np.ndarray, dict]:
    """Numerically stable streaming-style Welford mean & variance.

    `relative` is *optional* because real day/night changes should not be
    normalized away without an explicit user decision.
    """
    _check(images)
    if exposure_match not in ('off', 'relative') or colour_space not in ('linear','srgb'):
        raise ValueError('不支持的时间序列曝光匹配模式')
    from .average_quality import measure,combine
    if valid_masks is not None and len(valid_masks)!=len(images):raise ValueError('时间平均几何有效掩膜与工作帧不一致')
    measurements=[measure(im,colour_space,meter_region,valid_mask=mask)
                  for im,mask in zip(images,valid_masks if valid_masks is not None else [None]*len(images))]
    return combine(iter(images),images[0].shape,measurements,exposure_match=exposure_match,
        colour_space=colour_space,stripe_rows=stripe_rows,valid_masks=valid_masks)


def _stationary_hot_pixels(images: list[np.ndarray], threshold: int) -> np.ndarray:
    """Conservative repeated sensor-hot-pixel estimate.

    Only near-saturated, spatially isolated pixels persistent in >=85% frames
    qualify. Real stationary point stars can also meet this condition, so this
    optional correction is off by default.
    """
    h,w = images[0].shape[:2]
    hits = np.zeros((h,w), np.uint16)
    for image in images:
        checkpoint('检查固定热像素')
        gray = _luminance(image)
        local = cv2.medianBlur(gray, 3)
        is_hot = (gray >= 250) & ((gray.astype(np.int16) - local.astype(np.int16)) > threshold)
        hits += is_hot.astype(np.uint16)
    return np.uint8(hits >= max(2, int(np.ceil(len(images)*.85)))) * 255


def startrail_max(images: list[np.ndarray], *, pixel_mode: str = 'luminance',
                  hot_pixel_filter: bool = False, hot_pixel_threshold: int = 100) -> tuple[np.ndarray, np.ndarray, dict]:
    """Fixed-frame lightness-composite; no celestial registration!

    In luminance mode, a single frame owns each pixel's BGR triplet.  Legacy
    channel-wise maxima may create unrealistic multi-frame false colours.
    """
    _check(images)
    if pixel_mode not in ('luminance','channel'):
        raise ValueError('不支持的亮值合成模式')
    if not 50 <= hot_pixel_threshold <= 200:
        raise ValueError('热像素判定阈值越界')
    hot = _stationary_hot_pixels(images, hot_pixel_threshold) if hot_pixel_filter else np.zeros(images[0].shape[:2], np.uint8)
    winner = np.zeros(images[0].shape[:2], np.uint16)
    combined = images[0].copy()
    lum_max = _luminance(combined)
    for i, img in enumerate(images[1:], start=1):
        checkpoint(f'固定机位亮值合成 {i+1}/{len(images)}')
        if pixel_mode == 'channel':
            combined = np.maximum(combined, img)
        else:
            lum = _luminance(img)
            better = lum > lum_max
            combined[better] = img[better]
            lum_max[better] = lum[better]
            winner[better] = i
    if hot_pixel_filter and hot.any():
        # Median interpolation is deliberately constrained to identified hot
        # pixels, avoiding global star/meteor damage.
        interpolation = cv2.medianBlur(combined, 3)
        combined[hot > 0] = interpolation[hot > 0]
    brightness = [_midtones(im) for im in images]
    report = {
        'algorithm': 'luminance-winner-max' if pixel_mode == 'luminance' else 'channelwise-max',
        'frames':len(images), 'pixel_mode':pixel_mode,
        'hot_pixel_filter':bool(hot_pixel_filter), 'persistent_hot_pixels':int(np.count_nonzero(hot)),
        'midtone_luminance':[round(v,3) for v in brightness],
        'large_brightness_spread':bool(max(brightness)-min(brightness)>32),
        'warning':'Do not align star-trail frames to stars. Persistent bright 1-pixel stars may be mistaken for hot pixels if filtering is enabled.',
    }
    return combined, hot, report


def sequence_stream_from_paths(paths, *, read_image, max_edge: int, size_match: bool,
                               mode: str, exposure_match: str = 'off',
                               pixel_mode: str = 'luminance', hot_pixel_filter: bool = False,
                               hot_pixel_threshold: int = 100, colour_space: str = 'linear',
                               meter_region=(0.,0.,1.,1.),stripe_rows=128):
    """Low-memory disk-backed sequence processing; never keeps all frames resident.

    A decoded geometry/metering pass precedes accumulation. A true size match
    additionally meters the final crop/resample, never the discarded borders.
    """
    if mode not in ('average','max'):
        raise ValueError('仅时间平均/星轨可直接逐帧计算')
    if len(paths)<2:
        raise ValueError('至少需要两张照片')
    if colour_space not in ('linear','srgb') or exposure_match not in ('off','relative') or pixel_mode not in ('luminance','channel'):
        raise ValueError('不支持的时间序列参数')
    if not 50<=hot_pixel_threshold<=200:
        raise ValueError('热像素阈值越界')
    from .average_quality import measure,combine
    shapes=[];measurements=[]
    for path in paths:
        checkpoint('检查序列尺寸与测光')
        img=read_image(path,max_edge)
        _check_frame(img)
        shapes.append(img.shape)
        measurements.append(measure(img,colour_space,meter_region) if mode=='average' else _midtones(img))
        del img
    from .size_matching import size_plan
    (width,height),size_meta=size_plan(shapes,enabled=size_match)

    def frames():
        for path in paths:
            checkpoint('读取序列工作帧')
            yield _match_frame(read_image(path,max_edge),(height,width))

    # Same-size photographs need only geometry/metering and accumulation reads.
    # After a real size match, meter the actual cropped/resampled pixels instead.
    if size_meta['size_matched']:
        measurements=[measure(im,colour_space,meter_region) if mode=='average' else _midtones(im) for im in frames()]
    if mode=='average':
        output,extra,report=combine(frames(),(height,width,3),measurements,exposure_match=exposure_match,
            colour_space=colour_space,stripe_rows=stripe_rows)
    else:
        mids=measurements
        counts=np.zeros((height,width),np.uint16) if hot_pixel_filter else None
        best_luma=None; output=None
        for img in frames():
            if counts is not None:
                gray=_luminance(img); med=cv2.medianBlur(gray,3)
                hits=(gray>=250)&(gray.astype(np.int16)-med.astype(np.int16)>hot_pixel_threshold)
                counts+=hits.astype(np.uint16)
            if output is None:
                output=img.copy()
                best_luma=_luminance(img)
            elif pixel_mode=='channel':
                np.maximum(output,img,out=output)
            else:
                candidate=_luminance(img)
                replace=candidate>best_luma
                output[replace]=img[replace]
                best_luma[replace]=candidate[replace]
        extra=np.uint8(counts>=max(2,int(np.ceil(len(paths)*.85))))*255 if counts is not None else np.zeros((height,width),np.uint8)
        if np.any(extra):
            smoothed=cv2.medianBlur(output,3)
            output[extra>0]=smoothed[extra>0]
        report={'algorithm':'luminance-max-stream' if pixel_mode=='luminance' else 'channelwise-max-stream',
                'frames':len(paths),'pixel_mode':pixel_mode,'hot_pixel_filter':bool(hot_pixel_filter),
                'persistent_hot_pixels':int(np.count_nonzero(extra)),
                'midtone_luminance':[round(v,3) for v in mids],
                'large_brightness_spread':bool(max(mids)-min(mids)>32),
                'warning':'Keep camera-fixed coordinates; optional hot-pixel filtering can affect 1-pixel stars.'}
    report.update(size_meta)
    report['memory_strategy']='disk-sequential-single-frame'
    return output,extra,report


def _check_frame(im: np.ndarray):
    if im.dtype != np.uint8 or im.ndim != 3 or im.shape[2] != 3 or min(im.shape[:2])<1:
        raise ValueError('当前序列合成只支持 8-bit BGR 图像')


def _match_frame(im: np.ndarray, target: tuple[int,int]) -> np.ndarray:
    from .size_matching import match_frame
    return match_frame(im,(target[1],target[0]))
