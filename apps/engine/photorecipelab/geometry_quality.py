"""Photographic orbit sequence QA and sparse COLMAP text-model statistics.

Geometry and capture-diagnostic code, not a 360-degree mesh reconstructor.
Original implementation relying on OpenCV & COLMAP's documented formats.
"""
from __future__ import annotations

import math
import re
import struct
from pathlib import Path

import cv2
import numpy as np


def natural_key(path: Path):
    # Uploads and durable asset batches prepend an import index to the original name.
    return [int(s) if s.isdigit() else s.casefold() for s in re.split(r'(\d+)', re.sub(r'^\d{4}_', '', path.name))]


def _roi_appearance(image: np.ndarray) -> tuple[np.ndarray, float, float]:
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    h, w = gray.shape
    # Keep the subject rather than stationary turntable/backdrop dominant.
    y0, y1, x0, x1 = h // 5, h - h // 5, w // 5, w - w // 5
    region = gray[y0:y1, x0:x1]
    region = cv2.resize(region, (96, 96), interpolation=cv2.INTER_AREA)
    blurred = cv2.GaussianBlur(region, (3, 3), .8)
    sharpness = float(cv2.Laplacian(blurred, cv2.CV_32F).var())
    return cv2.resize(blurred, (48, 48), interpolation=cv2.INTER_AREA).astype(np.float32) / 255., float(np.median(gray)), sharpness


def orbit_sequence_report(images: list[np.ndarray], filenames: list[str],
                          *, duplicate_threshold: float = .018, bounds=(.2,.2,.8,.8)) -> dict:
    """Colour-aware appearance and bounded native-pixel detail diagnostics."""
    from .turntable_quality import describe,report
    if len(images)<4 or len(images)!=len(filenames):raise ValueError('360°序列至少四张，文件名数量需一致')
    descriptors=[describe(image,bounds) for image in images]
    return report([d[0] for d in descriptors],[d[1] for d in descriptors],[d[2] for d in descriptors],
        filenames,duplicate_threshold=duplicate_threshold)


def binary_model_counts(model: Path) -> tuple[int, int]:
    """COLMAP .bin header first uint64 is number of registered images/points."""
    values = []
    for filename in ('images.bin', 'points3D.bin'):
        file = model / filename
        if not file.is_file():
            values.append(0)
            continue
        with file.open('rb') as stream:
            first = stream.read(8)
        values.append(struct.unpack('<Q', first)[0] if len(first) == 8 else 0)
    return tuple(values)


def select_sparse_model(models: list[Path]) -> tuple[Path, dict]:
    if not models:
        raise ValueError('COLMAP 没有生成可用稀疏模型')
    ranked = [(binary_model_counts(p), p) for p in models]
    ranked.sort(key=lambda t: (t[0][0], t[0][1]), reverse=True)
    counts, selected = ranked[0]
    return selected, {'chosen_model': selected.name,
                      'models': [{'name':p.name, 'registered_images': c[0], 'points3d': c[1]}
                                 for c, p in ranked],
                      'registered_images': counts[0], 'sparse_points_header': counts[1]}


def summarize_colmap_text(model: Path, total_images: int) -> dict:
    """Read COLMAP TXT files without external deps or executable.

    Each registered image record is followed by a 2D feature line.
    """
    if total_images < 1:
        raise ValueError('无效输入数量')
    from .reconstruction_model import read_text_reconstruction, geometric_quality
    reconstruction = read_text_reconstruction(model)
    names = [image['name'] for image in reconstruction['images'].values()]
    if len(names) > total_images or len(set(names)) != len(names):
        raise ValueError('COLMAP 注册图像数量或名称无效')
    errors = [point['error'] for point in reconstruction['points'].values()]
    tracks = [len(point['track']) for point in reconstruction['points'].values()]
    point_count = len(errors)
    quality = geometric_quality(reconstruction)
    registered = len(names)
    fraction = registered/total_images
    warnings=[]
    if fraction < .5: warnings.append('超过一半输入照片未注册；建议改善视差、纹理和重叠')
    if point_count < 100: warnings.append('有效稀疏点偏少；不能视为高质量三维模型')
    if errors and float(np.median(errors)) > 2.: warnings.append('点云重投影误差偏高，应检查特征误匹配')
    if point_count and quality['reliable_points'] < min(100, point_count//2):
        warnings.append('足够基线、正深度且至少三视角支持的点偏少；请检查弱视差或误匹配')
    return {
        'registered_images': registered, 'input_images': total_images,
        'registration_fraction': round(fraction,5),
        'registered_filenames': names, 'sparse_points': point_count,
        'median_reprojection_error_px': round(float(np.median(errors)),4) if errors else None,
        'median_track_length': round(float(np.median(tracks)),3) if tracks else None,
        'geometric_quality': quality,
        'warnings': warnings,
        'output_type': 'sparse-sfm-point-cloud',
        'not_generated': ['dense point cloud', 'mesh', 'textures', '3d gaussian splatting'],
    }


def infer_shared_intrinsics(paths: list[Path], mode: str = 'auto') -> tuple[bool,dict]:
    """Header-only compatibility entry; oriented source dimensions are required."""
    from .reconstruction_preparation import camera_metadata,camera_decision
    records=[]
    for path in paths:
        metadata=camera_metadata(path);size=metadata['source_size']
        if size and metadata['orientation'] in {5,6,7,8}:size=size[::-1]
        records.append({'camera':metadata,'size':size})
    return camera_decision(records,mode)
