"""Tiled, fidelity-oriented EDSR inference for rendered photographs.

Network layout adapted from Sanghyun Son's EDSR-PyTorch (MIT); see
packages/contracts/licenses/EDSR-PyTorch-MIT.txt. No adversarial training,
multiframe reconstruction, or claim of ground-truth detail recovery.
"""
from __future__ import annotations

import importlib.util
import json
import math
import os
from pathlib import Path
import sys
import threading
import time

import cv2
import numpy as np
import psutil

from .model_manager import fetch_file, sha256
from .operations import WorkflowError
from .task_control import checkpoint

HALO = 40  # Full receptive-field radius is <40 input pixels for both scales.
MAX_OUTPUT_PIXELS = 100_000_000


def model_manifest():
    base = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parents[3]))
    return json.loads((base / 'packages/contracts/resolution-models.json').read_text(encoding='utf8'))


def model_root():
    return Path(os.environ.get('PRL_SR_MODEL_ROOT',
        str(Path(os.environ.get('PRL_WORKSPACE', './workspace')) / 'private/resolution-models'))).resolve()


def model_entry(scale):
    item = next((m for m in model_manifest()['models'] if m['scale'] == scale), None)
    if item is None:
        raise WorkflowError('超分辨率仅支持 2× 或 4×')
    return item


def verified_model(scale):
    item = model_entry(scale)
    path = model_root() / item['name']
    if not path.is_file() or path.stat().st_size != item['bytes'] or sha256(path) != item['sha256']:
        raise WorkflowError(f'请先安装并校验 EDSR {scale}× 权重：python scripts/super_resolution.py install --scale {scale}')
    return path, item


def model_status():
    items = []
    for item in model_manifest()['models']:
        try:
            verified_model(item['scale'])
            installed = True
        except WorkflowError:
            installed = False
        items.append({**item, 'installed': installed})
    return {'runtime_installed': importlib.util.find_spec('torch') is not None, 'items': items}


def install_model(scale, cancel=None, progress=None):
    item = model_entry(scale)
    model_root().mkdir(parents=True, exist_ok=True)
    fetch_file(item['url'], model_root() / item['name'], item['bytes'], item['sha256'],
               cancel or threading.Event(), progress or (lambda n: None))
    return item


def build_edsr(scale, cpu_stripe=128):
    """Official baseline: 16 residual blocks, 64 features, RGB range 255."""
    import torch
    from torch import nn
    from torch.nn import functional as F

    class Conv(nn.Conv2d):
        def forward(self, x):
            if (x.device.type != 'cpu' or not cpu_stripe or x.shape[2] <= cpu_stripe
                    or self.kernel_size != (3, 3) or torch.is_grad_enabled()):
                return super().forward(x)
            # Bound im2col/BLAS scratch at the 2x feature tail, too. Padding
            # belongs to this convolution, so one real row of context suffices.
            h, w = x.shape[-2:]
            output = x.new_empty((x.shape[0], self.out_channels, h, w))
            for y in range(0, h, cpu_stripe):
                end = min(h, y + cpu_stripe)
                a, b = max(0, y - 1), min(h, end + 1)
                strip = F.pad(x[:, :, a:b], (0, 0, int(y == 0), int(end == h)))
                output[:, :, y:end] = F.conv2d(strip, self.weight, self.bias, padding=(0, 1))
            return output

    class ResidualBlock(nn.Module):
        def __init__(self):
            super().__init__()
            self.body = nn.Sequential(Conv(64, 64, 3, padding=1), nn.ReLU(True),
                                      Conv(64, 64, 3, padding=1))

        def forward(self, x):
            return self.body(x) + x

    class EDSR(nn.Module):
        def __init__(self):
            super().__init__()
            self.sub_mean = Conv(3, 3, 1)
            self.add_mean = Conv(3, 3, 1)
            self.head = nn.Sequential(Conv(3, 64, 3, padding=1))
            self.body = nn.Sequential(*[ResidualBlock() for _ in range(16)], Conv(64, 64, 3, padding=1))
            up = []
            for _ in range(int(math.log2(scale))):
                up += [Conv(64, 256, 3, padding=1), nn.PixelShuffle(2)]
            self.tail = nn.Sequential(nn.Sequential(*up), Conv(64, 3, 3, padding=1))

        def forward(self, x):
            x = self.head(self.sub_mean(x))
            return self.add_mean(self.tail(self.body(x) + x))

    model_entry(scale)
    return EDSR()


def select_backend(torch, requested):
    available = {'cpu'}
    if torch.backends.mps.is_available():
        available.add('mps')
    if torch.cuda.is_available():
        available.add('cuda')
    if requested == 'auto':
        return 'cuda' if 'cuda' in available else 'mps' if 'mps' in available else 'cpu'
    if requested not in available:
        raise WorkflowError('当前设备不支持所选计算后端')
    return requested


def check_output_budget(height, width, scale, tile, *, model_inference=True):
    pixels = height * width * scale * scale
    if pixels > MAX_OUTPUT_PIXELS:
        raise WorkflowError('放大后超过 100 MP，请降低输入边长或选择 2×')
    # Full RGB result, interpolation, export temporaries + bounded activations.
    scratch = (tile + 2 * HALO)**2 * 64 * 4 * 64 + 256 * 1024**2 if model_inference else 0
    estimate = height * width * 36 + pixels * 48 + scratch
    memory = psutil.virtual_memory()
    if estimate > min(memory.available * .75, memory.total * .6):
        raise WorkflowError('超分辨率预计内存不足，请降低输入边长或分块尺寸')
    return estimate


def tiled_inference(rgb, model, scale, tile, backend, ensemble='single'):
    """Discard context, retain each core once: no feathered seams or double edges."""
    import torch
    if ensemble not in {'single', 'x8'}:
        raise WorkflowError('未知超分辨率集成模式')
    h, w = rgb.shape[:2]
    output = np.empty((h * scale, w * scale, 3), np.float32)
    count = math.ceil(h / tile) * math.ceil(w / tile)
    done = 0
    # Reuse ONE context shape, shifting it inward at borders. Variable final
    # blocks cause native convolution workspaces/graphs to accumulate per shape.
    # Extra real context is safe; artificial outer padding changes network bias
    # propagation and would fail equivalence to whole-image inference.
    context_h, context_w = min(h, tile + 2 * HALO), min(w, tile + 2 * HALO)
    with torch.inference_mode():
        for y in range(0, h, tile):
            for x in range(0, w, tile):
                checkpoint(f'超分辨率分块 {done + 1}/{count}')
                y1, x1 = min(h, y + tile), min(w, x + tile)
                a, b = max(0, min(y - HALO, h - context_h)), max(0, min(x - HALO, w - context_w))
                c, d = a + context_h, b + context_w
                tensor = torch.from_numpy(np.ascontiguousarray(rgb[a:c, b:d].transpose(2, 0, 1))).unsqueeze(0)
                tensor = tensor.to(backend) * 255.
                target = output[y*scale:y1*scale, x*scale:x1*scale]
                target.fill(0)
                passes = 8 if ensemble == 'x8' else 1
                # Same dihedral transforms/inverse order as the pinned author's
                # forward_x8. Stream one orientation/core at a time, never keep
                # eight full output frames or average already clipped pixels.
                for orientation in range(passes):
                    checkpoint(f'超分辨率分块 {done + 1}/{count} · 方向 {orientation + 1}/{passes}')
                    transformed = tensor
                    if orientation & 1:
                        transformed = transformed.flip(-1)
                    if orientation & 2:
                        transformed = transformed.flip(-2)
                    if orientation & 4:
                        transformed = transformed.transpose(-2, -1)
                    predicted = model(transformed.contiguous())
                    if orientation & 4:
                        predicted = predicted.transpose(-2, -1)
                    if orientation & 2:
                        predicted = predicted.flip(-2)
                    if orientation & 1:
                        predicted = predicted.flip(-1)
                    core = predicted[0, :, (y-a)*scale:(y1-a)*scale, (x-b)*scale:(x1-b)*scale]
                    core = core.permute(1, 2, 0).cpu().numpy() / (255. * passes)
                    if not np.isfinite(core).all():
                        raise WorkflowError('超分辨率产生无效像素，请改用 CPU 或检查素材')
                    target += core
                    del transformed, predicted, core
                del tensor
                done += 1
    checkpoint('超分辨率重建完成')
    return output


def super_resolve(path, destination, max_edge=3200, *, scale=2, strength=.9, tile=192,
                  backend='auto', encoding='srgb', ensemble='single', stage='render', denoise=0., denoise_method='bilateral'):
    from .editing import read_working, linear_to_srgb
    model_entry(scale)
    if not math.isfinite(strength) or not 0 <= strength <= 1:
        raise WorkflowError('模型细节混合比例必须为 0–1')
    if ensemble not in {'single', 'x8'} or stage not in {'prepare', 'preview', 'render'}:
        raise WorkflowError('未知超分辨率集成模式或处理阶段')
    if path.suffix.lower() in {'.fits', '.fit', '.fts'}:
        raise WorkflowError('请先完成 FITS 校准和拉伸，导出显示用 TIFF 后再放大')
    checkpoint('读取高位深照片')
    start = time.perf_counter()
    source_identity = {'name': path.name, 'sha256': sha256(path)}
    # Do not use the RAW preview half-size decoder in read_working(edge<=2400).
    rgb, source = read_working(path, 0, encoding)
    original_size = [rgb.shape[1], rgb.shape[0]]
    if max_edge and max(rgb.shape[:2]) > max_edge:
        ratio = max_edge / max(rgb.shape[:2])
        rgb = cv2.resize(rgb, (max(1, round(rgb.shape[1]*ratio)), max(1, round(rgb.shape[0]*ratio))), interpolation=cv2.INTER_AREA)
    input_clipped = float(np.mean(np.any((rgb < 0) | (rgb > 1), axis=2)))
    rgb = np.clip(linear_to_srgb(rgb), 0, 1)
    from .resolution_input import condition_input, save_preparation
    # Preparation has no model dependency and budgets only input-sized files.
    # It may be used to crop a large source before allocating any SR activations.
    if stage == 'prepare':
        check_output_budget(*rgb.shape[:2], 1, 0, model_inference=False)
        from .resolution_review import disk_budget
        disk_budget(destination, rgb.shape[0] * rgb.shape[1], preview=True, model=False)
    else:
        check_output_budget(*rgb.shape[:2], scale, tile, model_inference=strength > 0)
    original = rgb
    rgb, conditioning = condition_input(rgb, denoise, method=denoise_method)
    metadata = {'source': source, 'source_identity': source_identity, 'original_size': original_size,
        'input_max_edge': max_edge, 'input_clipped_fraction': input_clipped, 'input_preprocessing': conditioning}
    if stage == 'prepare':
        return save_preparation(Path(destination), original, rgb, metadata,
            {'sr_scale': str(scale), 'sr_strength': strength, 'sr_tile': str(tile), 'sr_backend': backend, 'sr_ensemble': ensemble})
    del original
    return render_resolution(rgb, destination, metadata, scale=scale, strength=strength, tile=tile,
                             backend=backend, ensemble=ensemble, stage=stage, started=start)


def render_resolution(rgb, destination, metadata, *, scale=2, strength=.9, tile=192,
                      backend='auto', ensemble='single', stage='preview', core_rect=None, started=None):
    """Infer checked float sRGB, optionally retaining an input ROI's full context."""
    model_entry(scale)
    if stage not in {'preview', 'render'} or ensemble not in {'single', 'x8'}:
        raise WorkflowError('未知超分辨率处理或方向模式')
    if type(strength) not in (int, float) or not math.isfinite(strength) or not 0 <= strength <= 1:
        raise WorkflowError('模型细节混合比例必须为0–1')
    start = time.perf_counter() if started is None else started
    use_model = strength > 0
    item = None
    device = 'cpu'
    if use_model:
        try:
            import torch
        except ImportError as exc:
            raise WorkflowError('超分辨率需要可选运行时：pip install -e "./apps/engine[resolution]"') from exc
        weight_path, item = verified_model(scale)
        device = select_backend(torch, backend)
    estimate = check_output_budget(*rgb.shape[:2], scale, tile, model_inference=use_model)
    x, y, cw, ch = core_rect if core_rect is not None else [0, 0, rgb.shape[1], rgb.shape[0]]
    from .resolution_review import disk_budget
    disk_budget(destination, cw * ch * scale**2, preview=stage == 'preview', model=use_model)
    infer_seconds = 0.
    if use_model:
        checkpoint('加载已校验的 EDSR 权重')
        previous_threads = torch.get_num_threads()
        model = None
        try:
            torch.set_num_threads(max(1, min(8, cv2.getNumThreads())))
            model = build_edsr(scale)
            model.load_state_dict(torch.load(weight_path, map_location='cpu', weights_only=True), strict=True)
            model.eval().requires_grad_(False).to(device)
            infer_start = time.perf_counter()
            result = tiled_inference(rgb, model, scale, tile, device, ensemble)
            infer_seconds = time.perf_counter() - infer_start
        except torch.OutOfMemoryError as exc:
            raise WorkflowError('超分辨率内存不足，请减小分块尺寸或输入边长') from exc
        finally:
            del model
            if device == 'mps':
                torch.mps.empty_cache()
            elif device == 'cuda':
                torch.cuda.empty_cache()
            torch.set_num_threads(previous_threads)
    checkpoint('生成插值对照和高位深输出')
    baseline = cv2.resize(rgb, (rgb.shape[1] * scale, rgb.shape[0] * scale), interpolation=cv2.INTER_LANCZOS4)
    if core_rect is not None:
        # Restrict after model/interpolation: cropping inputs without real halo
        # would create artificial network padding and change the retained edge.
        baseline = baseline[y*scale:(y+ch)*scale, x*scale:(x+cw)*scale]
        if use_model:
            result = result[y*scale:(y+ch)*scale, x*scale:(x+cw)*scale]
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    if stage == 'preview':
        from .resolution_review import freeze_candidates
        freeze_candidates(destination, result if use_model else None, baseline)
    from .resolution_review import write_outputs
    statistics = write_outputs(destination, result if use_model else None, baseline, strength)
    report = {'algorithm': 'EDSR baseline / L1 reconstruction' if use_model else 'Lanczos4 interpolation', 'version': 4,
        'phase': stage, 'ensemble': ensemble if use_model else 'single', 'passes_per_tile': (8 if ensemble == 'x8' else 1) if use_model else 0,
        'scale': scale, 'strength': strength, 'backend': device, 'model_inference': use_model,
        'torch_version': torch.__version__ if use_model else None,
        'model': item, 'model_source': model_manifest()['source'], 'model_license': model_manifest()['license'],
        **metadata, 'input_size': [cw, ch], 'inference_input_size': [rgb.shape[1], rgb.shape[0]],
        'output_size': [cw * scale, ch * scale], 'tile_core': tile, 'tile_context': HALO,
        'cpu_convolution_stripe': 128 if use_model and device == 'cpu' else None,
        'estimated_memory_bytes': estimate, 'inference_seconds': round(infer_seconds, 4),
        **statistics,
        'difference_map_gain': 4, 'output_encoding': 'sRGB IEC61966-2.1 / embedded ICC',
        'working_bit_depth': 32, 'output_bit_depth': 16,
        'detail_basis': ('single-image learned reconstruction; no new measured samples; inspect fine text, faces and repeating patterns'
                         if use_model else 'interpolation only; no learned reconstruction'),
        'order': ['decode and ICC to linear RGB', 'optional input size limit', 'encode float sRGB',
                  'optional input denoising; see input_preprocessing for actual method and precision',
                  *(['EDSR with full tile context' + (' / x8 self-ensemble' if ensemble == 'x8' else ''), 'mix with Lanczos'] if use_model else ['Lanczos4 interpolation']),
                  'clip SDR range and export'],
        'seconds': round(time.perf_counter() - start, 4)}
    (destination / 'resolution_report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf8')
    receipt = {}
    if stage == 'preview':
        from .resolution_review import preview_receipt
        receipt['resolution_preparation'] = preview_receipt(destination, use_model)
    return {**receipt, 'outputs': ['super_resolution.png', 'super_resolution.tiff', 'interpolation.png', 'model_difference.png', 'resolution_report.json'],
        'precision': {'source_bit_depth': metadata['source']['source_bit_depth'], 'working_bit_depth': 32, 'output_bit_depth': 16},
        'execution_backend': f'PyTorch {device}' if use_model else 'OpenCV CPU',
        'detail': (f'EDSR {scale}× · {device}' if use_model else f'Lanczos {scale}× 插值 · 跳过模型') +
                  (' · x8 集成' if use_model and ensemble == 'x8' else '') +
                  ' · 16 位 sRGB TIFF，附插值对照与差异图' +
                  (' · 检查后可调整混合/整数裁切并确认，无需重复推理' if stage == 'preview' else '')}
