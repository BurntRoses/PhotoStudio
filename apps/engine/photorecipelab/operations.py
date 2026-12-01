"""CPU-first image workflow implementations.

These implementations are intentionally conservative. The goal is a useful local
photography workstation, not a replacement for calibrated RAW or specialised
astrophotography software.
"""
from __future__ import annotations

import json
import math
import os
import platform
import shutil
import subprocess
import zipfile
from pathlib import Path
from typing import Callable

import cv2
import numpy as np
from PIL import Image, ImageOps
from .task_control import checkpoint, WorkflowCancelled
from .process_control import run_process
from .image_io import imwrite

RAW_EXTENSIONS = {".nef", ".nrw", ".cr2", ".cr3", ".arw", ".dng", ".raf", ".orf", ".rw2", ".pef"}
IMAGE_EXTENSIONS = RAW_EXTENSIONS | {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".webp", ".bmp", ".fits", ".fit", ".fts"}


class WorkflowError(RuntimeError):
    """A user-actionable workflow error."""


def colmap_binary():
    configured = os.environ.get('PRL_COLMAP')
    if configured:
        path = Path(configured).expanduser()
        return str(path.resolve()) if path.is_file() and os.access(path, os.X_OK) else None
    executable = shutil.which('colmap')
    if not executable and platform.system() == 'Darwin':
        for candidate in (Path('/opt/homebrew/bin/colmap'), Path('/usr/local/bin/colmap')):
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return str(candidate)
    return executable


def _decode_image_uncached(path: Path, max_edge: int = 3200) -> np.ndarray:
    if path.suffix.lower() in RAW_EXTENSIONS:
        try:
            import rawpy  # type: ignore
        except ImportError as exc:
            raise WorkflowError("RAW 输入需要安装可选依赖：pip install rawpy。原始照片未被修改。") from exc
        try:
            with rawpy.imread(str(path)) as raw:
                rgb = raw.postprocess(output_bps=8, use_camera_wb=True, no_auto_bright=True)
        except Exception as exc:
            raise WorkflowError(f"无法解码 RAW 文件 {path.name}: {exc}") from exc
        bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    elif path.suffix.lower() in {'.fits','.fit','.fts'}:
        from .editing import read_working, linear_to_srgb
        rgb,_=read_working(path,max_edge)
        bgr=np.uint8(np.clip(linear_to_srgb(rgb)*255+.5,0,255))[...,::-1].copy()
    else:
        try:
            with Image.open(path) as im:
                if im.width*im.height > 100_000_000:
                    raise WorkflowError('图像超过 100 MP，请先缩小尺寸')
                color_managed = bool(im.info.get('icc_profile')) or path.suffix.lower() in {'.tif','.tiff'}
                if path.suffix.lower() == '.png':
                    with path.open('rb') as handle:
                        header = handle.read(25)
                    color_managed |= len(header) == 25 and header[24] == 16
                if not color_managed:
                    rgb = np.asarray(ImageOps.exif_transpose(im).convert("RGB"))
            if color_managed:
                # Pillow's RGB conversion clips 16-bit gray TIFF instead of
                # scaling its range, and ignores embedded RGB colour profiles.
                from .editing import read_working, linear_to_srgb
                working, _ = read_working(path, max_edge)
                rgb = np.uint8(np.clip(linear_to_srgb(working)*255+.5,0,255))
        except Exception as exc:
            raise WorkflowError(f"无法读取图片 {path.name}: {exc}") from exc
        bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    h, w = bgr.shape[:2]
    if max_edge > 0 and max(h, w) > max_edge:
        scale = max_edge / max(h, w)
        bgr = cv2.resize(bgr, (max(1, round(w * scale)), max(1, round(h * scale))), interpolation=cv2.INTER_AREA)
    return bgr


def read_image(path: Path, max_edge: int = 3200) -> np.ndarray:
    """Shared, opt-in content-addressed decoded source cache across workflows."""
    checkpoint(f'读取素材 · {path.name}')
    from .decode_cache import read_cached
    image = read_cached(path, max_edge, _decode_image_uncached)
    checkpoint('执行图像处理')
    return image


def _check_same_shape(images: list[np.ndarray]) -> None:
    if len({a.shape for a in images}) > 1:
        raise WorkflowError("输入照片的宽高或方向不一致。请先统一裁切/方向，或使用三维/全景类工作流。")


def _write(path: Path, img: np.ndarray) -> Path:
    checkpoint(f'写入输出 · {path.name}')
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        if not imwrite(path, img):
            raise WorkflowError(f"无法写入结果: {path.name}")
    except (OSError, cv2.error) as exc:
        raise WorkflowError(f"无法写入结果: {path.name}") from exc
    return path


def _estimate_ecc_motion(reference: np.ndarray, current: np.ndarray) -> np.ndarray:
    if current.shape != reference.shape:
        raise WorkflowError("图像尺寸不一致，不能执行自动对齐")
    h, w = reference.shape[:2]
    scale = min(1.0, 900 / max(h, w))
    size = (max(32, round(w * scale)), max(32, round(h * scale)))

    def gray(img: np.ndarray) -> np.ndarray:
        return cv2.GaussianBlur(cv2.resize(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), size), (5, 5), 0).astype(np.float32) / 255.0

    motion = np.eye(2, 3, dtype=np.float32)
    try:
        _, motion = cv2.findTransformECC(
            gray(reference), gray(current), motion, cv2.MOTION_EUCLIDEAN,
            (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 70, 1e-5)
        )
    except cv2.error as exc:
        raise WorkflowError("图像自动配准失败：可能包含大幅视角变化、运动物体或缺乏重叠纹理。") from exc
    motion[:, 2] /= scale
    return motion


def _estimate_phase_motion(reference: np.ndarray, current: np.ndarray) -> np.ndarray:
    h, w = reference.shape[:2]
    scale = min(1.0, 1024 / max(h, w))
    size = (max(32, round(w * scale)), max(32, round(h * scale)))
    gray = lambda im: cv2.resize(cv2.cvtColor(im, cv2.COLOR_BGR2GRAY), size).astype(np.float32)
    a, b = gray(reference), gray(current)
    window = cv2.createHanningWindow(size, cv2.CV_32F)
    (dx, dy), confidence = cv2.phaseCorrelate(a, b, window)
    if not np.isfinite([dx, dy, confidence]).all() or abs(dx) > size[0] * .3 or abs(dy) > size[1] * .3:
        raise WorkflowError("主体位移过大，无法可靠自动对齐；请先裁切至同一主体。")
    return np.float32([[1, 0, -dx / scale], [0, 1, -dy / scale]])


def _warp_with_mask(image: np.ndarray, motion: np.ndarray, size: tuple[int, int], inverse: bool = True) -> tuple[np.ndarray, np.ndarray]:
    w, h = size
    flags_img = cv2.INTER_LINEAR | (cv2.WARP_INVERSE_MAP if inverse else 0)
    flags_mask = cv2.INTER_LINEAR | (cv2.WARP_INVERSE_MAP if inverse else 0)
    aligned = cv2.warpAffine(image, motion, (w, h), flags=flags_img,
                             borderMode=cv2.BORDER_CONSTANT, borderValue=(0, 0, 0))
    support = cv2.warpAffine(np.ones(image.shape[:2], np.float32), motion, (w, h),
                          flags=flags_mask, borderMode=cv2.BORDER_CONSTANT, borderValue=0)
    mask = np.uint8(support >= 1. - 1e-6) * 255
    return aligned, mask



def _align_ecc(reference: np.ndarray, current: np.ndarray) -> np.ndarray:
    motion = _estimate_ecc_motion(reference, current)
    aligned, _ = _warp_with_mask(current, motion, (reference.shape[1], reference.shape[0]), inverse=True)
    return aligned


def _phase_align(reference: np.ndarray, current: np.ndarray) -> np.ndarray:
    motion = _estimate_phase_motion(reference, current)
    aligned, _ = _warp_with_mask(current, motion, (reference.shape[1], reference.shape[0]), inverse=False)
    return aligned


def _crop_to_intersection(images: list[np.ndarray], masks: list[np.ndarray]) -> tuple[list[np.ndarray], tuple[int, int, int, int]]:
    """Largest aspect-preserving rectangle wholly inside common support.

    Search its position as well as its size: a centered crop needlessly loses
    twice the border width for a one-sided translation. Integral sums keep the
    search independent of the number of photographs and exclude rotated corners.
    """
    common = np.logical_and.reduce([m > 0 for m in masks])
    h, w = common.shape
    if common.all():
        return images, (0, 0, w, h)
    integral = cv2.integral(np.uint8(~common), sdepth=cv2.CV_32S)
    def bounds(factor: float):
        cw = max(1, int(w * factor)); ch = max(1, int(h * factor))
        invalid = (integral[ch:, cw:] - integral[:-ch, cw:] -
                   integral[ch:, :-cw] + integral[:-ch, :-cw])
        possible = invalid == 0
        rows = np.flatnonzero(possible.any(axis=1))
        if not len(rows):
            return None
        y = int(rows[np.argmin(np.abs(rows - (h-ch)/2))])
        columns = np.flatnonzero(possible[y])
        x = int(columns[np.argmin(np.abs(columns - (w-cw)/2))])
        return x, y, cw, ch
    low,high=0.0,1.0
    rect = None
    for _ in range(16):
        mid=(low+high)/2
        candidate = bounds(mid)
        if candidate is not None:
            low, rect = mid, candidate
        else:
            high = mid
    if rect is None or rect[2]*rect[3]<.35*w*h:
        raise WorkflowError('自动裁剪匹配后有效区域过小，请关闭自动裁剪或重新拍摄。')
    x, y, cw, ch = rect
    return [img[y:y+ch,x:x+cw] for img in images], rect


def _normalize_image_sizes(images: list[np.ndarray]) -> tuple[list[np.ndarray], dict]:
    """Size matching only for nearly identical aspect ratios (max 4% drift).

    Center cropping does not resolve strong perspective or focal-length changes;
    geometric alignment must still succeed separately.
    """
    from .size_matching import size_plan, match_frame
    try:
        size,meta=size_plan([im.shape for im in images])
        return [match_frame(im,size) for im in images],meta
    except ValueError as exc:
        raise WorkflowError(str(exc)) from exc


def _load_all_uncached(paths: list[Path], max_edge: int, align_mode: str = 'none', auto_crop: bool = False, size_match: bool = True, *, reference_index=None, with_masks=False):
    center=len(paths)//2 if reference_index is None else reference_index
    if isinstance(center,bool) or not isinstance(center,(int,np.integer)) or not 0<=center<len(paths):
        raise WorkflowError('参考帧序号超出输入范围')
    _enforce_burst_memory_budget(paths, max_edge, limit_pixels=240_000_000)
    images = []
    loaded_pixels = 0
    for index, path in enumerate(paths):
        image = read_image(path, max_edge)
        checkpoint(f'解码素材 {index+1}/{len(paths)}')
        loaded_pixels += image.shape[0] * image.shape[1]
        if loaded_pixels > 240_000_000:
            raise WorkflowError('照片序列占用内存过大，请在输出设置中选择 1600 px，或分批处理。')
        images.append(image)
    if size_match:
        images, meta = _normalize_image_sizes(images)
    else:
        _check_same_shape(images)
        meta = {'size_matched': False}
    meta.update({'aligned': False, 'cropped': False})
    meta['reference_index']=int(center)
    meta['registered_size']=list(images[center].shape[1::-1])
    if align_mode == 'none':
        return (images,meta,[None]*len(images)) if with_masks else (images,meta)
    base = images[center]
    h, w = base.shape[:2]
    aligned: list[np.ndarray] = []
    masks: list[np.ndarray] = []
    for index, img in enumerate(images):
        checkpoint(f'配准 {index+1}/{len(images)}')
        if img is base:
            aligned.append(img)
            masks.append(np.full((h, w), 255, np.uint8))
            if align_mode == 'auto':
                meta.setdefault('registration', []).append({'frame': index, 'method': 'reference', 'similarity_after': 1., 'coverage': 1.})
            continue
        if align_mode == 'auto':
            from .advanced import _align_pair
            try:
                out, mask, diagnostic = _align_pair(base, img, 'auto')
            except WorkflowError as exc:
                raise WorkflowError(f'{paths[index].name}：{exc}。请检查此帧的清晰度、曝光及重叠区域，移出异常帧后重试。') from exc
            meta.setdefault('registration', []).append({'frame': index, **diagnostic})
            aligned.append(out)
            masks.append(mask)
            continue
        motion = _estimate_phase_motion(base, img) if align_mode == 'phase' else _estimate_ecc_motion(base, img)
        if align_mode == 'ecc' and (np.max(np.abs(motion[:, :2] - np.eye(2))) < .0003
                                    and np.max(np.abs(motion[:, 2])) < .15):
            # Ignore numerical subpixel jitter to avoid unnecessary 1 px edge loss.
            out, mask = img, np.full((h, w), 255, np.uint8)
        else:
            out, mask = _warp_with_mask(img, motion, (w, h), inverse=(align_mode != 'phase'))
        aligned.append(out)
        masks.append(mask)
    checkpoint('执行图像处理')
    images = aligned
    meta['aligned'] = True
    if auto_crop:
        images, rect = _crop_to_intersection(images, masks)
        meta['cropped'] = True
        meta['crop_rect'] = rect
        # Every cropped pixel has full interpolation support in every frame.
        masks=[None]*len(images)
    elif with_masks:
        masks=[None if np.all(mask==255) else mask for mask in masks]
    return (images,meta,masks) if with_masks else (images,meta)


def _load_all(paths: list[Path], max_edge: int, align_mode: str = 'none', auto_crop: bool = False, size_match: bool = True, *, reference_index=None, with_masks=False):
    """Alignment and its masks can be reused across compatible modules."""
    if reference_index is not None and (isinstance(reference_index,bool)
            or not isinstance(reference_index,(int,np.integer)) or not 0<=reference_index<len(paths)):
        raise WorkflowError('参考帧序号超出输入范围')
    from .geometry_cache import get_registered
    return get_registered(paths,max_edge,align_mode,auto_crop,size_match,
             lambda: _load_all_uncached(paths,max_edge,align_mode,auto_crop,size_match,
                 reference_index=reference_index,with_masks=with_masks),
             reference_index=reference_index,with_masks=with_masks)


def _background_stack(paths,dest,max_edge,*,auto_align=False,auto_crop=False,size_match=True,
                      threshold=24,mode='robust',noise_model='adaptive',stage='render'):
    import tempfile
    import tifffile
    from .background_quality import DiskFrame
    from .scene_quality import background_median
    from .background_review import save_preview
    if stage not in {'preview','render'}:raise WorkflowError('背景处理阶段无效')
    reference_index=len(paths)//2
    masks=None
    try:
        if auto_align:
            images,meta,masks=_load_all(paths,max_edge,align_mode='auto',auto_crop=auto_crop,size_match=size_match,with_masks=True)
            reference=images[reference_index]
            result,occupancy,agreement,report,support=background_median(images,threshold=threshold,mode=mode,noise_model=noise_model,return_support=True,valid_masks=masks)
            strategy='registered arrays; geometry capacity limit applies';required=0
        else:
            from .size_matching import size_plan,match_frame
            shapes=[]
            for i,path in enumerate(paths):
                checkpoint(f'检查背景素材 {i+1}/{len(paths)}')
                image=read_image(path,max_edge);shapes.append(image.shape)
            (w,h),size_meta=size_plan(shapes,enabled=size_match)
            required=len(paths)*h*w*3
            if required>min(12*1024**3,shutil.disk_usage(dest).free*.65):
                raise WorkflowError('中位数处理临时缓存所需磁盘空间不足，请缩小输出尺寸或分批处理')
            with tempfile.TemporaryDirectory(prefix='.median-work-',dir=dest) as scratch:
                staged=Path(scratch)/'frames.dat'
                with staged.open('wb') as stream:
                    for i,path in enumerate(paths):
                        checkpoint(f'暂存背景工作像素 {i+1}/{len(paths)}')
                        image=match_frame(read_image(path,max_edge),(w,h))
                        image.tofile(stream)
                        if i==reference_index:reference=image.copy()
                del image
                images=[DiskFrame(staged,i,(h,w,3)) for i in range(len(paths))]
                result,occupancy,agreement,report,support=background_median(images,threshold=threshold,mode=mode,noise_model=noise_model,return_support=True)
            meta={'aligned':False,'cropped':False,**size_meta}
            strategy='temporary-disk-backed-frame-array'
            report.update(size_meta)
        report.update(phase=stage,registration=meta,memory_strategy=strategy,temporary_bytes=required,
            disk_read_strategy='bounded contiguous row reads; no resident full-stack mmap' if not auto_align else None,
            comparison_reference_index=reference_index,dimensions=list(result.shape[1::-1]),max_edge=max_edge,
            decode={'working_bit_depth':8,'encoding':'display BGR; no linear radiance claim',
                    'raw_settings':'output_bps=8,use_camera_wb=True,no_auto_bright=True'},
            source_names=[p.name for p in paths])
        name='background_candidate.png' if stage=='preview' else 'result.png'
        _write(dest/name,result);_write(dest/'background_occupancy.png',occupancy)
        _write(dest/'background_confidence.png',agreement)
        tifffile.imwrite(dest/'background_support.tiff',support,photometric='minisblack')
        if masks is not None and any(mask is not None for mask in masks):
            coverage=np.zeros(result.shape[:2],np.uint16)
            for mask in masks:
                checkpoint('保存背景几何覆盖数')
                coverage+=1 if mask is None else np.uint16(mask>0)
            tifffile.imwrite(dest/'background_coverage.tiff',coverage,photometric='minisblack',metadata=None)
        (dest/'background_report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
        receipt=save_preview(dest,reference,result,occupancy,support,len(paths),review=stage=='preview',
                             with_coverage=masks is not None and any(mask is not None for mask in masks))
    except ValueError as exc:raise WorkflowError(str(exc)) from exc
    files=[name,'background_preview.jpg','background_reference.png','background_occupancy.png',
           'background_confidence.png','background_support.tiff','background_report.json']
    data={'outputs':files,'detail':'背景候选及时间一致性/有效贡献；请对照原帧检查持续遮挡、树叶、水面与残影。'}
    if masks is not None and any(mask is not None for mask in masks):files.append('background_coverage.tiff')
    if stage=='preview':data['background_preparation']=receipt
    return data


def _average_outputs(dest,result,activity,report,meta,stage,reference):
    name='average_candidate.png' if stage=='preview' else 'result.png'
    report.update(method='average',phase=stage,registration=meta)
    _write(dest/name,result);_write(dest/'temporal_activity.png',activity)
    (dest/'average_report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    data={'outputs':[name,'temporal_activity.png','average_report.json'],'detail':'时间平均；已保存曝光策略和时域活动（不是噪声置信度）'}
    if stage=='preview':
        from .average_review import save_preview
        data['average_preparation']=save_preview(dest,reference,result,activity,report)
        data['outputs']+=['average_reference.png','average_exposure.png','average_preview.jpg']
    return data


def _dark_outputs(dest,result,index,gap,report,exact,replaced,meta,stage,reference):
    import tifffile
    report.update(method='min',phase=stage,registration=meta)
    name='dark_candidate.png' if stage=='preview' else 'result.png'
    _write(dest/name,result);_write(dest/'dark_frame_index.png',index);_write(dest/'cold_pixel_difference.png',gap)
    _write(dest/'dark_replacement_mask.png',replaced)
    tifffile.imwrite(dest/'dark_source_indices.tiff',exact[:,:,::-1] if exact.ndim==3 else exact,
        photometric='rgb' if exact.ndim==3 else 'minisblack',metadata=None)
    (dest/'dark_report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    data={'outputs':[name,'dark_frame_index.png','cold_pixel_difference.png','dark_report.json','dark_source_indices.tiff','dark_replacement_mask.png'],
        'detail':'暗值来源选择；附精确来源索引、秩差和实际替换图，秩差不证明冷像素'}
    if stage=='preview':
        from .dark_review import save_preview
        data['dark_preparation']=save_preview(dest,reference,result,gap,replaced)
        data['outputs']+=['dark_reference.png','dark_preview.jpg']
    return data


def _simple_composite(paths: list[Path], dest: Path, method: str, max_edge: int, *, auto_align: bool = False, auto_crop: bool = False, size_match: bool = True, exposure_match: str = 'off', pixel_mode: str = 'luminance', hot_pixel_filter: bool = False, hot_pixel_threshold: int = 100, background_threshold: int = 24, background_mode: str = 'robust', background_noise: str = 'adaptive', background_stage: str = 'render', dark_pixel_mode: str = 'source', dark_robust: str = 'off', dark_stage: str = 'render',dark_threshold: int = 20, average_colour: str = 'linear',average_stage: str = 'render',meter_region=(0.,0.,1.,1.)) -> dict:
    align_mode = 'auto' if auto_align and method in {'median', 'average', 'min'} else 'none'
    # Star trails intentionally use camera-fixed coordinates; stellar alignment
    # would collapse trails into stationary points and invalidate the result.
    # The API may still send its generic historical auto_align=True default.
    # This workflow always ignores that flag and records the effective setting.
    if method == 'max':
        auto_align = False
    if method == 'min' and not auto_align:
        from .tonal_quality import dark_stream_from_paths
        try:
            result, index_map, anomaly, diagnostics,exact,replaced = dark_stream_from_paths(
                paths, read_image=read_image, max_edge=max_edge, size_match=size_match,
                mode=dark_pixel_mode, robust=dark_robust,threshold=dark_threshold,return_details=True)
        except ValueError as exc:
            raise WorkflowError(str(exc)) from exc
        from .size_matching import match_frame
        reference=match_frame(read_image(paths[0],max_edge),(result.shape[1],result.shape[0])) if dark_stage=='preview' else None
        diagnostics['working_files_in_order']=[p.name for p in paths]
        return _dark_outputs(dest,result,index_map,anomaly,diagnostics,exact,replaced,
            {'aligned':False,'cropped':False},dark_stage,reference)
    if method == 'median':
        return _background_stack(paths,dest,max_edge,auto_align=auto_align,auto_crop=auto_crop,
            size_match=size_match,threshold=background_threshold,mode=background_mode,noise_model=background_noise,stage=background_stage)
    # For fixed-camera sequences avoid holding hundreds of decompressed frames
    # in memory. Aligned averaging still uses full _load_all because ECC needs
    # multiple images and common intersection geometry.
    streaming = method == 'max' or (method == 'average' and align_mode == 'none')
    if streaming:
        from .sequence_quality import sequence_stream_from_paths
        try:
            result, diagnostic_image, diagnostic = sequence_stream_from_paths(
                paths, read_image=read_image, max_edge=max_edge, size_match=size_match,
                mode=method, exposure_match=exposure_match, pixel_mode=pixel_mode,
                hot_pixel_filter=hot_pixel_filter, hot_pixel_threshold=hot_pixel_threshold,colour_space=average_colour,
                meter_region=meter_region)
        except ValueError as exc:
            raise WorkflowError(str(exc)) from exc
        meta = {'aligned':False,'cropped':False,'size_matched':diagnostic['size_matched']}
        if method=='average':
            from .size_matching import match_frame
            reference=match_frame(read_image(paths[0],max_edge),(result.shape[1],result.shape[0])) if average_stage=='preview' else None
            return _average_outputs(dest,result,diagnostic_image,diagnostic,meta,average_stage,reference)
        name = 'temporal_activity.png' if method == 'average' else 'hot_pixel_mask.png'
        report_name = 'average_report.json' if method == 'average' else 'startrail_report.json'
        _write(dest/name,diagnostic_image)
        (dest/report_name).write_text(json.dumps({**diagnostic, 'registration':meta},ensure_ascii=False,indent=2),encoding='utf8')
        _write(dest/'result.png',result)
        label = '时间平均' if method == 'average' else '固定机位亮值星轨合成'
        return {'outputs':['result.png',name,report_name], 'detail':f'{len(paths)} 帧{label}；逐帧读取模式，附质量报告'}
    if method == 'average':
        from .sequence_quality import temporal_average
        images,meta,masks=_load_all(paths,max_edge,align_mode=align_mode,auto_crop=auto_crop,
            size_match=size_match,with_masks=True)
        try:
            result,variance,report=temporal_average(images,exposure_match=exposure_match,
                colour_space=average_colour,meter_region=meter_region,valid_masks=masks)
        except ValueError as exc:
            raise WorkflowError(str(exc)) from exc
        return _average_outputs(dest,result,variance,report,meta,average_stage,images[meta['reference_index']])
    # The only remaining branch is aligned dark compositing; fixed-camera
    # maximum and every nonaligned reduction have already streamed above.
    from .tonal_quality import dark_stack
    images, meta, masks = _load_all(paths, max_edge, align_mode=align_mode, auto_crop=auto_crop,
        size_match=size_match,with_masks=True)
    try:
        result, index_map, anomaly, diagnostics,exact,replaced = dark_stack(images, mode=dark_pixel_mode, robust=dark_robust,
            threshold=dark_threshold,return_details=True,valid_masks=masks)
    except ValueError as exc:
        raise WorkflowError(str(exc)) from exc
    diagnostics['working_files_in_order']=[p.name for p in paths]
    return _dark_outputs(dest,result,index_map,anomaly,diagnostics,exact,replaced,meta,dark_stage,images[meta['reference_index']])


def _hdr_fusion(paths: list[Path], dest: Path, max_edge: int, *, auto_align: bool = True, auto_crop: bool = True, size_match: bool = True, ghost_threshold: float = .10, reference_index: int = -1, stage: str = 'fuse') -> dict:
    from .hdr_quality import prepare_exposure, render_exposure
    if reference_index!=int(reference_index) or not -1<=reference_index<len(paths):
        raise WorkflowError('曝光参考帧序号无效；-1 自动选择，其余从 0 开始')
    _enforce_burst_memory_budget(paths, max_edge, limit_pixels=70_000_000)
    imgs, meta, masks = _load_all(paths, max_edge, align_mode='auto' if auto_align else 'none',
        auto_crop=auto_crop and auto_align, size_match=size_match,
        reference_index=int(reference_index) if reference_index>=0 else None,with_masks=True)
    try:
        prepared, ghost_mask, diagnostics = prepare_exposure(imgs, ghost_threshold=ghost_threshold,
            reference_index=int(reference_index),valid_masks=masks)
    except ValueError as exc:
        raise WorkflowError(str(exc)) from exc
    _write(dest / 'ghost_mask.png', ghost_mask)
    diagnostics['registration'] = meta.get('registration', [])
    diagnostics['geometry'] = meta
    diagnostics['source_files'] = [Path(path).name for path in paths]
    diagnostics['phase'] = 'motion_preview' if stage=='preview' else 'fusion'
    (dest / 'fusion_report.json').write_text(json.dumps(diagnostics, ensure_ascii=False, indent=2), encoding='utf-8')
    outputs=['ghost_mask.png','fusion_report.json']
    if any(mask is not None for mask in masks):
        coverage=np.full(imgs[0].shape[:2],len(imgs),np.uint16)
        for mask in masks:
            if mask is not None:coverage-=np.uint16(mask==0)
        _write(dest/'hdr_coverage.tiff',coverage)
        outputs.append('hdr_coverage.tiff')
    receipt={}
    if stage=='preview':
        from .hdr_review import save_review,REVIEW_FILES
        receipt={'hdr_preparation':save_review(dest,imgs,prepared,ghost_mask,diagnostics,valid_masks=masks)}
        outputs=['hdr_preview.jpg','hdr_reference.png',*sorted(REVIEW_FILES-{'hdr_preview.jpg','hdr_reference.png'})]
        if any(mask is not None for mask in masks):outputs+=['hdr_masks.zip','hdr_coverage.tiff']
        detail='先检查参考帧、运动保护红色区域和原帧细节，再确认曝光融合'
    else:
        try:merged=render_exposure(prepared,valid_masks=masks)
        except ValueError as exc:raise WorkflowError(str(exc)) from exc
        _write(dest/'fusion.png',merged)
        outputs.insert(0,'fusion.png')
        detail='Mertens 多尺度 SDR 曝光融合；先按各帧曝光统一运动主体姿态，再构建金字塔'
    if meta['aligned']: detail += '；已自动质量检查与配准'
    if meta['cropped']: detail += '；已裁剪公共有效区域'
    return {'outputs':outputs,'detail':detail,**receipt}


def _focus_stack(paths: list[Path], dest: Path, max_edge: int, *, auto_align: bool = True, auto_crop: bool = True, size_match: bool = True, focus_smooth: float = 3.0,stage='render',reference_index=None) -> dict:
    from .quality_fusion import focus_fusion
    imgs, meta, masks = _load_all(paths, max_edge, align_mode='auto' if auto_align else 'none', auto_crop=auto_crop and auto_align, size_match=size_match,reference_index=reference_index,with_masks=True)
    try:
        output, winner, confidence, diagnostics = focus_fusion(imgs, smoothing=focus_smooth, source_indices=True,
            valid_masks=masks,reference_index=meta['reference_index'])
    except ValueError as exc:
        raise WorkflowError(str(exc)) from exc
    _write(dest / 'focus_stack.png', output)
    _write(dest / 'focus_map.png', np.uint8(winner.astype(np.float32)*(255./(len(imgs)-1))))
    _write(dest / 'focus_sources.tiff', winner)
    _write(dest / 'focus_confidence.png', confidence)
    diagnostics['registration'] = meta.get('registration', [])
    diagnostics['geometry'] = meta
    diagnostics['source_files'] = [Path(path).name for path in paths]
    diagnostics['source_index_file'] = 'focus_sources.tiff'
    diagnostics['display_source_map_encoding'] = 'round-down(index * 255 / (frames - 1))'
    (dest / 'focus_report.json').write_text(json.dumps(diagnostics, ensure_ascii=False, indent=2), encoding='utf-8')
    detail = '噪声受控的彩色细节选择与多尺度融合；含逐像素原帧索引，请结合低置信区和原帧检查遮挡及焦点覆盖'
    if meta['aligned']: detail += '；已自动质量检查与配准'
    if meta['cropped']: detail += '；已裁剪公共有效区域'
    data={'outputs': ['focus_stack.png', 'focus_map.png', 'focus_sources.tiff', 'focus_confidence.png', 'focus_report.json'], 'detail': detail}
    if any(mask is not None for mask in masks):
        coverage=np.full(winner.shape,len(imgs),np.uint16)
        for mask in masks:
            if mask is not None:coverage-=np.uint16(mask==0)
        _write(dest/'focus_coverage.tiff',coverage)
        data['outputs'].append('focus_coverage.tiff')
    if stage=='preview':
        from .focus_review import save_preview
        data=save_preview(dest,imgs,data,valid_masks=masks)
    return data


def _enforce_burst_memory_budget(paths: list[Path], max_edge: int, limit_pixels: int = 140_000_000) -> None:
    """Avoid unbounded multi-frame materialization before JPEG/RAW decode.

    CPU stack operations keep source frames, score maps and temporary floats in
    memory simultaneously. Lower the cap on small-memory machines instead of
    assuming that 140 million decoded pixels is harmless on every Mac.
    """
    from .performance import device_capabilities
    memory_gb = device_capabilities().get('memory_gb')
    if memory_gb is not None:
        if memory_gb < 8:
            limit_pixels = min(limit_pixels, 35_000_000)
        elif memory_gb < 16:
            limit_pixels = min(limit_pixels, 75_000_000)
    estimates=[]
    for path in paths:
        try:
            with Image.open(path) as im:
                w, h = im.size
        except (OSError, ValueError):
            # RAW image headers are not decoded cheaply here; conservative upper bound.
            w = h = max_edge if max_edge > 0 else 9000
        if max_edge > 0:
            scale = min(1., max_edge/max(w,h))
            w, h = max(1,round(w*scale)), max(1,round(h*scale))
        estimates.append(w*h)
    if sum(estimates) > limit_pixels:
        raise WorkflowError('照片序列的预计解码量超过当前安全内存预算，请降低输出分辨率或分批处理；源文件未修改。')


def _moon_stack(paths: list[Path], dest: Path, max_edge: int, *, auto_align: bool = True, auto_crop: bool = False, size_match: bool = True, moon_fraction: float = .5, moon_tile: int = 96, moon_local_keep: float = .7,moon_reference_frame=-1,moon_local_align='on',moon_stage='render',moon_backend='native',pss_noise=7,pss_ap_box=96) -> dict:
    from .burst_quality import lucky_lunar_stack
    if moon_backend=='native' and (moon_reference_frame!=int(moon_reference_frame) or not -1<=moon_reference_frame<len(paths)):
        raise WorkflowError('月面参考帧序号无效；-1 自动，其余从 0 开始')
    if moon_backend=='pss':
        from .lunar_pss import require_pss
        try:require_pss()
        except ValueError as exc:raise WorkflowError(str(exc)) from exc
    _enforce_burst_memory_budget(paths, max_edge)
    imgs, sizing = _load_all(paths, max_edge, size_match=size_match)
    try:
        if moon_backend=='pss':
            from .lunar_pss import pss_stack
            combined,diagnostics,reference=pss_stack(imgs,dest,fraction=moon_fraction,noise=int(pss_noise),box=int(pss_ap_box))
            support=valid=None
        else:
            combined, diagnostics,reference,support,valid = lucky_lunar_stack(imgs, fraction=moon_fraction, tile_size=int(moon_tile),
                local_keep=moon_local_keep, auto_align=auto_align, auto_crop=auto_crop,reference_index=int(moon_reference_frame),
                local_align=moon_local_align=='on',return_diagnostics=True)
    except (ValueError, cv2.error) as exc:
        raise WorkflowError('月面局部幸运堆栈失败：' + str(exc)) from exc
    diagnostics['size_matched'] = sizing.get('size_matched', False)
    primary='moon_candidate.png' if moon_stage=='preview' else 'moon_stack.png'
    diagnostics.update({'phase':moon_stage,'source_files':[Path(p).name for p in paths],'sizing':sizing})
    _write(dest/primary, combined)
    if support is not None:
        _write(dest/'moon_contributions.tiff',support)
        _write(dest/'moon_valid_mask.png',valid)
    (dest/'moon_quality_report.json').write_text(json.dumps(diagnostics, ensure_ascii=False, indent=2), encoding='utf8')
    with (dest/'moon_frames.csv').open('w', encoding='utf-8-sig', newline='') as stream:
        import csv
        writer = csv.writer(stream)
        writer.writerow(['filename', 'score', 'in_candidate_pool', 'patch_contributions'])
        selected = set(diagnostics['selected_frames'])
        for idx, path in enumerate(paths):
            writer.writerow([path.name, diagnostics['sharpness_scores'][idx], int(idx in selected),
                             diagnostics['contributions_by_frame'].get(str(idx),0) if support is not None else 'unavailable'])
    from .lunar_review import save_diagnostics,preparation_receipt
    save_diagnostics(dest,imgs,reference,combined,support,diagnostics)
    receipt={'moon_preparation':preparation_receipt(dest,pss=support is None)} if moon_stage=='preview' else {}
    detail = (f'月面噪声校正筛帧：全局选取 {len(diagnostics["selected_frames"])}/{len(imgs)} 帧；'
              + ('已启用全局平移配准、' if auto_align else '已关闭全局配准、')
              + ('逐区域真实像素局部修正；' if moon_local_align=='on' else '局部修正已关闭；')
              + '附筛帧/区域检查图；不等于完整大气扰动校正或高位深 RAW 管线')
    if moon_backend=='pss':detail='PSS 噪声前置筛帧、独立局部堆栈与16位导出；PSS自行执行几何/裁边，未提供内部贡献图。'
    return {'outputs': ['moon_preview.jpg',primary,'moon_quality_report.json','moon_frames.csv','moon_reference.png',
        'moon_frames.jpg',*(['moon_quality_grid.jpg','moon_contributions.tiff','moon_valid_mask.png'] if support is not None else [])],**receipt,'detail': detail}


def _panorama(paths: list[Path], dest: Path, max_edge: int, pano_confidence: float = 1.0,
              pano_min_matches: int = 12, pano_trim: bool = False,projection='spherical') -> dict:
    from .panorama_quality import panorama_preflight, trim_stitcher_border
    from .panorama_geometry import estimate_cameras, projection_layout, compose_panorama
    _enforce_burst_memory_budget(paths,max_edge,limit_pixels=120_000_000)
    imgs = [read_image(p, max_edge) for p in paths]
    try:
        preflight = panorama_preflight(imgs, min_matches=pano_min_matches)
    except ValueError as exc:
        raise WorkflowError(str(exc)) from exc
    preflight['input_files'] = [p.name for p in paths]
    preflight['confidence_threshold'] = pano_confidence
    (dest / 'panorama_report.json').write_text(json.dumps(preflight, ensure_ascii=False, indent=2), encoding='utf8')
    if not preflight['connected']:
        missing = ', '.join(str(k+1) for k in preflight['unconnected_indices'])
        raise WorkflowError(f'全景照片的重叠特征网络不连通（未匹配到序号：{missing}），请增加重叠视角或调整匹配点阈值。诊断已写入任务目录。')
    try:
        stitcher,cameras,component,work_scale=estimate_cameras(imgs,pano_confidence)
        estimator='opencv-stitcher-orb' if stitcher is not None else 'opencv-detail-sift'
        del stitcher
        ordered=[imgs[i] for i in component]
        layout=projection_layout(ordered,cameras,work_scale,projection=projection)
        pano,mask,geometry=compose_panorama(ordered,cameras,work_scale,layout=layout,projection=projection)
        geometry['camera_estimator']=estimator
        for camera,index in zip(geometry['cameras'],component):camera['input_index']=index
    except (cv2.error,ValueError) as exc:
        raise WorkflowError(f'全景拼接失败：{exc}') from exc
    preflight['geometry']=geometry
    preflight['raw_output_size'] = [int(pano.shape[1]), int(pano.shape[0])]
    suggested,crop=trim_stitcher_border(pano,mask)
    preflight['crop_proposal']=crop
    from .panorama_review import crop_preview, preparation_receipt
    _write(dest/'panorama_valid_mask.png',mask)
    _write(dest/'panorama_crop_preview.jpg',crop_preview(pano,mask,crop.get('proposed_rect')))
    outputs=['panorama.png','panorama_report.json','panorama_valid_mask.png','panorama_crop_preview.jpg']
    full_name='panorama.png'
    if pano_trim:
        _write(dest/'panorama_full.png',pano)
        outputs.append('panorama_full.png');full_name='panorama_full.png'
        pano=suggested
        preflight['border_trim'] = crop
    else:
        preflight['border_trim'] = {'cropped':False, 'reason':'用户未开启边缘裁剪'}
    preflight['output_size'] = [int(pano.shape[1]),int(pano.shape[0])]
    (dest / 'panorama_report.json').write_text(json.dumps(preflight, ensure_ascii=False, indent=2), encoding='utf8')
    _write(dest / 'panorama.png', pano)
    return {'outputs':outputs,'panorama_preparation':preparation_receipt(dest,full_name,mask.shape),
            'detail': f'{projection}投影、图割接缝与多频带全景；{len(preflight["valid_overlap_edges"])} 组有效重叠；附真实有效掩膜和裁切建议，完整画面可单独确认裁切'}


def _temporal_composite(paths,dest,max_edge,*,method,auto_align=False,auto_crop=False,size_match=True,
                        direction='vertical',feather=0.,colour_space='linear',easing='smooth',
                        exposure_match='off',sequence_order='import',stage='render'):
    from .temporal_quality import order_sequence,slice_sequence,frame_timeline
    from .time_composite import PathFrames
    from .temporal_review import save_review
    if stage not in {'preview','render'}:raise WorkflowError('时域处理阶段无效')
    try:
        ordered,ordering=order_sequence(paths,sequence_order)
        masks=None
        if auto_align:
            images,meta,masks=_load_all(ordered,max_edge,align_mode='auto',auto_crop=auto_crop,
                size_match=size_match,with_masks=True)
        else:
            images=PathFrames(ordered,read_image,max_edge,size_match)
            meta={'aligned':False,'cropped':False,**images.metadata}
        if method=='timeslice':
            result,index,report,plan,support=slice_sequence(images,direction=direction,feather=feather,
                colour_space=colour_space,return_plan=True,valid_masks=masks,return_support=True)
            weights=None
        else:
            from .scene_quality import time_gradient
            result,index,weights,report,plan,support=time_gradient(images,direction=direction,easing=easing,
                colour_space=colour_space,exposure_match=exposure_match,return_plan=True,
                valid_masks=masks,return_support=True)
        report.update(method=method,phase=stage,ordering=ordering,registration=meta,
            dimensions=list(result.shape[1::-1]),working_space='8-bit display BGR, float32 blend',
            frame_loading='registered arrays' if auto_align else 'sequential two-frame cache',
            original_sources_unchanged=True)
        output='timeslice.png' if method=='timeslice' else 'time_gradient.png'
        name='temporal_candidate.png' if stage=='preview' else output
        _write(dest/name,result)
        receipt=save_review(dest,images[len(images)//2],result,plan,report,review=stage=='preview',
            valid_masks=masks,support=support)
        report_name='timeslice_report.json' if method=='timeslice' else 'gradient_report.json'
        (dest/report_name).write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
        frame_timeline(ordered,ordered=ordering,report_path=dest/'sequence_timeline.csv')
        index_name='slice_index_map.png' if method=='timeslice' else 'gradient_index.png'
        _write(dest/index_name,index)
        if weights is not None:_write(dest/'gradient_weights.png',weights)
    except ValueError as exc:raise WorkflowError(str(exc)) from exc
    files=[name,'temporal_reference.png','temporal_preview.jpg','temporal_sources.json',
           'temporal_report.json','temporal_index.png','temporal_weights.png',index_name,report_name,'sequence_timeline.csv']
    if weights is not None:files.append('gradient_weights.png')
    if support is not None:files.extend(['temporal_masks.zip','temporal_support.png'])
    data={'outputs':files,'detail':'检查原尺寸候选、时间顺序、来源索引与混合边界；确认后导出相同PNG。'}
    if stage=='preview':data['temporal_preparation']=receipt
    return data


def _timeslice(paths,dest,max_edge,*,auto_align=False,auto_crop=False,size_match=True,
               direction='vertical',feather=0.,sequence_order='import',colour_space='linear',stage='render'):
    return _temporal_composite(paths,dest,max_edge,method='timeslice',auto_align=auto_align,
        auto_crop=auto_crop,size_match=size_match,direction=direction,feather=feather,
        sequence_order=sequence_order,colour_space=colour_space,stage=stage)


def _timelapse(paths: list[Path], dest: Path, max_edge: int, fps: int = 24, *,
               auto_align: bool = False, auto_crop: bool = False, size_match: bool = True,
               sequence_order: str = 'import',stage='render') -> dict:
    from .temporal_quality import order_sequence, encode_sequence, frame_timeline
    if stage not in {'preview','render'}:raise WorkflowError('延时处理阶段无效')
    try:
        ordered, ordering = order_sequence(paths, sequence_order)
    except ValueError as exc:
        raise WorkflowError(str(exc)) from exc
    aligned = None;geometry=None
    if auto_align:
        aligned, geometry = _load_all(ordered, max_edge, align_mode='auto',
                               auto_crop=auto_crop, size_match=size_match)
    try:
        report = encode_sequence(ordered, dest / 'timelapse.mp4', read_image=read_image,
                                 max_edge=max_edge, fps=fps, size_match=size_match,
                                 aligned_images=aligned) if stage=='render' else {'fps':fps,'frames':len(ordered)}
        report.update({'ordering':ordering,'auto_align':bool(auto_align),'registration':geometry,
                       'source_order_immutable':True,'processing_stage':stage})
        (dest/'timelapse_report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
        frame_timeline(ordered,ordered=ordering,report_path=dest/'sequence_timeline.csv')
        if stage=='preview':
            from .video_review import freeze_sequence
            shapes=[im.shape for im in aligned] if aligned is not None else [read_image(path,max_edge).shape for path in ordered]
            frames=iter(aligned) if aligned is not None else (read_image(path,max_edge) for path in ordered)
            receipt=freeze_sequence(dest,ordered,frames,shapes=shapes,fps=fps,method='timelapse',ordering=ordering,size_match=size_match)
            return {'outputs':['video_contact_sheet.jpg','video_review.json','timelapse_report.json','sequence_timeline.csv'],
                'video_preparation':receipt,'detail':'已冻结尺寸匹配与偶数边裁切后的工作帧；检查顺序、构图后选择帧、帧率和统一裁切确认编码'}
    except WorkflowCancelled:raise
    except (ValueError, RuntimeError) as exc:
        raise WorkflowError(f'延时 MP4 编码失败：{exc}') from exc
    return {'outputs':['timelapse.mp4','timelapse_report.json','sequence_timeline.csv'],
            'detail':f'{len(ordered)} 帧 / {fps} fps，{report["duration_seconds"]:.2f} 秒；逐帧编码，未修改原图'}


def _spin360(paths: list[Path], dest: Path, max_edge: int, *,
             sequence_order: str = 'natural', duplicate_threshold: float = .018,
             autoplay: bool = False, speed: int = 12, reverse: bool = False,
             bounds=(.2,.2,.8,.8),stage='render',image_format='png') -> dict:
    from .geometry_quality import natural_key
    from .turntable_quality import describe,report,contact_sheet
    from .turntable_review import make_receipt
    from .geometry_viewers import write_turntable_viewer
    import hashlib
    if sequence_order not in {'natural','import'} or stage not in {'render','preview'} or image_format not in {'png','jpeg'}:
        raise WorkflowError('转台顺序、阶段或帧格式无效')
    if type(speed) is not int or not 1<=speed<=30 or not 4<=len(paths)<=600:raise WorkflowError('转台需要4–600帧，播放帧率1–30')
    ordered=sorted(paths,key=natural_key) if sequence_order=='natural' else list(paths)
    (dest/'frames').mkdir(parents=True,exist_ok=True);records=[];appearances=[];valid=[];samples=[];files=[]
    extension='png' if stage=='preview' or image_format=='png' else 'jpg'
    picks=set(np.unique(np.linspace(0,len(ordered)-1,min(20,len(ordered))).astype(int)).tolist())
    for i,path in enumerate(ordered):
        checkpoint(f'检查转台工作帧 {i+1}/{len(ordered)}')
        image=read_image(path,max_edge);name=f'frames/{i:04d}.{extension}'
        digest=hashlib.sha256(np.asarray(image.shape,dtype='<u8').tobytes())
        digest.update(memoryview(np.ascontiguousarray(image)))
        try:appearance,mask,diagnostics=describe(image,bounds)
        except ValueError as exc:raise WorkflowError(str(exc)) from exc
        _write(dest/name,image);files.append(name);appearances.append(appearance);valid.append(mask)
        records.append({'filename':path.name,'size':list(image.shape[1::-1]),'pixel_sha256':digest.hexdigest(),'diagnostics':diagnostics})
        if i in picks:
            scale=min(1,200/max(image.shape[:2]));samples.append(cv2.resize(image,(max(1,round(image.shape[1]*scale)),max(1,round(image.shape[0]*scale))),interpolation=cv2.INTER_AREA))
        del image
    quality=report(appearances,valid,[r['diagnostics'] for r in records],[r['filename'] for r in records],duplicate_threshold=duplicate_threshold)
    groups={}
    for i,r in enumerate(records):groups.setdefault(r['pixel_sha256'],[]).append(i)
    quality['exact_working_pixel_groups']=[indices for indices in groups.values() if len(indices)>1]
    options={'autoplay':bool(autoplay),'speed':speed,'reverse':bool(reverse),'image_format':image_format,'duplicate_threshold':duplicate_threshold}
    quality.update(phase=stage,sequence_order=sequence_order,autoplay=bool(autoplay),playback_fps=speed,reverse=bool(reverse),
        originals_immutable=True,quality_bounds=list(bounds),image_format=extension,pose_alignment=False,resampling='none beyond requested source decode edge')
    (dest/'turntable_report.json').write_text(json.dumps(quality,ensure_ascii=False,indent=2),encoding='utf8')
    contact_sheet(samples,dest,label_indices=sorted(picks));write_turntable_viewer(dest/'viewer.html',files,autoplay=autoplay,speed=speed,reverse=reverse)
    result={'outputs':['viewer.html','turntable_contact_sheet.jpg','turntable_report.json'],'frame_files':files,
        'warnings':quality['warnings'],'detail':'实拍转台工作像素与原像素主体诊断；不生成新视角、网格或自动删帧'}
    if stage=='preview':
        (dest/'turntable_review.json').write_text(json.dumps({'version':1,'frames':records,'options':options},ensure_ascii=False,indent=2),encoding='utf8')
        np.savez_compressed(dest/'turntable_descriptors.npz',appearance=np.stack(appearances),valid=np.stack(valid))
        result['turntable_preparation']=make_receipt(dest,len(records))
    return result


def _write_cloud_viewer(txt: Path, target: Path, records=None, images_dir=None) -> bool:
    if not txt.is_file():
        return False
    points = []
    for line in txt.read_text(encoding='utf8', errors='replace').splitlines():
        if not line or line.startswith('#'):
            continue
        fields = line.split()
        if len(fields) < 7:
            continue
        try:
            x, y, z = map(float, fields[1:4])
            rgb = list(map(int, fields[4:7]))
        except (ValueError, IndexError):
            continue
        if np.isfinite((x, y, z)).all():
            points.append([x, y, z, *rgb])
    if len(points) < 8:
        return False
    from .cloud_viewer import write_point_viewer
    write_point_viewer(np.asarray(points,dtype=np.float64),target,images_txt=txt.parent/'images.txt',
                       records=records or [],images_dir=images_dir or txt.parent,kind='sparse')
    return True


def _colmap_3d(paths: list[Path], dest: Path, max_edge: int,
               log: Callable[[str], None], matcher: str = 'exhaustive',
               minimum_registration: float = .4, image_max_edge: int = 2400,
               camera_mode: str = 'auto', stage='render', image_format='source',
               dense=False, dense_max_edge=960) -> dict:
    """CPU-first COLMAP SfM, with a complete sparse-model quality report.

    A sparse cloud is NOT a textured mesh, dense cloud or 3DGS. No result
    is created when COLMAP is missing, crashes, or registers too few views.
    """
    if matcher not in {'exhaustive', 'sequential'}:
        raise WorkflowError('无效的 COLMAP 匹配类型')
    if camera_mode not in {'auto', 'shared', 'independent'}:
        raise WorkflowError('无效的 COLMAP 相机内参共享设置')
    if not .2 <= minimum_registration <= .95:
        raise WorkflowError('相机注册率阈值须为 0.2–0.95')
    if not 800 <= image_max_edge <= 4000:
        raise WorkflowError('COLMAP 输入最大边长须为 800–4000 像素')
    if stage not in {'preview','render'} or image_format not in {'source','png','jpeg'}:
        raise WorkflowError('无效的三维准备阶段或图像格式')
    if type(dense) is not bool or type(dense_max_edge) is not int or not 480<=dense_max_edge<=1600:
        raise WorkflowError('CPU 稠密预览边长须为480–1600像素')
    if not 12<=len(paths)<=600:raise WorkflowError('三维重建需要12–600个视角')
    if stage=='render' and not colmap_binary():
        raise WorkflowError('尚未安装 COLMAP。macOS 请先运行 brew install colmap。')
    from .reconstruction_preparation import prepare,receipt
    try:
        data=prepare(paths,dest,max_edge,{'matcher':matcher,'minimum_registration':minimum_registration,
            'image_max_edge':image_max_edge,'camera_mode':camera_mode,'image_format':image_format,
            'dense':dense,'dense_max_edge':dense_max_edge})
    except ValueError as exc:raise WorkflowError(str(exc)) from exc
    if stage=='preview':
        return {'outputs':['reconstruction_preparation.json','reconstruction_contact_sheet.jpg'],
            'reconstruction_preparation':receipt(dest,data),'warnings':data['warnings'],
            'detail':'已冻结方向与尺寸处理后的三维视角；检查相机信息和联系表、选择视角后再启动 COLMAP。此阶段未计算位姿'}
    return _run_colmap_prepared(data,dest,log)


def _run_colmap_prepared(prepared,dest,log):
    from .geometry_quality import select_sparse_model,summarize_colmap_text
    binary = colmap_binary()
    if not binary:
        raise WorkflowError('尚未安装 COLMAP。macOS 请先运行 brew install colmap。')
    records=prepared['frames'];options=prepared['options'];matcher=options['matcher']
    minimum_registration=options['minimum_registration'];intrinsic_report=prepared['intrinsics'];shared=intrinsic_report['shared']
    workspace = dest/'colmap'
    images_dir = workspace/'images'
    sparse_dir = workspace/'sparse'
    images_dir.mkdir(parents=True,exist_ok=True)
    sparse_dir.mkdir(parents=True,exist_ok=True)
    db = workspace/'database.db'
    log_file=dest/'colmap.log'

    help_cache={}
    def supported(cmd, keyword):
        try:
            if cmd not in help_cache:
                process=subprocess.run([binary,cmd,'-h'],capture_output=True,text=True,timeout=20,check=False)
                help_cache[cmd]=(process.stdout or '')+(getattr(process,'stderr','') or '')
            return keyword in help_cache[cmd]
        except (OSError,subprocess.TimeoutExpired):
            return False

    def cpu_options(cmd,roots):
        for root in roots:
            if supported(cmd,'--'+root+'.use_gpu'):
                options=['--'+root+'.use_gpu','0'];threads=None
                if supported(cmd,'--'+root+'.num_threads'):
                    threads=min(4,os.cpu_count() or 1)
                    options+=['--'+root+'.num_threads',str(threads)]
                return options,threads
        raise WorkflowError('无法识别此 COLMAP 版本的 CPU 参数，请检查 COLMAP 安装及 colmap.log；未启动不明计算路径')

    commands=[]
    feature=[binary,'feature_extractor','--database_path',str(db),'--image_path',str(images_dir),
             '--ImageReader.single_camera','1' if shared else '0',
             '--ImageReader.single_camera_per_image','0' if shared else '1']
    flags,feature_threads=cpu_options('feature_extractor',('FeatureExtraction','SiftExtraction'));feature+=flags
    commands.append(('提取特征',feature,3600))
    match_command='sequential_matcher' if matcher=='sequential' else 'exhaustive_matcher'
    matcher_args=[binary,match_command,'--database_path',str(db)]
    flags,matching_threads=cpu_options(match_command,('FeatureMatching','SiftMatching'));matcher_args+=flags
    commands.append(('照片匹配',matcher_args,7200))
    mapper_args=[binary,'mapper','--database_path',str(db),'--image_path',str(images_dir),
                 '--output_path',str(sparse_dir)]
    mapper_threads=None
    if supported('mapper','--Mapper.num_threads'):
        mapper_threads=min(4,os.cpu_count() or 1);mapper_args+=['--Mapper.num_threads',str(mapper_threads)]
    if supported('mapper','--Mapper.random_seed'):mapper_args+=['--Mapper.random_seed','0']
    if supported(match_command,'--TwoViewGeometry.random_seed'):matcher_args+=['--TwoViewGeometry.random_seed','0']
    commands.append(('相机位姿与稀疏点云',mapper_args,7200))

    def call(label, argv, timeout):
        log(label)
        with log_file.open('a',encoding='utf8') as output:
            output.write(label+'\n');output.flush()
            try:
                result=run_process(argv,stdout=output,stderr=subprocess.STDOUT,timeout=timeout)
            except subprocess.TimeoutExpired as exc:
                raise WorkflowError(f'COLMAP {label}超时，已停止本阶段，请查看 colmap.log') from exc
            except OSError as exc:
                raise WorkflowError(f'COLMAP {label}执行失败：{exc}') from exc
        if result.returncode:
            raise WorkflowError(f'COLMAP {label}失败（代码 {result.returncode}），请查看 colmap.log')

    for label,args,t in commands:
        call(label,args,t)
    models=sorted(p for p in sparse_dir.iterdir() if p.is_dir() and (p/'cameras.bin').is_file())
    if not models:
        raise WorkflowError('未能建立稀疏三维模型，请增加有真实平移、纹理和重叠的视角')
    try:
        model,choice=select_sparse_model(models)
    except ValueError as exc:
        raise WorkflowError(str(exc)) from exc
    if choice['registered_images'] < 3 or choice['registered_images']/len(records) < minimum_registration:
        raise WorkflowError(f'只有 {choice["registered_images"]}/{len(records)} 张成功建立相机位姿，未达到最低注册率 {minimum_registration:.0%}；请重新拍摄或调整匹配')
    txt=dest/'colmap_text';txt.mkdir(exist_ok=True)
    ply=dest/'sparse_cloud.ply'
    for target,fmt in [(txt,'TXT'),(ply,'PLY')]:
        call(f'导出 {fmt} 稀疏模型', [binary,'model_converter',
             '--input_path',str(model),'--output_path',str(target),'--output_type',fmt],1200)
    try:
        stats=summarize_colmap_text(txt,len(records))
    except ValueError as exc:
        raise WorkflowError(f'COLMAP 模型质量读取失败：{exc}') from exc
    if stats['registered_images'] < 3 or stats['registration_fraction'] < minimum_registration:
        raise WorkflowError(f'导出的 COLMAP 模型注册照片 {stats["registered_images"]}/{len(records)}，未达到所选最低注册率')
    if stats['sparse_points'] < 8 or stats['geometric_quality']['triangulatable_points'] < 8:
        raise WorkflowError('COLMAP 未恢复足够的有效三维点；相机注册不能代替三维几何，请检查真实平移、纹理和重叠')
    mapping={r['working_name']:r['filename'] for r in records}
    if any(name not in mapping for name in stats['registered_filenames']):
        raise WorkflowError('COLMAP 注册图像与已确认输入不一致，请检查模型和准备记录')
    stats.update({'matcher':matcher,'camera_intrinsics':intrinsic_report,'selected_sparse_model':choice,
                  'input_max_edge':prepared['working_max_edge'],
                  'working_to_original':mapping,'registered_original_filenames':[mapping[n] for n in stats['registered_filenames']],
                  'unregistered_original_filenames':[r['filename'] for r in records if r['working_name'] not in stats['registered_filenames']],
                  'preparation':prepared,
                  'compute_path':'external-COLMAP-explicit-CPU',
                  'feature_thread_limit':feature_threads,'matching_thread_limit':matching_threads,'mapper_thread_limit':mapper_threads,
                  'warnings':stats['warnings'] + prepared['warnings']})
    from .reconstruction_model import read_text_reconstruction,intrinsic_diagnostics
    stats['intrinsic_diagnostics']=intrinsic_diagnostics(read_text_reconstruction(txt),db)
    if stats['intrinsic_diagnostics']['large_focal_change_cameras']:
        stats['warnings'].append('求解焦距与导入先验差异较大；请检查标定、近摄与场景几何，低重投影误差不能单独证明形状准确')
    (dest/'reconstruction_report.json').write_text(json.dumps(stats,ensure_ascii=False,indent=2),encoding='utf8')
    with zipfile.ZipFile(dest/'sparse_model_text.zip','w',zipfile.ZIP_DEFLATED) as archive:
        for f in sorted(txt.iterdir()):
            if f.is_file(): archive.write(f,arcname=f.name)
    outputs=['sparse_cloud.ply','sparse_model_text.zip','reconstruction_report.json','colmap.log',
             'reconstruction_preparation.json','reconstruction_contact_sheet.jpg']
    if _write_cloud_viewer(txt/'points3D.txt',dest/'viewer_3d.html',records,images_dir):
        outputs.insert(0,'viewer_3d.html')
    if options.get('dense',False):
        from .reconstruction_dense import reconstruct_dense
        from .surface_mesh import colmap_surface, write_surface_viewer
        dense_outputs,dense_report=reconstruct_dense(txt,images_dir,dest,int(options.get('dense_max_edge',960)),log,
            surface_builder=lambda source,target,depth:colmap_surface(binary,source,target,depth,log_file))
        outputs+=dense_outputs;stats['dense_reconstruction']=dense_report
        if dense_report['status']=='completed':
            stats['not_generated'].remove('dense point cloud')
            if dense_report.get('surface_generated'):
                stats['not_generated'].remove('mesh')
            from .cloud_viewer import write_point_viewer
            from .reconstruction_dense import read_dense_cloud
            dense_report['viewer']=write_point_viewer(read_dense_cloud(dest/'dense_cloud.ply'),dest/'viewer_dense_3d.html',
                images_txt=txt/'images.txt',records=records,images_dir=images_dir,kind='dense')
            outputs.insert(0,'viewer_dense_3d.html')
            if dense_report.get('surface_generated'):
                write_surface_viewer(dest/'surface_mesh.ply',dest/'viewer_mesh_3d.html')
                outputs.insert(0,'viewer_mesh_3d.html')
            elif 'surface' in dense_report:
                stats['warnings'].append(dense_report['surface']['reason'])
            (dest/'dense_reconstruction_report.json').write_text(json.dumps(dense_report,ensure_ascii=False,indent=2),encoding='utf8')
        else:stats['warnings'].append('CPU 稠密预览未形成可用点云：'+dense_report.get('reason','有效深度不足'))
        (dest/'reconstruction_report.json').write_text(json.dumps(stats,ensure_ascii=False,indent=2),encoding='utf8')
    detail=f'COLMAP 重建：注册 {stats["registered_images"]}/{len(records)} 张照片，{stats["sparse_points"]} 个稀疏点'
    if stats.get('dense_reconstruction',{}).get('status')=='completed':
        detail+=f'，{stats["dense_reconstruction"]["accepted_points"]} 个多视角稠密采样点'
        if stats['dense_reconstruction'].get('surface_generated'):
            detail+='，已生成闭合网格'
    return {'outputs': outputs,
            'detail':detail,
            'registration_fraction':stats['registration_fraction'],
            'warnings':stats['warnings']}


def package_reconstruction(dest,data):
    (dest/'manifest.json').write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf8')
    with zipfile.ZipFile(dest/'complete_result.zip','w',compression=zipfile.ZIP_DEFLATED,compresslevel=4) as archive:
        for name in data['outputs']+['manifest.json']:
            checkpoint('打包三维模型与检查记录');archive.write(dest/name,arcname=name)
    data['outputs'].append('complete_result.zip')



def _denoise_stack(paths, dest, max_edge, *, auto_align=True, auto_crop=True,
                   size_match=True, trim_fraction=.15, clip_sigma=2.8,reference_index=-1,stage='render',backend='reference',nlm_strength=10.):
    from .denoise_quality import denoise_burst,nlm_burst
    if reference_index!=int(reference_index) or not -1<=reference_index<len(paths):
        raise WorkflowError('降噪参考帧序号无效；-1 使用中间帧，其余从 0 开始')
    _enforce_burst_memory_budget(paths, max_edge)
    requested_reference=int(reference_index)
    reference_index=len(paths)//2 if reference_index==-1 else int(reference_index)
    imgs, meta, masks = _load_all(paths, max_edge, align_mode='auto' if auto_align else 'none',
                           auto_crop=auto_crop and auto_align, size_match=size_match,
                           reference_index=reference_index,with_masks=True)
    try:
        if backend=='nlm':
            result,rejection,support,diagnostics=nlm_burst(imgs,reference_index=requested_reference,
                strength=nlm_strength,valid_masks=masks)
        else:
            result,rejection,support,diagnostics=denoise_burst(imgs,trim=trim_fraction,
                clip_sigma=clip_sigma,reference_index=requested_reference,valid_masks=masks)
    except ValueError as exc:
        raise WorkflowError(str(exc)) from exc
    diagnostics['registration'] = meta.get('registration', [])
    diagnostics['auto_align'] = bool(auto_align)
    diagnostics['crop_rect'] = meta.get('crop_rect')
    diagnostics['geometry']=meta
    diagnostics['source_files']=[Path(path).name for path in paths]
    diagnostics['phase']='preview' if stage=='preview' else 'denoise'
    primary='denoise_candidate.png' if stage=='preview' else 'denoised.png'
    _write(dest/primary,result)
    diagnostic_name='rejection_map.png' if support is not None else 'denoise_difference.png'
    _write(dest/diagnostic_name,rejection)
    if support is not None:_write(dest/'denoise_support.tiff',support)
    coverage_outputs=[]
    if any(mask is not None for mask in masks):
        coverage=np.full(result.shape[:2],len(imgs),np.uint16)
        for mask in masks:
            if mask is not None:coverage-=np.uint16(mask==0)
        _write(dest/'denoise_coverage.tiff',coverage)
        coverage_outputs=['denoise_coverage.tiff']
    (dest/'denoise_report.json').write_text(json.dumps(diagnostics, ensure_ascii=False, indent=2), encoding='utf8')
    outputs=[primary,diagnostic_name,*(['denoise_support.tiff'] if support is not None else []),*coverage_outputs,'denoise_report.json']
    receipt={}
    if stage=='preview':
        from .denoise_review import save_preview
        receipt={'denoise_preparation':save_preview(dest,imgs[diagnostics['reference_index']],result,rejection,support)}
        outputs=['denoise_preview.jpg','denoise_reference.png',*outputs]
    return {'outputs':outputs,**receipt,
        'detail':('OpenCV 分块时空 NLM；请检查细纹理与运动边界，变化图不是贡献图。' if backend=='nlm' else
                  f'{len(imgs)} 帧参考姿态保护与噪声归一化加权；附有效贡献图，低贡献区保留参考帧噪声。')}


def _frame_select(paths, dest, max_edge, *, retain=.5, region='center',bounds=(.25,.25,.75,.75),stage='export'):
    """Independent technical frame screening, preserving original order and files."""
    from .frame_quality import evaluate_frame
    from .selection_review import source_record,complete_selection
    frames=[];sources=[];best_heat=None;best_score=-1
    for index,p in enumerate(paths):
        sources.append(source_record(p,index))
        image=read_image(p,max_edge)
        try:record,heat=evaluate_frame(image,region=region,bounds=bounds,heatmap_edge=640)
        except ValueError as exc:raise WorkflowError(str(exc)) from exc
        if record['score']>best_score:best_heat=heat;best_score=record['score']
        frames.append({'index':index,'path':p,'record':record})
        del image,heat
    ranked=sorted(frames,key=lambda item:(-item['record']['score'],item['index']))
    k=max(1,math.ceil(len(ranked)*retain))
    tiles=[]
    for item in ranked[:12]:
        im=read_image(item['path'],360)
        scale=min(240/im.shape[1],134/im.shape[0]);w=max(1,round(im.shape[1]*scale));h=max(1,round(im.shape[0]*scale))
        thumb=np.full((160,240,3),32,np.uint8);thumb[26:26+h,:w]=cv2.resize(im,(w,h),interpolation=cv2.INTER_AREA)
        rw,rh=item['record']['analysis_size'];x0,y0,x1,y1=item['record']['assessment_rect']
        cv2.rectangle(thumb,(round(x0/rw*w),26+round(y0/rh*h)),(round(x1/rw*w)-1,26+round(y1/rh*h)-1),(80,210,230),1)
        cv2.putText(thumb,f"#{item['index']} q={item['record']['score']:.3f}",(5,18),cv2.FONT_HERSHEY_SIMPLEX,.45,(250,250,250),1,cv2.LINE_AA)
        tiles.append(thumb)
    cols=3;rows=math.ceil(len(tiles)/cols)
    contact=np.full((rows*160,cols*240,3),32,np.uint8)
    for i,im in enumerate(tiles):contact[(i//cols)*160:(i//cols+1)*160,(i%cols)*240:(i%cols+1)*240]=im
    _write(dest/'quality_contact_sheet.png',contact)
    colored=cv2.applyColorMap(best_heat,cv2.COLORMAP_TURBO);colored[best_heat==0]=0
    _write(dest/'quality_heatmap.png',colored)
    import csv
    with (dest/'quality_report.csv').open('w',encoding='utf8',newline='') as handle:
        writer=csv.writer(handle)
        writer.writerow(['rank','filename','score','sharpness','noise_proxy','mean_luminance','clipped_fraction','flags','selected','source_index'])
        for rank,item in enumerate(ranked):
            r=item['record'];writer.writerow([rank+1,item['path'].name,r['score'],r['sharpness'],r['noise_proxy'],r['mean_luminance'],r['clipped_fraction'],'; '.join(r['flags']),int(rank<k),item['index']])
    report={'algorithm':'native-RGB-noise-corrected-second-derivative-v1','region':region,'stage':stage,
        'selected':k,'total':len(paths),'suggested_indices':[item['index'] for item in ranked[:k]],
        'ranking':[{'filename':item['path'].name,'source_index':item['index'],**item['record']} for item in ranked],
        'sources':sources,'heatmap_scope':'best frame; actual sampled patches only; black also includes zero detail; independently normalized',
        'memory_policy':'one decoded frame, bounded native patches, one <=640px heatmap',
        'limits':['No face/eye recognition','Scores are within a batch, not aesthetic or subject focus ground truth',
                  'No automatic registration or crop before ranking; requested max_edge controls decode; 0 preserves original dimensions']}
    (dest/'quality_report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    try:data=complete_selection(dest,paths,report,sources,method='frame_select',stage=stage)
    except ValueError as exc:raise WorkflowError(str(exc)) from exc
    return {**data,'detail':f'原像素区域细节与曝光/噪声评分，建议保留 {k}/{len(paths)} 帧；不进行人眼检测或美学审查。'}


def _motion_trail(paths, dest, max_edge, *, auto_align=True, auto_crop=True, size_match=True,
                  threshold=24, opacity=.85, min_area=12, decay=.65, region=(0,0,1,1),
                  selection='all', reference_frame=0, subject_region=(.25,.25,.75,.75),
                  match_confidence=.8, colour_space='linear', stage='composite'):
    from .scene_quality import motion_trail
    imgs,meta,valid_masks=_load_all(paths,max_edge,align_mode='auto' if auto_align else 'none',
        auto_crop=auto_crop and auto_align,size_match=size_match,with_masks=True)
    previews=[]
    masks_archive=zipfile.ZipFile(dest/'motion_masks.zip','w') if stage=='preview' else None
    layers_archive=zipfile.ZipFile(dest/'motion_layers.zip','w') if stage=='preview' else None
    layers=[]
    def preview(index,mask,detail):
        if masks_archive is not None:
            ok,encoded=cv2.imencode('.png',mask,[cv2.IMWRITE_PNG_COMPRESSION,1])
            if not ok:raise WorkflowError('无法编码逐帧运动掩膜')
            masks_archive.writestr(f'{index:04d}.png',encoded.tobytes())
            from .motion_review import save_layer
            layer=save_layer(layers_archive,index,imgs[index],mask,detail['weight'])
            if layer is not None:layers.append(layer)
        image=imgs[index]
        scale=min(1.,320/image.shape[1],240/image.shape[0])
        size=(max(1,round(image.shape[1]*scale)),max(1,round(image.shape[0]*scale)))
        tile=cv2.resize(image,size,interpolation=cv2.INTER_AREA)
        selected=cv2.resize(mask,size,interpolation=cv2.INTER_NEAREST)>0
        tile[selected]=np.uint8(tile[selected].astype(np.float32)*.55+np.array([0,255,0])*.45)
        match=detail['selection']
        rect=match.get('rect')
        if rect:
            x0,y0,x1,y1=[round(v*scale) for v in rect]
            cv2.rectangle(tile,(x0,y0),(x1-1,y1-1),(0,255,255),1)
        canvas=np.full((268,320,3),24,np.uint8)
        # Fixed tiles keep the frame number/status readable for every aspect ratio.
        canvas[28:28+tile.shape[0],:tile.shape[1]]=tile
        text=f"{index:03d} {match['status']}"
        if 'score' in match:text+=f" {match['score']:.3f}"
        cv2.putText(canvas,text,(5,18),cv2.FONT_HERSHEY_SIMPLEX,.43,(240,240,240),1,cv2.LINE_AA)
        previews.append(canvas)
    try:
        result,bg,mask,counts,report=motion_trail(imgs,threshold=int(threshold),opacity=float(opacity),min_area=int(min_area),decay=float(decay),region=region,
            selection=selection,reference_frame=reference_frame,subject_region=subject_region,
            match_confidence=match_confidence,colour_space=colour_space,render=stage=='composite',on_mask=preview,
            valid_masks=valid_masks)
    except ValueError as exc:
        raise WorkflowError(str(exc)) from exc
    finally:
        if masks_archive is not None:masks_archive.close()
        if layers_archive is not None:layers_archive.close()
    outputs=[]
    for name,img in [('motion_composite.png',result),('background.png',bg),('motion_mask.png',mask),('motion_count.png',counts)]:
        if img is not None:
            _write(dest/name,img);outputs.append(name)
    while len(previews)%4:previews.append(np.full_like(previews[0],24))
    contact=np.vstack([np.hstack(previews[i:i+4]) for i in range(0,len(previews),4)])
    _write(dest/'motion_preview.jpg',contact)
    outputs+=['motion_preview.jpg','motion_report.json']
    if stage=='preview':
        outputs.remove('motion_preview.jpg');outputs.insert(0,'motion_preview.jpg')
        outputs.append('motion_masks.zip')
        report['full_size_frame_masks']='motion_masks.zip; zero-based frame index PNGs'
    report['registration']=meta
    report['frame_names']=[p.name for p in paths]
    (dest/'motion_report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    receipt={}
    if stage=='preview':
        from .motion_review import seal_review
        receipt={'motion_preparation':seal_review(dest,layers,bg.shape,float(opacity),colour_space)}
        outputs+=['motion_layers.zip','motion_review.json']
    detail=('仅输出逐帧掩膜预览；检查后将处理阶段改为确认合成' if stage=='preview' else '运动轨迹合成；附逐帧预览、背景、遮罩和热度报告')
    return {'outputs':outputs,**receipt,'detail':f'{len(imgs)} 帧；{detail}；请逐帧确认主体掩膜'}


def _gradient_blend(paths,dest,max_edge,*,auto_align=False,auto_crop=False,size_match=True,
                    direction='horizontal',easing='smooth',colour_space='linear',exposure_match='off',
                    sequence_order='import',stage='render'):
    return _temporal_composite(paths,dest,max_edge,method='gradient_blend',auto_align=auto_align,
        auto_crop=auto_crop,size_match=size_match,direction=direction,easing=easing,
        colour_space=colour_space,exposure_match=exposure_match,sequence_order=sequence_order,stage=stage)


def _deflicker_timelapse(paths,dest,max_edge,fps=24,*,auto_align=False,
                        auto_crop=False,size_match=True,strength=.85,
                        smoothing_window=7,max_correction_ev=.5,sequence_order='import',
                        colour_space='linear',metering_region=(.2,.2,.8,.8),stage='render'):
    from .temporal_quality import (order_sequence, deflicker_curve,
                                   encode_sequence, frame_timeline, render_luminance_graph)
    from .temporal_exposure import measure_luminance, correction_preview
    from .size_matching import size_plan, match_frame
    if stage not in {'preview','render'}:
        raise WorkflowError('去闪烁处理阶段无效')
    try:
        ordered,ordering=order_sequence(paths,sequence_order)
    except ValueError as exc:
        raise WorkflowError(str(exc)) from exc
    if int(smoothing_window) != smoothing_window:
        raise WorkflowError('亮度平滑窗口必须是奇数整数')
    aligned=None;geometry=None
    if auto_align:
        aligned,geometry=_load_all(ordered,max_edge,align_mode='auto',
                            auto_crop=auto_crop,size_match=size_match)
    try:
        shapes=([im.shape for im in aligned] if aligned is not None else
                [read_image(path,max_edge).shape for path in ordered])
        size,_=size_plan(shapes,enabled=size_match)
        def frame(index):
            image=aligned[index] if aligned is not None else read_image(ordered[index],max_edge)
            return match_frame(image,size)
        measured=[measure_luminance(frame(i),colour_space=colour_space,region=metering_region)
                  for i in range(len(ordered))]
        lumin=[m[0] for m in measured]
        ev,report=deflicker_curve(lumin,strength=strength,window=int(smoothing_window),
                                  max_ev=max_correction_ev,
                                  reliable=[m[1]['reliable'] for m in measured] if colour_space=='linear' else None)
        # Inspect start/middle/end and the largest corrections before video.
        indices=sorted({0,len(ordered)//2,len(ordered)-1,int(np.argmin(ev)),int(np.argmax(ev))})
        preview=correction_preview(indices,(frame(i) for i in indices),ev,
                                   region=metering_region,colour_space=colour_space)
        _write(dest/'deflicker_preview.jpg',preview)
        codec=None
        if stage=='render':
            codec=encode_sequence(ordered,dest/'deflicker.mp4',read_image=read_image,
                              max_edge=max_edge,fps=fps,size_match=size_match,
                              correction_ev=ev,aligned_images=aligned,
                              correction_space=colour_space,frame_shapes=shapes)
    except WorkflowCancelled:raise
    except (ValueError,RuntimeError) as exc:
        raise WorkflowError(f'延时去闪烁失败：{exc}') from exc
    report.update({'encoding':codec,'ordering':ordering,'auto_align':bool(auto_align),
                   'registration':geometry,'processing_stage':stage,'colour_space':colour_space,
                   'measurement_units':'log2 linear Rec.709 luminance (relative EV)' if colour_space=='linear' else 'log2 gamma-encoded 8-bit luminance (legacy)',
                   'metering_region':list(metering_region),'metering':[m[1] for m in measured],
                   'preview_frame_indices':indices,
                   'correction':'sRGB decode → 2^EV linear gain → sRGB encode, 256-entry per-frame LUT' if colour_space=='linear' else 'legacy gamma-encoded channel gain',
                   'precision':'8-bit SDR source/output; approximate sRGB-linear correction, not calibrated RAW radiance'})
    if report['unreliable_metering_frames']:
        report['warnings'].append('Insufficient unclipped midtones: correction is disabled for unreliable metering frames.')
    (dest/'deflicker_report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    _write(dest/'luminance_curve.png',render_luminance_graph(report))
    frame_timeline(ordered,ordered=ordering,luminance=lumin,correction_ev=ev,
                   report_path=dest/'sequence_timeline.csv')
    outputs=['luminance_curve.png','deflicker_report.json','sequence_timeline.csv','deflicker_preview.jpg']
    if stage=='render':outputs.insert(0,'deflicker.mp4')
    else:
        from .video_review import freeze_sequence
        try:
            receipt=freeze_sequence(dest,ordered,(frame(i) for i in range(len(ordered))),shapes=shapes,fps=fps,
                method='deflicker',ordering=ordering,correction_ev=ev,correction_space=colour_space,size_match=size_match)
        except WorkflowCancelled:raise
        except (ValueError,RuntimeError) as exc:raise WorkflowError(f'冻结去闪烁视频帧失败：{exc}') from exc
        outputs+=['video_contact_sheet.jpg','video_review.json']
    unit='EV' if colour_space=='linear' else 'log2 sRGB'
    return {'outputs':outputs,
            **({'video_preparation':receipt} if stage=='preview' else {}),
            'detail':f'{len(ordered)} 帧局部趋势亮度校正，最大补偿 {report["max_applied_correction_ev"]:.2f} {unit}；'+
                     ('已冻结实际补偿帧，检查后选择顺序、帧率及裁切确认编码' if stage=='preview' else '附曲线和测光区域检查图')}


def _clahe_single(paths,dest,max_edge,*,clip=2.0,tile_grid=8,mix=.75,shadow_protect=.6,stage='render'):
    from .contrast_quality import enhance_contrast
    from .contrast_review import save_preview
    if stage not in {'preview','render'}:raise WorkflowError('局部对比处理阶段无效')
    image=read_image(paths[0],max_edge)
    try:
        out,change,report,gate=enhance_contrast(image,clip=clip,grid=tile_grid,mix=mix,
            shadow_protect=shadow_protect,return_gate=True)
    except ValueError as exc:raise WorkflowError(str(exc)) from exc
    report.update(phase=stage,dimensions=list(image.shape[1::-1]),max_edge=max_edge,
        decode={'working_bit_depth':8,'source_extension':paths[0].suffix.lower(),
                'raw_settings':'output_bps=8,use_camera_wb=True,no_auto_bright=True' if paths[0].suffix.lower() in RAW_EXTENSIONS else None})
    name='contrast_candidate.png' if stage=='preview' else 'local_contrast.png'
    _write(dest/name,out);_write(dest/'contrast_change.png',change);_write(dest/'contrast_gate.png',gate)
    (dest/'contrast_report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    receipt=save_preview(dest,image,out,change,gate,review=stage=='preview')
    data={'outputs':[name,'contrast_change.png','contrast_gate.png','contrast_preview.jpg','contrast_reference.png','contrast_report.json'],
        'detail':'保边基础亮度CLAHE与线性RGB共同增益；检查原尺寸噪声、色彩和自然梯度后确认导出。'}
    if stage=='preview':data['contrast_preparation']=receipt
    return data


def _astro_stretch(paths,dest,max_edge,*,strength=8.0,black_point=0.,highlight_protect=.7,stretch_encoding='srgb',stretch_normalization='percentile',background_parameters=None,astro_denoise_strength=0.,stage='render'):
    from .tonal_quality import astro_asinh_luminance
    from .astro_stretch_review import finish
    if stage not in {'preview','render'}:raise WorkflowError('天文拉伸阶段无效')
    if paths[0].suffix.lower() in RAW_EXTENSIONS | {'.fits','.fit','.fts','.tif','.tiff'}:
        from .editing import read_working, linear_to_srgb, srgb_profile
        from .tonal_quality import astro_asinh_linear
        import tifffile
        rgb,source = read_working(paths[0],max_edge,encoding=stretch_encoding)
        from .astro_background import process_background
        try:
            corrected,background,extras=process_background(rgb,background_parameters or {},dest,'astro_stretch')
        except ValueError as exc:
            raise WorkflowError(str(exc)) from exc
        from .astro_denoise import linear_multiscale_denoise
        try:
            rgb,denoise=linear_multiscale_denoise(corrected,strength=float(astro_denoise_strength))
        except ValueError as exc:
            raise WorkflowError(str(exc)) from exc
        denoise['input_stage']='background_corrected' if background['applied'] else 'decoded_linear'
        denoise['linear_output']='astro_denoised.fits' if denoise['applied'] else None
        out,gain,report = astro_asinh_linear(rgb,strength=strength,black_point=black_point,highlight_protect=highlight_protect,
                                            normalization=stretch_normalization)
        display = linear_to_srgb(out)
        _write(dest/'astro_stretch.png',np.uint8(np.clip(display[...,::-1]*255+.5,0,255)))
        _write(dest/'astro_gain_map.png',gain)
        tifffile.imwrite(dest/'astro_stretch.tiff',np.uint16(np.clip(display*65535+.5,0,65535)),
                         photometric='rgb',iccprofile=srgb_profile(),metadata=None)
        report.update(source=source,working_bit_depth=32,output_bit_depth=16,background=background,denoise=denoise)
        if stage=='preview':
            from astropy.io import fits
            fits.writeto(dest/'astro_stretch_input.fits',np.moveaxis(rgb,-1,0),
                fits.Header({'ORIGIN':'PhotoStudio','COLORSPC':source['working_space'],'PRLPIPE':'pre-stretch-v1'}),overwrite=True)
            extras.append('astro_stretch_input.fits')
        if denoise.get('applied'):
            from astropy.io import fits
            fits.writeto(dest/'astro_denoised.fits',np.moveaxis(rgb,-1,0),
                         fits.Header({'ORIGIN':'PhotoStudio','COLORSPC':source['working_space'],'PRLPIPE':'linear-denoise-v1'}),overwrite=True)
            extras.append('astro_denoised.fits')
        if background['applied']:
            from astropy.io import fits
            fits.writeto(dest/'astro_background_corrected.fits',np.moveaxis(corrected,-1,0),
                         fits.Header({'ORIGIN':'PhotoStudio','COLORSPC':source['working_space'],'PRLPIPE':'linear-background-v1'}),overwrite=True)
            extras.append('astro_background_corrected.fits')
        (dest/'astro_stretch_report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
        return finish(dest,{'outputs':['astro_stretch.png','astro_stretch.tiff','astro_gain_map.png','astro_stretch_report.json',*extras],
                'detail':'线性浮点亮度联动 asinh 拉伸，16 位 sRGB TIFF 与显示预览；TIFF 线性解释须与来源一致'},rgb,stage=stage,linear=True)
    if (background_parameters or {}).get('background_mode','off') != 'off':
        raise WorkflowError('背景处理需要线性 RAW、FITS 或已确认编码的 TIFF，请使用线性原片')
    if astro_denoise_strength > 0:
        raise WorkflowError('线性天文降噪需要 RAW、FITS 或已确认编码的 TIFF；JPEG/PNG 请将线性降噪强度设为 0')
    image=read_image(paths[0],max_edge)
    try:
        out,gain,report=astro_asinh_luminance(image,strength=strength,black_point=black_point,highlight_protect=highlight_protect)
    except ValueError as exc:
        raise WorkflowError(str(exc)) from exc
    _write(dest/'astro_stretch.png',out)
    _write(dest/'astro_gain_map.png',gain)
    (dest/'astro_stretch_report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    return finish(dest,{'outputs':['astro_stretch.png','astro_gain_map.png','astro_stretch_report.json'],
            'detail':'亮度耦合反双曲正弦显示拉伸，保留相对色彩并保护亮星；8-bit SDR 非线性素材，非校准 RAW。'},image,stage=stage,linear=False)


def _channel_align(paths,dest,max_edge,*,max_shift=15,reference='green',feature='edges',region=(0.,0.,1.,1.)):
    from .channel_quality import align_rgb
    from .model_manager import sha256
    source_hash=sha256(paths[0])
    image=read_image(paths[0],max_edge)
    try:out,heat,diagnostics,mask=align_rgb(image,max_shift=max_shift,reference=reference,feature=feature,
                                         region=region,return_support=True)
    except ValueError as exc:raise WorkflowError(str(exc)) from exc
    if sha256(paths[0])!=source_hash:raise WorkflowError('通道配准期间原片已改变，请重试')
    diagnostics['source']={'sha256':source_hash,'max_edge':max_edge,'working_dtype':'uint8',
        'working_space':'display-referred BGR from shared decoder; no scene-linear or RAW-native registration',
        'raw_decode':'output_bps=8,use_camera_wb=True,no_auto_bright=True' if paths[0].suffix.lower() in RAW_EXTENSIONS else None}
    _write(dest/'rgb_aligned.png',out)
    _write(dest/'channel_residual.png',heat)
    _write(dest/'rgb_valid_mask.png',mask)
    from .panorama_review import crop_preview
    _write(dest/'rgb_crop_preview.jpg',crop_preview(out,mask,diagnostics['suggested_crop_xywh']))
    (dest/'rgb_registration_report.json').write_text(json.dumps(diagnostics,ensure_ascii=False,indent=2),encoding='utf8')
    from .channel_review import preparation_receipt
    receipt=preparation_receipt(dest,out.shape,diagnostics['suggested_crop_xywh'])
    return {'outputs':['rgb_aligned.png','channel_residual.png','rgb_valid_mask.png','rgb_crop_preview.jpg','rgb_registration_report.json'],
            'channel_preparation':receipt,
            'detail':'原像素区域相位定位与ECC亚像素精修；检查真实有效区域后可确认整数裁切，不适用于旋转和径向色差。'}


# Shared parameter definition — exported through /api/parameters to the Studio UI.
from .parameters import validate_parameters

WORKFLOWS = {
    'astro_stack': {'label':'天文校准与星点堆栈','min':3,'run':None},
    'develop': {'label': '照片调整', 'min': 1, 'run': None},
    'hdr_fusion': {'label': '包围曝光融合', 'min': 2, 'run': _hdr_fusion},
    'focus': {'label': '焦点堆栈（Beta）', 'min': 2, 'run': _focus_stack},
    'moon': {'label': '月面帧筛选堆栈（Beta）', 'min': 4, 'run': _moon_stack},
    'median': {'label': '中位数背景恢复', 'min': 3, 'run': None},
    'average': {'label': '时间平均合成', 'min': 2, 'run': None},
    'max': {'label': '亮值轨迹合成', 'min': 2, 'run': None},
    'panorama': {'label': '全景拼接', 'min': 2, 'run': _panorama},
    'timeslice': {'label': '时间切片', 'min': 2, 'run': _timeslice},
    'timelapse': {'label': '延时序列视频', 'min': 2, 'run': _timelapse},
    'spin360': {'label': '360° 物体序列', 'min': 4, 'run': _spin360},
    'colmap3d': {'label': '自动三维重建（需 COLMAP）', 'min': 12, 'run': _colmap_3d},
    'denoise': {'label': '鲁棒多帧降噪', 'min': 3, 'run': _denoise_stack},
    'frame_select': {'label': '帧质量评估与筛选', 'min': 2, 'run': _frame_select},
    'min': {'label': '暗值序列合成', 'min': 2, 'run': None},
    'motion_trail': {'label': '运动轨迹分离合成', 'min': 4, 'run': _motion_trail},
    'gradient_blend': {'label': '时间渐变融合', 'min': 2, 'run': _gradient_blend},
    'deflicker': {'label': '延时序列去闪烁', 'min': 4, 'run': _deflicker_timelapse},
    'clahe': {'label': '局部对比度增强', 'min': 1, 'run': _clahe_single},
    'astro_stretch': {'label': '天文非线性拉伸', 'min': 1, 'run': _astro_stretch},
    'channel_align': {'label': '天文 RGB 通道配准', 'min': 1, 'run': _channel_align},
    'photo_cull': {'label': '自动选片与相似帧筛选', 'min': 2, 'run': None},
    'deblur': {'label': '轻度模糊补偿 / 去拖影', 'min': 1, 'run': None},
    'super_resolution': {'label': 'EDSR 超分辨率放大', 'min': 1, 'run': None},
    'precision_average': {'label': '16 位线性光序列平均', 'min': 2, 'run': None},
}


def run_workflow(method: str, paths: list[Path], dest: Path, max_edge: int = 3200,
                 fps: int = 24, auto_align: bool | None = None, auto_crop: bool | None = None,
                 size_match: bool = True, parameters: dict | None = None,
                 log: Callable[[str], None] | None = None, edit_recipe: dict | None = None, astro_options: dict | None = None,
                 geometry_reference_index: int | None = None) -> dict:
    if method not in WORKFLOWS:
        raise WorkflowError(f'不支持的处理模式：{method}')
    if len(paths) < WORKFLOWS[method]['min']:
        raise WorkflowError(f"该模式至少需要 {WORKFLOWS[method]['min']} 张照片；目前只有 {len(paths)} 张。")
    if method in {'develop', 'clahe', 'astro_stretch', 'channel_align', 'deblur', 'super_resolution'} and len(paths) != 1:
        raise WorkflowError('该模式不支持多张输入，每次处理一张照片，请仅选择当前照片')
    # Temporal workflows preserve explicit import order unless otherwise selected.
    dest.mkdir(parents=True, exist_ok=True)
    parameters = validate_parameters(method, parameters or {})
    if (method=='motion_trail' and parameters.get('motion_selection') in {'reference','sam2'}
            and parameters.get('subject_frame',0)>=len(paths)):
        raise WorkflowError(f'主体参考帧序号超出范围；当前可选 0–{len(paths)-1}')
    if method=='motion_trail' and parameters.get('motion_selection')=='sam2':
        from .motion_video import verified_sam2
        try:verified_sam2()
        except ValueError as exc:raise WorkflowError(str(exc)) from exc
    report = log or (lambda msg: None)
    report('检查与准备素材')
    if method == 'precision_average' and (auto_align or auto_crop) and parameters.get('precision_align','off') == 'off':
        raise WorkflowError('高位深处理请关闭自动对齐/裁切，或明确开启 16 位平移配准')
    from .processing_policy import geometry_settings, processing_plan
    auto_align, auto_crop, size_match = geometry_settings(method, auto_align, auto_crop, size_match)
    report('执行图像处理')
    if method == 'develop':
        from .editing import develop
        if len(paths) != 1:
            raise WorkflowError('照片调整每次处理一张，请在素材序列中仅勾选当前照片')
        data = develop(paths[0], dest, edit_recipe, max_edge)
    elif method == 'astro_stack':
        from .astronomy import astro_stack
        data=astro_stack(paths,dest,max_edge,parameters,astro_options)
    elif method == 'max' and parameters.get('trail_pipeline','legacy')=='linear':
        from .astronomy import star_trails
        if parameters.get('hot_pixel_filter','off')=='on':
            raise WorkflowError('线性星轨暂不使用兼容流程的热像素过滤，请关闭此项或选择兼容精度')
        data=star_trails(paths,dest,max_edge,parameters)
    elif method == 'precision_average':
        alignment = parameters.get('precision_align','off')
        if auto_align and alignment == 'off':
            raise WorkflowError('高位深处理需要先在参数面板明确开启平移配准；否则请关闭自动对齐')
        if auto_crop and alignment == 'off':
            raise WorkflowError('未启用 16 位配准，请关闭自动裁剪')
        from .precision import precision_average
        data = precision_average(paths, dest, max_edge=max_edge,
            assume_linear_tiff=parameters.get('tiff_linear', 'off') == 'on',
            registration=alignment,
            crop_intersection=parameters.get('precision_crop','on')=='on',
            temporal_reject=parameters.get('precision_reject','off'),
            clip_sigma=parameters.get('precision_clip_sigma',3.),
            stage=parameters.get('precision_stage','render'),
            cache_dir=dest.parent.parent / 'cache' / 'linear16')
    elif method in {'median', 'average', 'max', 'min'}:
        data = _simple_composite(paths, dest, method, max_edge, auto_align=auto_align, auto_crop=auto_crop,
                  size_match=size_match, exposure_match=parameters.get('exposure_match','off'),
                  pixel_mode=parameters.get('startrail_pixel_mode','luminance'),
                  hot_pixel_filter=parameters.get('hot_pixel_filter','off')=='on',
                  hot_pixel_threshold=int(parameters.get('hot_pixel_threshold',100)),
                  background_threshold=int(parameters.get('background_threshold',24)),
                  background_mode=parameters.get('background_mode','robust'),
                  background_noise=parameters.get('background_noise','adaptive'),
                  background_stage=parameters.get('background_stage','render'),
                  dark_pixel_mode=parameters.get('dark_pixel_mode','source'),
                  dark_robust=parameters.get('dark_robust','off'),dark_stage=parameters.get('dark_stage','render'),
                  dark_threshold=int(parameters.get('dark_threshold',20)),average_colour=parameters.get('average_colour','linear'),
                  average_stage=parameters.get('average_stage','render'),
                  meter_region=tuple(parameters.get('meter_'+key,default) for key,default in [('left',0.),('top',0.),('right',1.),('bottom',1.)]))
    elif method == 'denoise':
        data = _denoise_stack(paths,dest,max_edge,auto_align=auto_align,auto_crop=auto_crop,size_match=size_match,
            trim_fraction=parameters.get('trim_fraction',.15),clip_sigma=parameters.get('clip_sigma',2.8),
            reference_index=parameters.get('denoise_reference_frame',-1),stage=parameters.get('denoise_stage','render'),
            backend=parameters.get('denoise_backend','reference'),nlm_strength=parameters.get('nlm_strength',10.))
    elif method == 'frame_select':
        data = _frame_select(paths,dest,max_edge,retain=parameters.get('retain',.5),region=parameters.get('quality_region','center'),
            bounds=tuple(parameters.get('quality_'+key,default) for key,default in [('left',.25),('top',.25),('right',.75),('bottom',.75)]),
            stage=parameters.get('selection_stage','export'))
    elif method == 'photo_cull':
        from .advanced import cull_images
        data = cull_images(paths,dest,max_edge,retain=parameters.get('retain',.5),sensitivity=int(parameters.get('similarity_sensitivity',8)),
            region=parameters.get('quality_region','full'),
            bounds=tuple(parameters.get('quality_'+key,default) for key,default in [('left',.25),('top',.25),('right',.75),('bottom',.75)]),
            stage=parameters.get('selection_stage','export'))
    elif method == 'super_resolution':
        from .resolution import super_resolve
        data = super_resolve(paths[0], dest, max_edge, scale=int(parameters.get('sr_scale', '2')),
            strength=parameters.get('sr_strength', .9), tile=int(parameters.get('sr_tile', '192')),
            backend=parameters.get('sr_backend', 'auto'), encoding=parameters.get('sr_input_encoding', 'srgb'),
            ensemble=parameters.get('sr_ensemble', 'single'), stage=parameters.get('sr_stage', 'render'),
            denoise=parameters.get('sr_denoise', 0.), denoise_method=parameters.get('sr_denoise_method', 'bilateral'))
    elif method == 'deblur':
        from .advanced import deblur_photo
        data = deblur_photo(paths,dest,max_edge,mode=parameters.get('mode','conservative'),
                            length=parameters.get('length',7),angle=parameters.get('angle',0),strength=parameters.get('strength',.65),
                            noise_protect=parameters.get('noise_protect',1.),regularization=parameters.get('regularization',.0015),
                            stage=parameters.get('restoration_stage','render'),
                            restoration_tile=int(parameters.get('restoration_tile','512')),
                            restoration_backend=parameters.get('restoration_backend','auto'),
                            restoration_ensemble=parameters.get('restoration_ensemble','single'))
    elif method == 'motion_trail':
        data = _motion_trail(paths,dest,max_edge,auto_align=auto_align,auto_crop=auto_crop,size_match=size_match,threshold=parameters.get('threshold',24),opacity=parameters.get('trail_opacity',.85),
                             min_area=int(parameters.get('minimum_motion_area',12)),decay=parameters.get('trail_decay',.65),
                             region=tuple(parameters.get('motion_'+k,v) for k,v in [('left',0),('top',0),('right',1),('bottom',1)]),
                             selection=parameters.get('motion_selection','all'),reference_frame=int(parameters.get('subject_frame',0)),
                             subject_region=tuple(parameters.get('subject_'+k,v) for k,v in [('left',.25),('top',.25),('right',.75),('bottom',.75)]),
                             match_confidence=parameters.get('subject_confidence',.8),colour_space=parameters.get('motion_colour','linear'),
                             stage=parameters.get('motion_stage','composite'))
    elif method == 'gradient_blend':
        data = _gradient_blend(paths,dest,max_edge,auto_align=auto_align,auto_crop=auto_crop,size_match=size_match,
                                direction=parameters.get('gradient_direction','horizontal'),
                                easing=parameters.get('gradient_easing','smooth'),
                                colour_space=parameters.get('gradient_colour','linear'),
                                exposure_match=parameters.get('gradient_exposure','off'),
            sequence_order=parameters.get('sequence_order','import'),stage=parameters.get('temporal_stage','render'))
    elif method == 'deflicker':
        data = _deflicker_timelapse(paths,dest,max_edge,fps=fps,auto_align=auto_align,auto_crop=auto_crop,size_match=size_match,strength=parameters.get('strength',.85),
                                  smoothing_window=int(parameters.get('smoothing_window',7)),
                                  max_correction_ev=parameters.get('max_correction_ev',.5),
                                  sequence_order=parameters.get('sequence_order','import'),
                                  colour_space=parameters.get('deflicker_colour','linear'),
                                  metering_region=tuple(parameters.get('meter_'+k,v) for k,v in [('left',.2),('top',.2),('right',.8),('bottom',.8)]),
                                  stage=parameters.get('deflicker_stage','render'))
    elif method == 'clahe':
        data = _clahe_single(paths,dest,max_edge,clip=parameters.get('clip',2.),
                             tile_grid=int(parameters.get('tile_grid',8)),mix=parameters.get('contrast_mix',.75),
                             shadow_protect=parameters.get('shadow_protect',.6),stage=parameters.get('contrast_stage','render'))
    elif method == 'astro_stretch':
        data = _astro_stretch(paths,dest,max_edge,strength=parameters.get('strength',8.),
                                 black_point=parameters.get('black_point',0.),
                                 highlight_protect=parameters.get('highlight_protect',.7),
                                 stretch_encoding=parameters.get('stretch_encoding','srgb'),
                                 stretch_normalization=parameters.get('stretch_normalization','percentile'),
                                 background_parameters=parameters,
                                 stage=parameters.get('stretch_stage','render'),
                                 astro_denoise_strength=parameters.get('astro_denoise_strength',0.))
    elif method == 'channel_align':
        data = _channel_align(paths,dest,max_edge,max_shift=parameters.get('max_shift',15),
                              reference=parameters.get('channel_reference','green'),feature=parameters.get('channel_feature','edges'),
                              region=tuple(parameters.get('channel_'+k,v) for k,v in [('left',0.),('top',0.),('right',1.),('bottom',1.)]))
    elif method == 'timelapse':
        data = _timelapse(paths, dest, max_edge, fps=fps, auto_align=auto_align, auto_crop=auto_crop, size_match=size_match,
                         sequence_order=parameters.get('sequence_order','import'),stage=parameters.get('timelapse_stage','render'))
    elif method == 'timeslice':
        data = _timeslice(paths, dest, max_edge, auto_align=auto_align, auto_crop=auto_crop, size_match=size_match,
                          direction=parameters.get('direction','vertical'),
                          feather=parameters.get('feather',0.),colour_space=parameters.get('slice_colour','linear'),
                          stage=parameters.get('temporal_stage','render'),
                          sequence_order=parameters.get('sequence_order','import'))
    elif method == 'colmap3d':
        from .geometry_quality import natural_key
        # Sequential feature matching MUST use angle/capture order, not 1/10/2.
        if parameters.get('matcher') == 'sequential':
            paths = sorted(paths, key=natural_key)
        data = _colmap_3d(paths, dest, max_edge, report, matcher=parameters.get('matcher', 'exhaustive'),
                          minimum_registration=parameters.get('minimum_registration', .4),
                          image_max_edge=int(parameters.get('colmap_image_edge',2400)),
                          camera_mode=parameters.get('colmap_camera_mode','auto'),
                          stage=parameters.get('colmap_stage','render'),image_format=parameters.get('colmap_input_format','source'),
                          dense=parameters.get('colmap_dense','off')=='on',dense_max_edge=int(parameters.get('colmap_dense_edge',960)))
    elif method == 'spin360':
        data = _spin360(paths, dest, max_edge, sequence_order=parameters.get('spin_order','natural'),
                        duplicate_threshold=parameters.get('duplicate_threshold',.018),
                        autoplay=parameters.get('spin_autoplay','off')=='on',
                        speed=int(parameters.get('spin_speed',12)), reverse=parameters.get('spin_reverse','off')=='on',
                        bounds=tuple(parameters.get('spin_'+key,default) for key,default in [('left',.2),('top',.2),('right',.8),('bottom',.8)]),
                        stage=parameters.get('spin_stage','render'),image_format=parameters.get('spin_format','png'))
    elif method in {'hdr_fusion', 'focus', 'moon'}:
        kw = dict(auto_align=auto_align, auto_crop=auto_crop, size_match=size_match)
        if method == 'moon': kw.update(moon_fraction=parameters.get('moon_fraction', .5),
            moon_tile=int(parameters.get('moon_tile', 96)),moon_local_keep=parameters.get('moon_local_keep',.7),
            moon_reference_frame=parameters.get('moon_reference_frame',-1),moon_local_align=parameters.get('moon_local_align','on'),
            moon_stage=parameters.get('moon_stage','render'),moon_backend=parameters.get('moon_backend','native'),
            pss_noise=parameters.get('pss_noise',7),pss_ap_box=parameters.get('pss_ap_box',96))
        if method == 'focus':kw.update(focus_smooth=parameters.get('focus_smooth',3.),stage=parameters.get('focus_stage','render'),
            reference_index=geometry_reference_index)
        if method == 'hdr_fusion': kw.update(ghost_threshold=parameters.get('ghost_threshold', .10),
            reference_index=parameters.get('hdr_reference_frame',-1),stage=parameters.get('hdr_stage','fuse'))
        data = WORKFLOWS[method]['run'](paths, dest, max_edge, **kw)
    elif method == 'panorama':
        data = _panorama(paths, dest, max_edge, pano_confidence=parameters.get('pano_confidence', 1.0),
                         pano_min_matches=int(parameters.get('pano_min_matches', 12)),
                         pano_trim=parameters.get('pano_trim','off')=='on',projection=parameters.get('pano_projection','spherical'))
    else:
        data = WORKFLOWS[method]['run'](paths, dest, max_edge)
    if edit_recipe is not None and method != 'develop':
        from .editing import develop
        primary=next((dest/n for n in data['outputs'] if Path(n).suffix.lower() in {'.tif','.tiff'}),None)
        if primary is None:
            primary=next((dest/n for n in data['outputs'] if Path(n).suffix.lower() in {'.png','.jpg','.jpeg'}),None)
        if primary is None:
            raise WorkflowError('此结果没有静态照片，请在序列导出后调整照片')
        edited=develop(primary,dest/'edited',edit_recipe)
        data['outputs']=[f'edited/{n}' for n in edited['outputs']]+data['outputs']
        data['edit']=edited
    data['method'] = method
    data['inputs'] = len(paths)
    data['files'] = [p.name for p in paths]
    data['auto_align'] = auto_align
    data['auto_crop'] = auto_crop
    data['size_match'] = bool(size_match)
    data['parameters'] = parameters
    data['processing_plan'] = processing_plan(method, parameters)
    report('生成输出与清单')
    (dest / 'manifest.json').write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    if method=='spin360' and 'turntable_preparation' not in data:
        from .turntable_review import package
        package(dest,data)
    if method == 'colmap3d' and 'reconstruction_preparation' not in data:
        package_reconstruction(dest,data)
    return data
