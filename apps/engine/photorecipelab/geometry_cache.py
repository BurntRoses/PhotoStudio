"""Content-addressed reusable registration outputs for same-geometry workflows.

Never reuses a cached transform across changed source bytes, output resolution,
registration method, crop policy or preprocessing source-code versions.
Stores exact uint8 aligned arrays and metadata, not a JPEG re-compression.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import threading

import cv2
import numpy as np

from .decode_cache import CACHE_VERSION as DECODE_VERSION, location

_LIMIT = 1024 * 1024 * 1024
_LOCK = threading.RLock()
_FORMAT = 'geometry-uint8-2026-10-19-v1'


def _key(paths, max_edge, mode, auto_crop, size_match, reference_index=None, with_masks=False):
    digest=hashlib.sha256()
    center=len(paths)//2 if reference_index is None else reference_index
    digest.update(json.dumps([_FORMAT,DECODE_VERSION,cv2.__version__,max_edge,mode,auto_crop,size_match,int(center),with_masks],separators=(',',':')).encode())
    # A core geometry-code change invalidates previous results automatically.
    here=Path(__file__).resolve().parent
    for name in ('operations.py','advanced.py','registration_quality.py','registration_identity.py','size_matching.py'):
        source=here/name
        if source.is_file():
            digest.update(hashlib.sha256(source.read_bytes()).digest())
    for p in paths:
        path=Path(p)
        digest.update(path.suffix.lower().encode())
        sha=hashlib.sha256()
        with path.open('rb') as fh:
            while chunk:=fh.read(1024*1024):
                sha.update(chunk)
        digest.update(sha.digest())
    return digest.hexdigest()


def _stats(root: Path):
    root=Path(root)
    folders=[p for p in root.iterdir() if p.is_dir() and len(p.name)==64] if root.exists() else []
    sizes={p:sum(f.stat().st_size for f in p.rglob('*') if f.is_file()) for p in folders}
    return folders,sizes


def cache_stats(root: Path):
    folders,sizes=_stats(root)
    return {'entries':len(folders),'bytes':sum(sizes.values()),'max_bytes':_LIMIT,
            'content_key':'source bytes, alignment, crop, output size and code fingerprints'}


def _prune(root: Path):
    folders,sizes=_stats(root)
    used=sum(sizes.values())
    for folder in sorted(folders,key=lambda p:p.stat().st_mtime):
        if used<=_LIMIT:break
        used-=sizes[folder]
        shutil.rmtree(folder,ignore_errors=True)


def _load(folder: Path, expected_frames: int, with_masks=False):
    manifest=json.loads((folder/'index.json').read_text(encoding='utf8'))
    if manifest['format']!=_FORMAT or manifest['count']!=expected_frames:
        raise ValueError('缓存版本或帧数不匹配')
    images=[]
    for i in range(expected_frames):
        arr=np.load(folder/f'{i:04d}.npy',allow_pickle=False)
        if arr.dtype!=np.uint8 or arr.ndim!=3 or arr.shape[2]!=3 or arr.shape!=tuple(manifest['shape']):
            raise ValueError('对齐图像缓存精度或尺寸不匹配')
        images.append(arr)
    meta=manifest['meta']
    if isinstance(meta.get('crop_rect'),list):
        meta['crop_rect']=tuple(meta['crop_rect'])
    if with_masks:
        present=manifest['masks']
        if len(present)!=expected_frames:raise ValueError('几何掩膜帧数不匹配')
        masks=[]
        for i,exists in enumerate(present):
            mask=np.load(folder/f'{i:04d}-mask.npy',allow_pickle=False) if exists else None
            if mask is not None and (mask.dtype!=np.uint8 or mask.shape!=images[i].shape[:2]
                                      or not np.all((mask==0)|(mask==255))):
                raise ValueError('几何有效掩膜无效')
            masks.append(mask)
        return images,meta,masks
    return images,meta


def get_registered(paths, max_edge, mode, auto_crop, size_match, producer, *, reference_index=None, with_masks=False):
    """Try verified cache; on miss compute and atomically publish aligned frames."""
    source_root=location()
    if source_root is None or mode=='none':
        return producer()
    root=source_root.parent/'registered'
    root.mkdir(parents=True,exist_ok=True)
    key=_key(paths,max_edge,mode,auto_crop,size_match,reference_index,with_masks)
    folder=root/key
    with _LOCK:
        if folder.exists():
            try:
                cached=_load(folder,len(paths),with_masks)
                images,meta=cached[:2]
                os.utime(folder,None)
                meta={**meta,'geometry_cache_hit':True,'geometry_cache_key':key}
                return (images,meta,cached[2]) if with_masks else (images,meta)
            except (OSError,ValueError,KeyError,TypeError,json.JSONDecodeError):
                shutil.rmtree(folder,ignore_errors=True)
    produced=producer()
    images,meta=produced[:2]
    masks=produced[2] if with_masks else []
    expected_bytes=sum(im.nbytes for im in images)+sum(mask.nbytes for mask in masks if mask is not None)
    if expected_bytes>_LIMIT//2:
        info={**meta,'geometry_cache_hit':False,'geometry_cache_skipped':'too-large'}
        return (images,info,masks) if with_masks else (images,info)
    with _LOCK:
        if not folder.exists():
            scratch=Path(tempfile.mkdtemp(prefix='.geom-',dir=root))
            try:
                for i,im in enumerate(images):
                    if im.dtype!=np.uint8 or im.ndim!=3 or im.shape[2]!=3:
                        raise ValueError('几何缓存不能降低或伪造图像精度')
                    np.save(scratch/f'{i:04d}.npy',im,allow_pickle=False)
                for i,mask in enumerate(masks):
                    if mask is not None:np.save(scratch/f'{i:04d}-mask.npy',mask,allow_pickle=False)
                (scratch/'index.json').write_text(json.dumps({
                    'format':_FORMAT,'count':len(images),'shape':list(images[0].shape),
                    'meta':meta,'masks':[mask is not None for mask in masks]},ensure_ascii=False),encoding='utf8')
                scratch.replace(folder)
            finally:
                if scratch.exists():shutil.rmtree(scratch,ignore_errors=True)
            _prune(root)
    info={**meta,'geometry_cache_hit':False,'geometry_cache_key':key}
    return (images,info,masks) if with_masks else (images,info)
