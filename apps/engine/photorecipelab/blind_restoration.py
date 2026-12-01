"""Optional offline Restormer with bounded, explicitly approximate contexts.

Channel attention is global within each context. Overlap reduces boundaries;
it does not make tiled inference equivalent to whole-image inference.
"""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import sys
import threading
import time

import numpy as np
import psutil

from .model_manager import fetch_file, sha256
from .operations import WorkflowError
from .restoration_quality import _bounded, _validate
from .task_control import checkpoint

HALO = 64
OVERLAP = 64


def model_manifest():
    base = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parents[3]))
    return json.loads((base/'packages/contracts/restoration-models.json').read_text(encoding='utf8'))


def model_root():
    return Path(os.environ.get('PRL_RESTORATION_MODEL_ROOT', str(
        Path(os.environ.get('PRL_WORKSPACE', './workspace'))/'private/restoration-models'))).resolve()


def verified_model():
    item = model_manifest()['models'][0]
    path = model_root()/item['name']
    if not path.is_file() or path.stat().st_size != item['bytes'] or sha256(path) != item['sha256']:
        raise WorkflowError('请先安装并校验 Restormer 权重：python scripts/blind_restoration.py install')
    return path, item


def model_status():
    try:
        verified_model()
        installed = True
    except WorkflowError:
        installed = False
    return {'runtime_installed': importlib.util.find_spec('torch') is not None,
            'items': [{**model_manifest()['models'][0], 'installed': installed}]}


def install_model(cancel=None, progress=None):
    item = model_manifest()['models'][0]
    model_root().mkdir(parents=True, exist_ok=True)
    fetch_file(item['url'], model_root()/item['name'], item['bytes'], item['sha256'],
               cancel or threading.Event(), progress or (lambda n: None))
    return item


def _starts(size, core, step):
    last = max(0, size-core)
    result = list(range(0, last+1, step))
    if result[-1] != last:
        result.append(last)
    return result


def check_budget(height, width, tile, ensemble='single'):
    # Measured 512px MPS driver allocation ~4.2 GiB, plus CPU output buffers,
    # model and runtime. Conservative allowance also covers CPU convolution.
    estimate = 768*1024**2 + tile*tile*20000 + height*width*48
    if ensemble == 'flip2':
        # Retain the first float32 RGB prediction while the flipped pass
        # runs, plus its contiguous uint8 input. GPU passes remain sequential.
        estimate += (height+(-height)%8)*(width+(-width)%8)*15
    memory = psutil.virtual_memory()
    if estimate > min(memory.available*.8, memory.total*.65):
        raise WorkflowError('盲去模糊预计内存不足，请降低分块尺寸或输入边长')
    return estimate


def tiled_inference(image, model, tile, backend):
    import torch
    h, w = image.shape[:2]
    # Reflect only the architecture divisibility pad; do not resize or invent
    # extra context around the real image boundary.
    import cv2
    padded = cv2.copyMakeBorder(image, 0, (-h)%8, 0, (-w)%8, cv2.BORDER_REFLECT_101)
    ph, pw = padded.shape[:2]
    ch, cw = min(tile, ph), min(tile, pw)
    core_h = ph if ph <= tile else tile-2*HALO
    core_w = pw if pw <= tile else tile-2*HALO
    ys = _starts(ph, core_h, max(1, core_h-OVERLAP))
    xs = _starts(pw, core_w, max(1, core_w-OVERLAP))
    output = np.zeros((ph, pw, 3), np.float32)
    weights = np.zeros((ph, pw), np.float32)
    # A positive tent partition also handles unusually large final overlaps.
    wy = np.minimum(np.arange(core_h)+1, np.arange(core_h, 0, -1))
    wx = np.minimum(np.arange(core_w)+1, np.arange(core_w, 0, -1))
    weight = np.minimum(wy[:, None]*wx[None, :], OVERLAP**2).astype(np.float32)
    count = len(ys)*len(xs)
    with torch.inference_mode():
        for i, y in enumerate(ys):
            for j, x in enumerate(xs):
                checkpoint(f'盲去模糊上下文 {i*len(xs)+j+1}/{count}')
                a = max(0, min(y-HALO, ph-ch)); b = max(0, min(x-HALO, pw-cw))
                rgb = np.ascontiguousarray(padded[a:a+ch, b:b+cw, ::-1].transpose(2, 0, 1))
                tensor = torch.from_numpy(rgb).unsqueeze(0).to(backend, dtype=torch.float32)/255
                predicted = model(tensor)
                core = predicted[0, :, y-a:y-a+core_h, x-b:x-b+core_w].permute(1, 2, 0).cpu().numpy()
                if not np.isfinite(core).all():
                    raise WorkflowError('盲去模糊产生无效像素，请检查素材或改用 CPU')
                output[y:y+core_h, x:x+core_w] += core[:, :, ::-1]*weight[:, :, None]
                weights[y:y+core_h, x:x+core_w] += weight
                del tensor, predicted, core
    output /= weights[:, :, None]
    return output[:h, :w], {'context_pixels': [cw, ch], 'context_count': count,
        'discarded_halo': HALO, 'core_overlap': OVERLAP, 'blend': 'positive tent partition',
        'global_attention': 'per-context approximation; not whole-image equivalent',
        'architecture_padding': [0, 0, pw-w, ph-h], 'precision': 'float32'}


def ensemble_inference(image, model, tile, backend, ensemble='single'):
    """Optional two-pass self-ensemble, undoing the input flip before averaging.

    Both passes keep the existing approximate per-context attention. No clean
    reference or per-image direction selection enters the prediction.
    """
    if ensemble not in {'single', 'flip2'}:
        raise ValueError('盲去模糊方向平均设置无效')
    checkpoint('盲去模糊方向 1/2' if ensemble == 'flip2' else '盲去模糊原方向')
    predicted, strategy = tiled_inference(image, model, tile, backend)
    if ensemble == 'single':
        return predicted, strategy
    checkpoint('盲去模糊方向 2/2 · 水平翻转')
    flipped_source = np.ascontiguousarray(image[:, ::-1])
    second, second_strategy = tiled_inference(flipped_source, model, tile, backend)
    del flipped_source
    checkpoint('还原方向并平均两次恢复预测')
    predicted += second[:, ::-1]
    predicted *= .5
    del second
    h, w = image.shape[:2]
    return predicted, {**strategy,
        'ensemble': 'identity and horizontal-flip; undo flip then average float32 RGB before source mixing/clipping',
        'inference_passes': 2,
        'context_count_per_pass': [strategy['context_count'], second_strategy['context_count']],
        'context_count': strategy['context_count']+second_strategy['context_count'],
        'additional_cpu_array_bytes_estimate': (h+(-h)%8)*(w+(-w)%8)*15,
        'gpu_passes': 'sequential; same context size and model, no simultaneous two-pass tensors',
        'compute_cost': 'two full inference passes, approximately twice single-pass compute',
    }


def restore_blind(image, *, strength=.65, tile=512, backend='auto', ensemble='single'):
    _validate(image)
    if not _bounded(strength, 0, 1) or type(tile) is not int or tile not in {256, 384, 512}:
        raise ValueError('盲去模糊混合比例须为0–1，分块须为256、384或512')
    if backend not in {'auto', 'cpu', 'mps', 'cuda'}:
        raise ValueError('盲去模糊计算后端无效')
    if ensemble not in {'single', 'flip2'}:
        raise ValueError('盲去模糊方向平均设置无效')
    h, w = image.shape[:2]
    report = {'algorithm': 'Restormer-GoPro', 'mode': 'restormer', 'strength': float(strength),
        'ensemble': ensemble, 'requested_inference_passes': 2 if ensemble == 'flip2' else 1,
        'working_space': '8-bit display BGR decoded to float32 RGB [0,1]',
        'source_is_preserved': True, 'resampling': 'none',
        'change_map': 'mean absolute RGB code difference x4; not luma or confidence',
        'processing_gate': 'uniform requested model mix; not estimated confidence',
        'limitations': ['8-bit SDR only', 'GoPro-trained; real camera shake may differ',
            'Tiled attention is approximate; inspect seams, colour and fine texture',
            'Learned restoration can alter real detail; inspect the reference at 100%']}
    if strength == 0 or np.array_equal(image.min(axis=(0, 1)), image.max(axis=(0, 1))):
        reason = 'zero strength' if strength == 0 else 'spatially constant input; no blur information'
        report.update(applied=False, bypass=reason+'; no torch, weights or inference',
                      changed_pixel_fraction=0., inference_passes=0)
        return image.copy(), np.zeros((h, w), np.uint8), report, np.zeros((h, w), np.uint8)
    checkpoint('核对离线盲去模糊模型')
    path, item = verified_model()
    estimate = check_budget(h, w, tile, ensemble)
    try:
        import torch
    except ImportError as exc:
        raise WorkflowError('请先安装盲去模糊运行时：pip install -e "./apps/engine[resolution]"') from exc
    from .resolution import select_backend
    from .restormer_arch import Restormer
    device = select_backend(torch, backend)
    import cv2
    previous_threads = torch.get_num_threads()
    if device == 'cpu':
        torch.set_num_threads(max(1, min(8, cv2.getNumThreads())))
    model = None
    try:
        model = Restormer()
        state = torch.load(path, map_location='cpu', weights_only=True)
        model.load_state_dict(state['params'], strict=True)
        del state
        model.eval().to(device)
        started = time.perf_counter()
        predicted, strategy = ensemble_inference(image, model, tile, device, ensemble)
        # Mix before clipping: clipping the network candidate first biases
        # highlights/shadows towards the source in a non-linear way.
        result = np.uint8(np.clip(image.astype(np.float32)*(1-strength)+predicted*(255*strength)+.5, 0, 255))
        delta = np.abs(result.astype(np.int16)-image)
        change = np.uint8(np.minimum(delta.mean(axis=2)*4+.5, 255))
        report.update(applied=bool(np.any(delta)), model=item, backend=device,
            inference_passes=2 if ensemble == 'flip2' else 1,
            estimated_memory_bytes=estimate, inference_seconds=time.perf_counter()-started,
            memory_strategy=strategy, changed_pixel_fraction=float(np.any(delta, axis=2).mean()),
            maximum_rgb_code_change=int(delta.max()))
        return result, change, report, np.full((h, w), round(255*strength), np.uint8)
    finally:
        del model
        if device == 'cpu':
            torch.set_num_threads(previous_threads)
        if device == 'mps':
            torch.mps.empty_cache()
