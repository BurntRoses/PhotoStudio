"""Time-sequence processing for PhotoStudio (original, 8-bit SDR implementation).

Separates capture order, luminance trends and video encoding from UI/workflow.
Does not claim RAW-linear exposure correction or true camera motion stabilization.
"""
from __future__ import annotations

import csv
import json
import math
import re
from pathlib import Path
from typing import Callable, Sequence

import cv2
import numpy as np
from PIL import Image


def _natural_key(name: str):
    return tuple((0, int(part)) if part.isdecimal() else (1, part.casefold())
                 for part in re.split(r'(\d+)', name))


def _exif_time(path: Path) -> str | None:
    try:
        with Image.open(path) as image:
            tags = image.getexif()
            # DateTimeOriginal usually lives in the nested Exif IFD. Pillow's
            # top-level mapping alone misses it in real camera JPEG/TIFF files.
            detail = tags.get_ifd(34665) if tags.get(34665) else {}
            stamp = detail.get(36867) or tags.get(36867) or tags.get(306)
            if stamp and re.fullmatch(r'\d{4}:\d\d:\d\d \d\d:\d\d:\d\d', str(stamp)):
                from datetime import datetime
                datetime.strptime(str(stamp), '%Y:%m:%d %H:%M:%S')
                subsecond = str(detail.get(37521) or tags.get(37521) or '').strip()
                return str(stamp) + ('.'+subsecond if subsecond.isdecimal() else '')
    except Exception:
        pass
    return None


def order_sequence(paths: Sequence[Path], mode: str = 'import') -> tuple[list[Path], dict]:
    """Sort explicitly; app's 0000_original upload prefix preserves import order."""
    if mode not in {'import', 'natural', 'exif'}:
        raise ValueError('序列排序方式必须为 import / natural / exif')
    items = list(paths)
    stamps = [_exif_time(p) for p in items]
    def instant(stamp):
        if stamp is None:return None
        whole,_,fraction=stamp.partition('.')
        # Canonical decimal precision: EXIF .1, .10 and .100 name the same
        # instant. Keep raw metadata for display and stable import-order ties.
        return whole,fraction.rstrip('0')
    instants=[instant(stamp) for stamp in stamps]
    if mode == 'exif':
        if any(s is None for s in stamps):
            raise ValueError('有照片缺少可用 EXIF 拍摄时间，请选导入顺序或自然文件名排序')
        indices = sorted(range(len(items)), key=lambda i: instants[i])
    elif mode == 'natural':
        indices = sorted(range(len(items)), key=lambda i: _natural_key(re.sub(r'^\d+_', '', items[i].name)))
    else:
        # Uploaded photo names begin with a padded index; direct CLI files may not.
        indices = list(range(len(items)))
    return [items[i] for i in indices], {
        'order_mode': mode, 'files_in_order': [items[i].name for i in indices],
        'timestamps': [stamps[i] for i in indices],
        'missing_exif_count': sum(s is None for s in stamps),
        'duplicate_capture_times': sum(s is not None for s in instants)-len({s for s in instants if s is not None}),
    }


def _verify_frame(img: np.ndarray) -> None:
    if img.dtype != np.uint8 or img.ndim != 3 or img.shape[2] != 3:
        raise ValueError('时间序列算法仅支持 8 位 BGR 照片')
    if min(img.shape[:2]) < 16:
        raise ValueError('视频帧宽高至少为 16 像素')


def _match_frame(img: np.ndarray, size: tuple[int, int], *, enable: bool) -> np.ndarray:
    """Small aspect-drift center crop and resample, never deform unboundedly."""
    _verify_frame(img)
    w, h = size
    oh, ow = img.shape[:2]
    if (ow, oh) == size:
        return img
    if not enable:
        raise ValueError('照片尺寸不同且已关闭自动尺寸匹配')
    if abs((ow / oh) / (w / h) - 1) > .04:
        raise ValueError('画面长宽比差异超过 4%，无法安全匹配尺寸')
    if ow / oh > w / h:
        cw = max(1, int(round(oh * w / h))); left = (ow-cw)//2
        img = img[:, left:left+cw]
    else:
        ch = max(1, int(round(ow * h / w))); top = (oh-ch)//2
        img = img[top:top+ch, :]
    return cv2.resize(img, size, interpolation=cv2.INTER_AREA if img.shape[1] > w else cv2.INTER_LINEAR)


def _read_template(paths: Sequence[Path], reader: Callable, max_edge: int) -> tuple[int, int]:
    ref = reader(paths[0], max_edge)
    _verify_frame(ref)
    return (ref.shape[1], ref.shape[0])


def _source_frames(paths: Sequence[Path], reader: Callable, max_edge: int, size_match: bool,
                   size: tuple[int, int]):
    for path in paths:
        image = reader(path, max_edge)
        yield _match_frame(image, size, enable=size_match)


def slice_sequence(images: Sequence[np.ndarray], *, direction='vertical', feather=0.0,
                   colour_space='linear', return_plan=False, valid_masks=None, return_support=False):
    """Normalized adjacent-source seams with a proportional, uncapped radius."""
    from .time_composite import plan_axis,render_plan,validate_frames,valid_masks as normalize_masks
    validate_frames(images)
    h,w=images[0].shape[:2]
    length=w if direction=='vertical' else h
    plan=plan_axis(length,len(images),kind='timeslice',direction=direction,feather=feather)
    masks=normalize_masks(images,valid_masks)
    result,support,geometry=render_plan(images,plan,colour_space=colour_space,masks=masks,return_support=True)
    # Retain the historical nominal band diagnostic for old consumers.
    bands=np.searchsorted(plan['boundaries'][1:-1],np.arange(length),side='right')
    index=np.uint8(bands*255/max(1,len(images)-1))
    indexmap=np.broadcast_to(index[None,:] if plan['axis']=='x' else index[:,None],(h,w)).copy()
    report={k:v for k,v in plan.items() if k not in {'lower','upper','alpha'}}
    report.update(algorithm='normalized-adjacent-time-slice',colour_space=colour_space,
        weight_sum=1.,maximum_sources_per_pixel=2,
        warning='Movement across slice boundaries can ghost; inspect original-size candidate. Working display RGB only.')
    report.update(geometry)
    values=(result,indexmap,report,plan) if return_plan else (result,indexmap,report)
    return (*values,support) if return_support else values


def _log_luminance(im: np.ndarray, roi: float = .6) -> float:
    """Robust luminance from central ROI with highlight/shadow trimming."""
    _verify_frame(im)
    h,w=im.shape[:2]; cy,cx=h//2,w//2
    y1,y2=max(0,int(cy-h*roi/2)),min(h,int(cy+h*roi/2))
    x1,x2=max(0,int(cx-w*roi/2)),min(w,int(cx+w*roi/2))
    gray=cv2.cvtColor(im[y1:y2:2,x1:x2:2],cv2.COLOR_BGR2GRAY)
    values=gray[(gray>8)&(gray<247)]
    if values.size<.08*gray.size:
        values=gray.ravel()
    return float(np.log2(max(1.,np.median(values))))


from .temporal_math import deflicker_curve, _rolling_robust


def render_luminance_graph(report: dict, size=(880,310), *, labels=('measured','trend','corrected')) -> np.ndarray:
    w,h=size
    canvas=np.full((h,w,3),(27,29,32),np.uint8)
    keys=['input_log2','target_log2','output_log2_predicted']
    curves=[np.asarray(report[k],np.float64) for k in keys]
    lo=float(min(np.min(v) for v in curves));hi=float(max(np.max(v) for v in curves))
    span=max(.2,hi-lo);lo-=span*.12;hi+=span*.12
    colors=[(165,151,135),(90,185,230),(112,211,138)]
    for vals,col in zip(curves,colors):
        points=np.int32([(round(35+i*(w-70)/max(1,len(vals)-1)),
                          round(h-35-(v-lo)*(h-75)/(hi-lo))) for i,v in enumerate(vals)])
        if len(points)>1:cv2.polylines(canvas,[points],False,col,2,cv2.LINE_AA)
    for i,(col,key) in enumerate(zip(colors,labels)):
        x=36+i*175;cv2.line(canvas,(x,17),(x+22,17),col,3,cv2.LINE_AA)
        cv2.putText(canvas,key,(x+27,22),cv2.FONT_HERSHEY_SIMPLEX,.45,(222,225,230),1,cv2.LINE_AA)
    return canvas


def frame_timeline(paths: Sequence[Path], *, ordered: dict, luminance: Sequence[float] | None=None,
                   correction_ev: Sequence[float] | None=None, report_path: Path) -> None:
    with report_path.open('w',newline='',encoding='utf-8-sig') as f:
        writer=csv.writer(f)
        writer.writerow(['frame','filename','timestamp_exif','log2_median_luminance','correction_ev'])
        for i,p in enumerate(paths):
            writer.writerow([i,p.name,ordered['timestamps'][i] or '',
                             '' if luminance is None else f'{luminance[i]:.6f}',
                             '' if correction_ev is None else f'{correction_ev[i]:.6f}'])


def video_plan(shapes, *, size_match=True):
    from .size_matching import size_plan
    (w,h),meta=size_plan(shapes,enabled=size_match)
    evenw=w-w%2;evenh=h-h%2
    if min(evenw,evenh)<16:raise ValueError('视频帧尺寸不足 16 px')
    return (w,h),{'size':[evenw,evenh],'source_size':[w,h],
        'even_crop_rect':[0,0,evenw,evenh],**meta}


def prepare_video_frame(image,size,*,correction_ev=None,correction_space='srgb'):
    from .size_matching import match_frame
    _verify_frame(image)
    image=match_frame(image,size)
    if correction_ev is not None:
        from .temporal_exposure import correct_exposure
        image=correct_exposure(image,float(correction_ev),colour_space=correction_space)
    w,h=size
    return image[:h-h%2,:w-w%2]


def encode_sequence(paths: Sequence[Path], dest: Path, *, read_image: Callable,
                    max_edge: int, fps: int, size_match=True, correction_ev: Sequence[float] | None=None,
                    aligned_images: Sequence[np.ndarray] | None=None,
                    correction_space='srgb', frame_shapes=None) -> dict:
    """Frame-by-frame MP4 writer, with temporary file removed on failure."""
    if type(fps) is not int or not 1 <= fps <= 120:
        raise ValueError('视频帧率应为 1–120 fps')
    try:
        import imageio.v2 as imageio
    except ImportError as exc:
        raise ValueError('需要 imageio、imageio-ffmpeg 才能生成 MP4') from exc
    if correction_ev is not None and len(correction_ev)!=len(paths):
        raise ValueError('校正曲线长度与帧数不一致')
    if aligned_images is not None and len(aligned_images)!=len(paths):
        raise ValueError('已对齐序列长度与路径数不一致')
    # Inspect dimensions once, then stream into a common size without enlarging
    # later frames to the first frame's dimensions.
    shapes=frame_shapes
    if shapes is None:
        shapes=[]
        for i,path in enumerate(paths):
            candidate=aligned_images[i] if aligned_images is not None else read_image(path,max_edge)
            _verify_frame(candidate);shapes.append(candidate.shape)
    elif len(shapes)!=len(paths):
        raise ValueError('已检查帧尺寸数量与序列不一致')
    size,size_meta=video_plan(shapes,size_match=size_match)
    tmp=dest.with_name(dest.stem+'.part.mp4')
    tmp.unlink(missing_ok=True)
    count=0;writer=None
    try:
        from .video_colour import output_parameters,inspect_first_frame,CONTRACT
        with imageio.get_writer(str(tmp),fps=fps,codec='libx264',quality=8,macro_block_size=2,
                                ffmpeg_log_level='error',output_params=output_parameters()) as writer:
            for i,path in enumerate(paths):
                from .task_control import checkpoint
                checkpoint(f'编码序列 {i+1}/{len(paths)}')
                img = aligned_images[i] if aligned_images is not None else read_image(path,max_edge)
                img=prepare_video_frame(img,size,correction_ev=None if correction_ev is None else correction_ev[i],
                                        correction_space=correction_space)
                writer.append_data(cv2.cvtColor(img,cv2.COLOR_BGR2RGB))
                count+=1
        if not tmp.exists() or tmp.stat().st_size==0:
            raise ValueError('视频编码未生成有效 MP4 文件')
        actual_colour=inspect_first_frame(tmp)
        from .task_control import checkpoint
        checkpoint('发布已核验视频')
        tmp.replace(dest)
    except Exception:
        # imageio's Writer.__exit__ deliberately skips close on exceptions.
        # Stop/join ffmpeg before unlinking, or its late output can recreate the
        # partial MP4 after cancellation cleanup has already completed.
        if writer is not None:
            try:writer.close()
            except Exception:pass
        tmp.unlink(missing_ok=True)
        raise
    return {'frames':count,'fps':fps,'duration_seconds':round(count/fps,4),
            **size_meta,
            'colour':dict(CONTRACT),'verified_first_frame_colour':actual_colour,
            'encoding':'h264/yuv420p','frame_loading':'disk-sequential' if aligned_images is None else 'aligned-memory'}
