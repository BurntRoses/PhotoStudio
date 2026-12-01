"""Cross-workflow local decoded-frame cache (not geometric registration cache).

The input bytes, decoder version, output size and transfer policy determine the
cache key. Atomic writes; no source mutations. Cache is disposable, bounded,
and never a substitute for task provenance or RAW source files.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
import hashlib
import os
from pathlib import Path
import tempfile
import threading
from typing import Callable

import numpy as np

_cache_location: ContextVar[Path | None] = ContextVar('ps_decode_cache_root', default=None)
_global_lock = threading.RLock()
CACHE_VERSION = 'display-bgr8-2026-11-08-png16-exif-v5'
MAX_CACHE_BYTES = 1024 * 1024 * 1024


@contextmanager
def cache_context(root: Path | None):
    token = _cache_location.set(Path(root) if root else None)
    try:
        yield
    finally:
        _cache_location.reset(token)


def location() -> Path | None:
    return _cache_location.get()


def fingerprint(path: Path, edge: int) -> str:
    digest = hashlib.sha256()
    with Path(path).open('rb') as handle:
        while chunk := handle.read(1 << 20):
            digest.update(chunk)
    key = f'{CACHE_VERSION}:{Path(path).suffix.lower()}:{edge}:{digest.hexdigest()}'
    return hashlib.sha256(key.encode('ascii')).hexdigest()


def prune(root: Path, max_bytes: int = MAX_CACHE_BYTES) -> int:
    with _global_lock:
        root = Path(root)
        if not root.exists():
            return 0
        files = sorted(root.glob('*.npy'), key=lambda p: p.stat().st_mtime)
        total = sum(p.stat().st_size for p in files)
        for p in files:
            if total <= max_bytes:
                break
            size=p.stat().st_size
            p.unlink(missing_ok=True)
            total-=size
        return total


def stats(root: Path) -> dict:
    root=Path(root)
    files = list(root.glob('*.npy')) if root.is_dir() else []
    return {'frames': len(files), 'bytes': sum(p.stat().st_size for p in files),
            'capacity_bytes': MAX_CACHE_BYTES,
            'semantics': 'input-file-content + decoder version + requested pixel edge; NOT registered intermediate cache'}


def read_cached(path: Path, edge: int, decode: Callable):
    root = location()
    if root is None:
        return decode(path, edge)
    root.mkdir(parents=True,exist_ok=True)
    key = fingerprint(path,edge)
    target = root / f'{key}.npy'
    with _global_lock:
        if target.is_file():
            try:
                im=np.load(target,allow_pickle=False)
                if im.dtype == np.uint8 and im.ndim == 3 and im.shape[2] == 3:
                    os.utime(target, None)
                    return im
            except (OSError,EOFError,ValueError):
                pass
            target.unlink(missing_ok=True)
    im=decode(path,edge)
    if im.dtype != np.uint8 or im.ndim != 3 or im.shape[2] != 3:
        raise ValueError('普通工作流解码缓存只接受 uint8 BGR；不能悄悄降低 16 位精度')
    if im.nbytes > MAX_CACHE_BYTES//3:
        return im
    with _global_lock:
        fd,name=tempfile.mkstemp(prefix='.frame-',suffix='.tmp',dir=root)
        try:
            with os.fdopen(fd,'wb') as fp:
                np.save(fp,im,allow_pickle=False)
                fp.flush(); os.fsync(fp.fileno())
            os.replace(name,target)
            prune(root)
        finally:
            Path(name).unlink(missing_ok=True)
    return im
