"""Confirmed integer cropping of saved RGB alignment; no second interpolation."""
import json
from pathlib import Path

import cv2

from .image_io import imread
from .model_manager import sha256
from .task_control import checkpoint

FILES = {'rgb_aligned.png', 'rgb_valid_mask.png', 'channel_residual.png',
         'rgb_crop_preview.jpg', 'rgb_registration_report.json'}


def preparation_receipt(folder, shape, suggested):
    return {'version': 1, 'size': list(shape[1::-1]), 'suggested_crop_xywh': suggested,
            'hashes': {name: sha256(folder/name) for name in sorted(FILES)}}


def reviewed_inputs(folder, receipt, rect):
    if receipt.get('version') != 1 or set(receipt.get('hashes', {})) != FILES:
        raise ValueError('RGB 配准阶段记录无效，请重新配准')
    for name in sorted(FILES):
        checkpoint('核对 RGB 配准产物')
        if sha256(folder/name) != receipt['hashes'][name]:
            raise ValueError('RGB 配准图像或检查产物已改变，请重新配准并检查')
    mask = imread(folder/'rgb_valid_mask.png', cv2.IMREAD_GRAYSCALE)
    if mask is None or list(mask.shape[1::-1]) != receipt['size']:
        raise ValueError('RGB 有效区域尺寸无效')
    if (len(rect) != 4 or any(type(v) is not int for v in rect)):
        raise ValueError('裁切框必须是四个整数像素')
    x, y, w, h = rect
    if min(x, y) < 0 or min(w, h) < 16 or x+w > mask.shape[1] or y+h > mask.shape[0]:
        raise ValueError('RGB 裁切框越界或小于16像素')
    if not (mask[y:y+h, x:x+w] == 255).all():
        raise ValueError('RGB 裁切包含无效的通道补边，请移动或缩小裁切框')
    return rect


def crop_confirmed(folder, receipt, rect, dest, source_job):
    from .operations import _write
    rect = reviewed_inputs(folder, receipt, rect)
    checkpoint('裁切已确认 RGB 对齐像素')
    image = imread(folder/'rgb_aligned.png')
    if image is None or list(image.shape[1::-1]) != receipt['size']:
        raise ValueError('RGB 完整图无法读取或尺寸改变')
    x, y, w, h = rect; dest = Path(dest); dest.mkdir(parents=True, exist_ok=True)
    _write(dest/'rgb_aligned.png', image[y:y+h, x:x+w])
    report = {'pipeline': 'rgb-confirmed-integer-crop-v1', 'source_job': source_job,
        'source_receipt': receipt, 'crop_rect': rect, 'source_size': receipt['size'], 'output_size': [w, h],
        'geometry_recomputed': False, 'resampling': 'none; integer slice of checked RGB pixels'}
    (dest/'rgb_crop_report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf8')
    return {'method': 'channel_align', 'outputs': ['rgb_aligned.png', 'rgb_crop_report.json'],
            'channel_crop': report, 'detail': 'RGB 裁切已确认；只取整数像素，不重复通道配准或插值'}
