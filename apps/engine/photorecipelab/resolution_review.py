"""Freeze unrounded SR candidates; adjust/export without decoding or inference."""
import json
import math
from pathlib import Path
import shutil

import numpy as np
from PIL import Image
import tifffile

from .model_manager import sha256
from .task_control import checkpoint

OUTPUTS = {'super_resolution.png', 'super_resolution.tiff', 'interpolation.png',
           'model_difference.png', 'resolution_report.json'}
BASELINE = 'resolution_pixels/interpolation.npy'
MODEL = 'resolution_pixels/model.npy'


def disk_budget(folder, pixels, *, preview=False, model=True):
    folder = Path(folder)
    while not folder.exists():
        folder = folder.parent
    # TIFF16, worst-case PNGs and temporary writes, plus uncompressed float32.
    required = pixels * (24 + (12 * (1 + int(model)) if preview else 0))
    if shutil.disk_usage(folder).free < required + 256 * 1024**2:
        from .operations import WorkflowError
        raise WorkflowError('超分辨率输出及浮点候选磁盘空间不足，请降低输入尺寸或清理旧结果')
    return required


def freeze_candidates(folder, model, baseline):
    (folder / 'resolution_pixels').mkdir(exist_ok=True)
    for name, image in [(BASELINE, baseline), (MODEL, model)]:
        if image is not None:
            checkpoint('冻结超分辨率浮点候选')
            np.save(folder / name, image, allow_pickle=False)


def preview_receipt(folder, model):
    names = OUTPUTS | {BASELINE} | ({MODEL} if model else set())
    return {'version': 1, 'model_inference': model,
            'hashes': {name: sha256(folder / name) for name in sorted(names)}}


def reviewed(folder, receipt, strength=None, rect=None, *, verify_pixels=True):
    folder = Path(folder)
    if receipt.get('version') != 1 or type(receipt.get('model_inference')) is not bool:
        raise ValueError('超分辨率候选记录无效，请重新预览')
    model = receipt['model_inference']
    names = OUTPUTS | {BASELINE} | ({MODEL} if model else set())
    if set(receipt.get('hashes', {})) != names:
        raise ValueError('超分辨率候选文件列表无效')
    for name in sorted(names if verify_pixels else {'resolution_report.json'}):
        checkpoint('核对超分辨率候选与检查图')
        if sha256(folder / name) != receipt['hashes'][name]:
            raise ValueError('超分辨率候选或检查图已改变，请重新预览')
    report = json.loads((folder / 'resolution_report.json').read_text(encoding='utf8'))
    w, h = report['output_size']
    strength = report['strength'] if strength is None else strength
    if (type(strength) not in (int, float) or not math.isfinite(strength)
            or not 0 <= strength <= 1):
        raise ValueError('模型细节混合比例必须为0–1有限数值')
    if not model and strength != 0:
        raise ValueError('零强度预览没有模型候选，请重新运行模型后调整强度')
    rect = [0, 0, w, h] if rect is None else rect
    if not isinstance(rect, list) or len(rect) != 4 or any(type(v) is not int for v in rect):
        raise ValueError('超分辨率裁切必须是四个整数像素')
    x, y, cw, ch = rect
    if min(x, y) < 0 or min(cw, ch) < 1 or x + cw > w or y + ch > h:
        raise ValueError('超分辨率裁切越界；坐标基于放大后的完整输出')
    for name in [BASELINE] + ([MODEL] if model else []):
        array = np.load(folder / name, mmap_mode='r', allow_pickle=False)
        if array.shape != (h, w, 3) or array.dtype != np.float32:
            raise ValueError('超分辨率浮点候选尺寸或位深不一致')
    return report, strength, rect


def write_outputs(dest, model, baseline, strength, rect=None):
    """Share bounded float mixing/quantization for first render and confirmation."""
    from .editing import srgb_profile
    x, y, w, h = rect if rect is not None else [0, 0, baseline.shape[1], baseline.shape[0]]
    output = tifffile.memmap(dest / 'super_resolution.tiff', shape=(h, w, 3), dtype=np.uint16,
                            photometric='rgb', iccprofile=srgb_profile(), metadata=None)
    preview = np.empty((h, w, 3), np.uint8)
    interpolation = np.empty_like(preview)
    difference = np.empty((h, w), np.uint8)
    clipped, change = 0, 0.
    for row in range(0, h, 128):
        checkpoint('导出超分辨率高位深像素')
        end = min(row + 128, h)
        base = baseline[y + row:y + end, x:x + w]
        pixels = base.copy() if strength == 0 else model[y + row:y + end, x:x + w] * strength + base * (1 - strength)
        if not np.isfinite(pixels).all() or not np.isfinite(base).all():
            raise ValueError('超分辨率浮点候选包含无效像素')
        clipped += int(np.count_nonzero(np.any((pixels < 0) | (pixels > 1), axis=2)))
        delta = np.mean(np.abs(pixels - base), axis=2)
        change += float(np.sum(delta, dtype=np.float64))
        difference[row:end] = np.uint8(np.clip(delta * 4 * 255, 0, 255))
        np.clip(pixels, 0, 1, out=pixels)
        output[row:end] = np.uint16(pixels * 65535 + .5)
        preview[row:end] = np.uint8(np.clip(pixels * 255 + .5, 0, 255))
        interpolation[row:end] = np.uint8(np.clip(base * 255 + .5, 0, 255))
    output.flush()
    del output
    for name, pixels in [('super_resolution.png', preview), ('interpolation.png', interpolation)]:
        checkpoint('保存超分辨率预览与对照')
        Image.fromarray(pixels).save(dest / name, icc_profile=srgb_profile())
    Image.fromarray(difference).save(dest / 'model_difference.png')
    return {'output_clipped_fraction': clipped / (w * h),
            'mean_absolute_difference_to_lanczos': change / (w * h)}


def export_confirmed(folder, receipt, dest, source_job, strength=None, rect=None):
    folder, dest = Path(folder), Path(dest)
    report, strength, rect = reviewed(folder, receipt, strength, rect)
    x, y, w, h = rect
    disk_budget(dest, w * h)
    dest.mkdir(parents=True, exist_ok=True)
    unchanged = strength == report['strength'] and rect == [0, 0, *report['output_size']]
    checkpoint('导出已确认超分辨率像素')
    if unchanged:
        for name in sorted(OUTPUTS - {'resolution_report.json'}):
            checkpoint('复制已检查超分辨率成片')
            shutil.copyfile(folder / name, dest / name)
    else:
        baseline = np.load(folder / BASELINE, mmap_mode='r', allow_pickle=False)
        model = np.load(folder / MODEL, mmap_mode='r', allow_pickle=False) if receipt['model_inference'] else None
        report.update(write_outputs(dest, model, baseline, strength, rect))
    report.update(phase='confirmed', source_job=source_job, source_receipt=receipt,
                  preview_strength=report['strength'], strength=strength, output_size=[w, h],
                  full_output_size=report['output_size'], output_crop_xywh=rect,
                  original_sources_decoded_again=False, geometry_recomputed=False, model_recomputed=False,
                  candidate_bytes_identical=unchanged,
                  confirmation_inference_seconds=0,
                  confirmation_scope='integer output crop and float sRGB blend only; no geometric resampling')
    (dest / 'resolution_report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf8')
    return {'method': 'super_resolution', 'outputs': sorted(OUTPUTS), 'resolution_confirmation': report,
            'precision': {'source_bit_depth': report['source']['source_bit_depth'], 'working_bit_depth': 32, 'output_bit_depth': 16},
            'detail': '已确认超分辨率成片；复用浮点候选调整混合与整数裁切，未重复解码或推理'}
