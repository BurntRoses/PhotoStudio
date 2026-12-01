"""One isolated preview worker with bounded admission and content-addressed cache."""
from __future__ import annotations
import hashlib
import json
from pathlib import Path
import threading
import uuid

from .editing import WORKING_DECODE_VERSION, display_bytes, read_working, render, mask_alpha
from .isolated_worker import IsolatedWorker, WorkerUnavailable


def render_preview(path, recipe, edge, output, mask_id=''):
    rgb, meta = read_working(Path(path), edge, recipe['input_encoding'])
    if mask_id:
        import numpy as np
        from PIL import Image
        mask = next((m for m in recipe['masks'] if m['id'] == mask_id), None)
        if mask is None:
            raise ValueError('蒙版不存在')
        # Range selections use the same global development as final rendering.
        prior=recipe['masks'][:recipe['masks'].index(mask)]
        base = render(rgb, dict(recipe, masks=prior))
        alpha = mask_alpha(mask, base)
        pixels = np.zeros((*alpha.shape, 4), np.uint8)
        pixels[..., :3] = [239, 118, 98]
        pixels[..., 3] = np.uint8(alpha * 110)
        import io
        stream = io.BytesIO()
        Image.fromarray(pixels).save(stream, format='PNG')
        data = stream.getvalue()
    else:
        data = display_bytes(render(rgb, recipe), 'JPEG')
    target = Path(output)
    temp = target.with_name(target.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        temp.write_bytes(data)
        temp.replace(target)
    finally:
        temp.unlink(missing_ok=True)
    return meta


class PreviewService:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.worker = IsolatedWorker('PhotoStudio preview')
        self.lock = threading.Lock()
        self.slots = threading.BoundedSemaphore(2)

    def preview(self, path, recipe, edge, mask_id=''):
        from fastapi import HTTPException
        stat = Path(path).stat()
        key = hashlib.sha256(json.dumps([WORKING_DECODE_VERSION,str(path),stat.st_size,stat.st_mtime_ns,recipe,edge,mask_id], sort_keys=True).encode()).hexdigest()
        target = self.root / (key + ('.png' if mask_id else '.jpg'))
        if target.is_file():
            return target
        if not self.slots.acquire(blocking=False):
            raise HTTPException(429, '预览更新中，请稍后重试', headers={'Retry-After':'1'})
        try:
            try:
                self.worker.call(render_preview, str(path), recipe, edge, str(target), mask_id, timeout=90)
            except TimeoutError as exc:
                raise HTTPException(503, '预览超时，请降低预览尺寸后重试') from exc
            except WorkerUnavailable as exc:
                raise HTTPException(503, '预览进程中断，请重试') from exc
            with self.lock:
                entries = sorted([p for p in self.root.iterdir() if p.suffix in {'.jpg','.png'}], key=lambda p:p.stat().st_mtime)
                used = sum(p.stat().st_size for p in entries)
                count = len(entries)
                for entry in entries:
                    if count <= 80 and used <= 128*1024*1024:
                        break
                    if entry == target:
                        continue
                    used -= entry.stat().st_size
                    entry.unlink(missing_ok=True)
                    count -= 1
            return target
        finally:
            self.slots.release()

    def close(self):
        self.worker.close()
