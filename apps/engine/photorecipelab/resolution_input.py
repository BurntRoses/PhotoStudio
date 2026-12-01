"""Inspect SR conditioning and approve an input crop before expensive inference."""
import json
import math
from pathlib import Path
import time

import cv2
import numpy as np
from PIL import Image
import tifffile

from .model_manager import sha256
from .operations import WorkflowError
from .task_control import checkpoint

PIXELS = 'resolution_input.npy'
OUTPUTS = {'resolution_input_reference.png', 'resolution_input.png', 'resolution_input.tiff',
           'resolution_input_change.png', 'resolution_input_report.json'}
ALLOWED = {'sr_scale', 'sr_strength', 'sr_tile', 'sr_backend', 'sr_ensemble'}


def condition_input(rgb, amount, *, method='bilateral', stripe_rows=128):
    if type(amount) not in (int, float) or not math.isfinite(amount) or not 0 <= amount <= 25:
        raise WorkflowError('输入降噪尺度必须为0–25有限数值')
    if method not in {'bilateral', 'nlm16'}:
        raise WorkflowError('未知输入降噪方式')
    report = {'mode': 'off', 'requested_method': method, 'amount_dn': amount, 'seconds': 0., 'working_encoding': 'float32 sRGB',
              'assumption': 'user-selected denoising scale; not a measured sensor noise sigma'}
    if amount == 0:
        return rgb, report
    start = time.perf_counter()
    result = np.empty_like(rgb)
    h = rgb.shape[0]
    change = 0.
    halo = 3 if method == 'bilateral' else 13  # patch radius3 + search radius10
    for row in range(0, h, stripe_rows):
        checkpoint('超分辨率前置浮点降噪')
        end = min(row + stripe_rows, h)
        a, b = max(0, row - halo), min(h, end + halo)
        if method == 'bilateral':
            filtered = cv2.bilateralFilter(np.ascontiguousarray(rgb[a:b]), 7, amount * 3 / 255, 2,
                                           borderType=cv2.BORDER_REFLECT_101)
        else:
            encoded = np.uint16(np.clip(rgb[a:b] * 65535 + .5, 0, 65535))
            filtered = cv2.fastNlMeansDenoising(encoded, [amount * 2 * 257], None, 7, 21,
                                              cv2.NORM_L1).astype(np.float32) / 65535
        result[row:end] = filtered[row-a:end-a]
        change += float(np.sum(np.abs(result[row:end] - rgb[row:end]), dtype=np.float64))
    report.update(mode='OpenCV float RGB bilateral' if method == 'bilateral' else 'OpenCV uint16 RGB NLM / L1',
                  context_radius=halo, stripe_rows=stripe_rows,
                  opencv_version=cv2.__version__, mean_absolute_change=change / rgb.size,
                  seconds=round(time.perf_counter() - start, 4),
                  limitations='may remove low-contrast texture; does not model demosaicing, JPEG blocks or camera PSF')
    if method == 'bilateral': report.update(diameter=7, sigma_colour=amount * 3 / 255, sigma_space=2)
    else: report.update(filter_bit_depth=16, norm='L1', h=amount * 2 * 257, template_window=7, search_window=21)
    return result, report


def save_preparation(folder, original, rgb, metadata, settings):
    from .editing import srgb_profile
    folder.mkdir(parents=True, exist_ok=True)
    checkpoint('保存待确认超分辨率输入')
    np.save(folder / PIXELS, rgb, allow_pickle=False)
    for name, image in [('resolution_input_reference.png', original), ('resolution_input.png', rgb)]:
        Image.fromarray(np.uint8(np.clip(image * 255 + .5, 0, 255))).save(folder / name, icc_profile=srgb_profile())
    tifffile.imwrite(folder / 'resolution_input.tiff', np.uint16(np.clip(rgb * 65535 + .5, 0, 65535)),
                     photometric='rgb', iccprofile=srgb_profile(), metadata=None)
    delta = np.mean(np.abs(rgb - original), axis=2)
    Image.fromarray(np.uint8(np.clip(delta * 4 * 255, 0, 255))).save(folder / 'resolution_input_change.png')
    report = {**metadata, 'version': 1, 'phase': 'input-preview', 'input_size': [rgb.shape[1], rgb.shape[0]],
              'suggested_settings': settings, 'model_inference': False, 'difference_map_gain': 4,
              'crop_coordinates': 'integer prepared input pixels, x right, y down; real context retained for inference',
              'working_bit_depth': 32, 'output_bit_depth': 16}
    (folder / 'resolution_input_report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf8')
    hashes = {}
    for name in sorted(OUTPUTS | {PIXELS}):
        checkpoint('核对超分辨率输入检查图')
        hashes[name] = sha256(folder / name)
    return {'method': 'super_resolution', 'outputs': sorted(OUTPUTS),
            'resolution_input_preparation': {'version': 1, 'hashes': hashes},
            'precision': {'source_bit_depth': metadata['source']['source_bit_depth'], 'working_bit_depth': 32, 'output_bit_depth': 16},
            'execution_backend': 'OpenCV CPU', 'detail': '已准备输入，尚未运行模型；检查降噪和细纹后选择整数裁切并确认推理'}


def reviewed_input(folder, receipt, parameters=None, rect=None, *, verify_pixels=True):
    from .parameters import validate_parameters
    if receipt.get('version') != 1 or set(receipt.get('hashes', {})) != OUTPUTS | {PIXELS}:
        raise ValueError('超分辨率输入候选记录无效')
    for name in sorted(OUTPUTS | {PIXELS} if verify_pixels else {'resolution_input_report.json'}):
        checkpoint('核对超分辨率输入候选')
        if sha256(folder / name) != receipt['hashes'][name]:
            raise ValueError('超分辨率输入候选或检查图已改变，请重新准备')
    report = json.loads((folder / 'resolution_input_report.json').read_text(encoding='utf8'))
    if not isinstance(parameters or {}, dict) or set(parameters or {}) - ALLOWED:
        raise ValueError('输入已冻结，确认仅允许修改倍率、混合、分块、后端和方向集成')
    settings = validate_parameters('super_resolution', {**report['suggested_settings'], **(parameters or {})})
    w, h = report['input_size']
    rect = [0, 0, w, h] if rect is None else rect
    if not isinstance(rect, list) or len(rect) != 4 or any(type(v) is not int for v in rect):
        raise ValueError('推理前裁切必须是四个整数输入像素')
    x, y, cw, ch = rect
    if min(x, y) < 0 or min(cw, ch) < 1 or x + cw > w or y + ch > h:
        raise ValueError('推理前裁切超出已检查输入')
    pixels = np.load(folder / PIXELS, mmap_mode='r', allow_pickle=False)
    if pixels.shape != (h, w, 3) or pixels.dtype != np.float32:
        raise ValueError('超分辨率输入浮点像素的尺寸或位深无效')
    return report, settings, rect


def infer_confirmed(folder, receipt, dest, source_job, parameters=None, rect=None):
    from .resolution import HALO, render_resolution
    folder = Path(folder)
    report, settings, rect = reviewed_input(folder, receipt, parameters, rect)
    w, h = report['input_size']
    x, y, cw, ch = rect
    # Lanczos4 needs four pixels; EDSR's complete radius fits in HALO=40.
    a, b = max(0, y - HALO), max(0, x - HALO)
    c, d = min(h, y + ch + HALO), min(w, x + cw + HALO)
    all_pixels = np.load(folder / PIXELS, mmap_mode='r', allow_pickle=False)
    rgb = all_pixels[a:c, b:d]
    if not np.isfinite(rgb).all() or np.any((rgb < 0) | (rgb > 1)):
        raise ValueError('已检查输入包含非有限或超范围像素')
    metadata = {key: report[key] for key in ('source', 'source_identity', 'original_size', 'input_max_edge',
                                           'input_clipped_fraction', 'input_preprocessing')}
    metadata['input_confirmation'] = {'source_job': source_job, 'source_receipt': receipt,
        'full_input_size': [w, h], 'input_crop_xywh': rect, 'context_xywh': [b, a, d-b, c-a],
        'original_sources_decoded_again': False, 'conditioning_recomputed': False,
        'geometry_resampled': False, 'context_radius': HALO,
        'scope': 'crop chosen before inference; retained edges have original context, not artificial padding'}
    data = render_resolution(rgb, dest, metadata, scale=int(settings['sr_scale']), strength=settings['sr_strength'],
        tile=int(settings['sr_tile']), backend=settings['sr_backend'], ensemble=settings['sr_ensemble'],
        core_rect=[x-b, y-a, cw, ch], stage='preview')
    return {'method': 'super_resolution', **data}
