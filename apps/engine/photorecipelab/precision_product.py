"""Integrity-checked publication of complete 16-bit processing results.

Outputs are written entirely to a private staging directory before they can
replace a prior result. An interrupted rename is rolled back when possible.
This protects filesystem failures, not simultaneous reads of multi-file sets:
individual renames are atomic, the bundle as a whole is not.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
from collections.abc import Callable


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open('rb') as fp:
        while part := fp.read(1 << 20):
            digest.update(part)
    return digest.hexdigest()


def prepare_output_manifest(staging: Path, names: list[str]) -> str:
    """Validate every staged output, then write verifiable checksum manifest."""
    for name in names:
        if Path(name).name != name or not (staging / name).is_file():
            raise ValueError('输出文件不完整或文件名不合法')
    manifest = {'schema': 'photostudio-precision-integrity-v1',
                'sha256': {name: sha256_file(staging / name) for name in names}}
    (staging / 'precision_checksums.json').write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    return 'precision_checksums.json'


def publish_checked(staging: Path, destination: Path, names: list[str],
                    *, move: Callable = os.replace):
    """Publish all prevalidated files; restore prior outputs upon rename failure."""
    staging, destination = Path(staging), Path(destination)
    if len(names) != len(set(names)):
        raise ValueError('输出列表存在重复文件')
    for name in names:
        if Path(name).name != name or not (staging / name).is_file():
            raise ValueError('输出文件不完整')
    destination.mkdir(parents=True, exist_ok=True)
    backup = Path(tempfile.mkdtemp(prefix='.precision-rollback-', dir=staging))
    replaced=[]; created=[]
    try:
        for name in names:
            existing = destination / name
            if existing.exists():
                move(existing, backup / name)
                replaced.append(name)
        for name in names:
            move(staging / name, destination / name)
            created.append(name)
    except Exception:
        for name in created:
            (destination / name).unlink(missing_ok=True)
        for name in reversed(replaced):
            if (backup / name).exists():
                # Best effort restore; preserve original on-disk rollback
                # location if a second I/O error prevents restoration.
                os.replace(backup / name, destination / name)
        raise
    finally:
        if not any(backup.iterdir()):
            shutil.rmtree(backup, ignore_errors=True)
