"""PhotoStudio Cycle 07: conservative tonal workflows and diagnostics.

Original CPU implementations built around OpenCV CLAHE and conventional temporal
order statistics / asinh luminance mapping. Linear RGB stretching is separate
from the compatible 8-bit BGR display pipeline.
"""
from __future__ import annotations

import numpy as np
import cv2


def _bgr8(image: np.ndarray) -> None:
    if (not isinstance(image, np.ndarray) or image.dtype != np.uint8 or
        image.ndim != 3 or image.shape[2] != 3 or min(image.shape[:2]) < 2):
        raise ValueError('当前模块仅支持有效的 8-bit BGR 照片')


def dark_stack(images, *, mode: str = 'source', robust: str = 'off', frame_count: int | None = None,
               threshold: int = 20, stripe_rows: int = 128, return_details: bool = False,valid_masks=None):
    """Exact source ranks; optional spatially isolated second-rank replacement."""
    from .dark_quality import reduce_dark
    return reduce_dark(images,mode=mode,robust=robust,frame_count=frame_count,threshold=threshold,
        stripe_rows=stripe_rows,return_details=return_details,valid_masks=valid_masks)


def dark_stream_from_paths(paths, *, read_image, max_edge: int, size_match: bool,
                           mode: str='source', robust: str='off', threshold: int=20, return_details: bool=False):
    """Disk-sequential temporal order statistics: constant frame count memory.

    Size probe still decodes one frame at a time, but never calls _load_all.
    """
    from .sequence_quality import _match_frame
    if len(paths) < 2:
        raise ValueError('暗值合成至少需要两张照片')
    if robust != 'off' and len(paths) < 3:
        raise ValueError('第二暗值保护至少需要三张照片')
    shapes=[]
    for path in paths:
        img=read_image(path,max_edge)
        _bgr8(img)
        shapes.append(img.shape)
        del img
    from .size_matching import size_plan
    try:
        (w,h),size_meta=size_plan(shapes,enabled=size_match)
    except ValueError as exc:
        raise ValueError(str(exc).replace('长宽比','宽高比')) from exc
    def frames():
        for path in paths:
            im=read_image(path,max_edge)
            yield _match_frame(im,(h,w)) if im.shape[:2]!=(h,w) else im
    # Generator is consumed incrementally; dark_stack takes an iterator too.
    data = dark_stack(frames(), mode=mode, robust=robust, frame_count=len(paths),threshold=threshold,return_details=return_details)
    report=data[3]
    report.update({'memory_strategy':'disk-sequential-constant-frame-count',
                   **size_meta})
    return data


def enhance_local_contrast(image:np.ndarray, *, clip:float=2., grid:int=8,
                           mix:float=.75, shadow_protect:float=.6):
    """Noise-aware base-layer CLAHE; preserve linear RGB chromaticity."""
    from .contrast_quality import enhance_contrast
    return enhance_contrast(image,clip=clip,grid=grid,mix=mix,shadow_protect=shadow_protect)


def astro_asinh_linear(rgb:np.ndarray, *, strength:float=8., black_point:float=0.,
                       highlight_protect:float=.7, normalization:str='off'):
    from .astro_stretch_quality import stretch_linear
    return stretch_linear(rgb,strength=strength,black_point=black_point,highlight_protect=highlight_protect,normalization=normalization)


def astro_asinh_luminance(image:np.ndarray, *, strength:float=8., black_point:float=0.,highlight_protect:float=.7):
    """Compatible gamma-code input; no claim that displayed photos are linear."""
    _bgr8(image)
    rgb=image[...,::-1].astype(np.float32)/255
    out,gain,report=astro_asinh_linear(rgb,strength=strength,black_point=black_point,highlight_protect=highlight_protect)
    output=np.uint8(np.clip(out[...,::-1]*255+.5,0,255))
    before=rgb@np.float32([.2126,.7152,.0722]);after=output[...,::-1].astype(np.float32)@np.float32([.2126,.7152,.0722])/255
    report.update(algorithm='luminance-coupled-asinh-display-stretch',
        histogram_before_32=np.histogram(before,bins=32,range=(0,1))[0].astype(int).tolist(),
        histogram_after_32=np.histogram(after,bins=32,range=(0,1))[0].astype(int).tolist(),
        limitations='8-bit gamma-code stretch, not linear photometry; cannot recover quantized/saturated signal; common gamut rescale may flatten colour ramps')
    return output,gain,report
