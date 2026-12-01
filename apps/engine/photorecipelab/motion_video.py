"""Optional local SAM2 video masks, propagated independently from one anchor.

Uses the pinned Apache-2.0 Hugging Face Transformers implementation. No model
download during inference. Inputs are already prepared/cropped 8-bit BGR.
"""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import time

import cv2
import numpy as np

from .model_manager import manifest, sha256
from .motion_selection import normalized_rect
from .task_control import checkpoint


def verified_sam2():
    if not all(importlib.util.find_spec(name) for name in ('torch', 'torchvision', 'transformers')):
        raise ValueError('SAM2 视频分割需要 models 可选依赖，请先安装识别运行时')
    item = next(m for m in manifest()['models'] if m['id'] == 'sam2')
    folder = Path(os.environ.get('PRL_WORKSPACE', './workspace')).resolve() / 'private/models' / item['id'] / item['revision']
    for file in item['files']:
        checkpoint('校验本地 SAM2 视频权重')
        path = folder / file['name']
        if (not path.is_file() or path.stat().st_size != file['bytes'] or sha256(path) != file['sha256']):
            raise ValueError('请先通过识别模型下载功能安装并校验 SAM2；视频分割不自动联网下载')
    return folder, item


def propagate_masks(model, processor, images, frame, region, emit):
    """Keep one processed frame and only the model's reachable memory history.

    The fixed dictionary slots preserve num_frames for offline temporal position
    encoding. Before inference the current slot is filled, then released. No
    earlier pixels are requested by this pinned model (vision cache size=1).
    Calling forward without `frame` keeps the offline object-pointer semantics.
    """
    h, w = images[0].shape[:2]
    box = normalized_rect(region, w, h)
    history = max(model.num_maskmem, model.config.max_object_pointers_in_encoder)
    directions = [False, True] if frame > 0 else [False]
    for reverse in directions:
        session = processor.init_video_session(inference_device='cpu', max_vision_features_cache_size=1)
        session.processed_frames = dict.fromkeys(range(len(images)))
        processor.add_inputs_to_inference_session(session, frame_idx=frame, obj_ids=1,
            input_boxes=[[[*box]]], original_size=(h, w))
        indices = range(frame, -1, -1) if reverse else range(frame, len(images))
        for index in indices:
            checkpoint(f'SAM2 主体分割 {index+1}/{len(images)}')
            pixels = processor.video_processor(videos=[cv2.cvtColor(images[index], cv2.COLOR_BGR2RGB)],
                device='cpu', return_tensors='pt').pixel_values_videos[0][0]
            session.add_new_frame(pixels, index)
            output = model(session, frame_idx=index, reverse=reverse)
            mask = processor.post_process_masks([output.pred_masks], original_sizes=[(h, w)])[0][0, 0]
            mask = mask.cpu().numpy().astype(np.uint8)*255
            history_outputs = session.output_dict_per_obj[0]
            state = history_outputs['cond_frame_outputs'].get(index,
                history_outputs['non_cond_frame_outputs'].get(index))
            logit = float(state['object_score_logits'].flatten()[0])
            if not reverse or index != frame:
                emit(index, mask, {'status': 'reference' if index == frame else 'segmented' if mask.any() else 'absent',
                    'object_logit': round(logit, 5)})
            # Keep all slots, but release pixel tensors. Retain the conditioning
            # anchor and the last `history` outputs in this propagation direction.
            session.processed_frames[index] = None
            for old in list(history_outputs['non_cond_frame_outputs']):
                if abs(index-old) >= history:
                    del history_outputs['non_cond_frame_outputs'][old]
            del pixels, output, mask, state
        del session


class VideoSubjectSelector:
    def __init__(self, images, *, frame, region, allowed):
        h, w = images[0].shape[:2]
        box = normalized_rect(region, w, h)
        if box[0] < allowed[0] or box[1] < allowed[1] or box[2] > allowed[2] or box[3] > allowed[3]:
            raise ValueError('参考主体框必须位于运动检测范围内')
        if min(box[2]-box[0], box[3]-box[1]) < 6:
            raise ValueError('SAM2 参考主体框每边至少需要 6px')
        folder, item = verified_sam2()
        import torch
        from transformers import Sam2VideoModel, Sam2VideoProcessor
        started = time.perf_counter()
        self.masks = {}; self.details = {}
        def emit(index, mask, detail):
            ok, encoded = cv2.imencode('.png', mask, [cv2.IMWRITE_PNG_COMPRESSION, 1])
            if not ok:
                raise ValueError('无法编码 SAM2 主体掩膜')
            self.masks[index] = encoded
            self.details[index] = detail
        previous_threads = torch.get_num_threads()
        model = processor = None
        try:
            torch.set_num_threads(max(1, min(8, cv2.getNumThreads())))
            checkpoint('加载已校验的 SAM2 视频模型')
            model, info = Sam2VideoModel.from_pretrained(str(folder), local_files_only=True,
                trust_remote_code=False, output_loading_info=True)
            if any(info[key] for key in ('missing_keys', 'unexpected_keys', 'mismatched_keys', 'error_msgs')):
                raise ValueError('SAM2 视频权重与运行时不匹配，已停止处理')
            model.eval().requires_grad_(False)
            processor = Sam2VideoProcessor.from_pretrained(str(folder), local_files_only=True, trust_remote_code=False)
            with torch.inference_mode():
                propagate_masks(model, processor, images, frame, region, emit)
        finally:
            del model, processor
            torch.set_num_threads(previous_threads)
        self.report = {'model': item['repository'], 'revision': item['revision'], 'license': item['license'],
            'backend': 'cpu', 'dtype': 'float32', 'model_input_size': [1024, 1024],
            'seconds': round(time.perf_counter()-started, 3), 'processed_frame_cache': 1,
            'history_limit': 16, 'mask_storage': 'lossless PNG', 'independent_directions': True}

    def mask(self, index):
        mask = cv2.imdecode(self.masks[index], cv2.IMREAD_GRAYSCALE)
        return mask, dict(self.details[index])
