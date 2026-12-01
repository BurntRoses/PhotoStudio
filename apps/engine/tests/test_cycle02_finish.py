"""End-of-cycle edge conditions for local lunar, noise, and culling pipelines."""
from __future__ import annotations

import csv
import json
from datetime import datetime, timedelta
from pathlib import Path

import cv2
import numpy as np
import pytest
from PIL import Image

from photorecipelab.burst_quality import lucky_lunar_stack, robust_burst_denoise
from photorecipelab.culling_quality import suggest_photo_cull
from photorecipelab.operations import _enforce_burst_memory_budget, WorkflowError


def _scene(seed: int = 2) -> np.ndarray:
    rng = np.random.default_rng(seed)
    image = np.zeros((144, 200, 3), dtype=np.uint8)
    for _ in range(150):
        x, y = int(rng.integers(25, 175)), int(rng.integers(15, 130))
        cv2.circle(image, (x,y), 2, tuple(int(v) for v in rng.integers(90, 240, 3)), -1)
    return image


def test_moon_without_alignment_keeps_input_dimensions():
    # Keep the geometry fixture inside the lunar bright-texture input domain.
    image = np.maximum(_scene(),np.uint8(45))
    series = [image.copy() for _ in range(6)]
    result, report = lucky_lunar_stack(series, fraction=.5, tile_size=64,
                                       local_keep=.7, auto_align=False, auto_crop=True)
    assert result.shape == image.shape
    assert report['crop_rect'] is None
    assert len(report['selected_frames']) == 3
    assert np.abs(result.astype(float)-image.astype(float)).mean() < 1.


def test_denoise_preserves_selected_pose_and_rejects_inconsistent_foreground():
    rng = np.random.default_rng(9)
    base = _scene()
    stack = []
    for i in range(10):
        photo = np.uint8(np.clip(base.astype(np.float32)+rng.normal(0,9,base.shape),0,255))
        if i in (2,5):
            photo[40:80,70:130] = (240,230,220)
        stack.append(photo)
    # Choose an unobstructed reference when the intended output is background.
    fused, rejects, report = robust_burst_denoise(stack, trim=.2, clip_sigma=2.5,reference_index=0)
    assert rejects[50:65,90:110].mean() > 20
    assert np.abs(fused[50:65,90:110].astype(float)-base[50:65,90:110].astype(float)).mean() < 15
    # The automatic middle reference contains the subject: denoising must keep
    # that pose rather than silently turn into background/foreground removal.
    selected,_,automatic=robust_burst_denoise(stack,trim=.2,clip_sigma=2.5)
    np.testing.assert_array_equal(selected[50:65,90:110],stack[5][50:65,90:110])
    assert automatic['reference_index']==5
    assert report['pixels_with_rejection_fraction'] > 0


def test_culling_late_same_scene_not_merged_and_alternates_are_explicit(tmp_path):
    image = _scene()
    files = []
    t0 = datetime(2026,1,1,12,0,0)
    for i,minutes in enumerate([0, 1, 20, 21]):
        meta = Image.Exif()
        meta[36867] = (t0+timedelta(minutes=minutes)).strftime('%Y:%m:%d %H:%M:%S')
        path = tmp_path / f'{i:03}.jpg'
        Image.fromarray(cv2.cvtColor(image, cv2.COLOR_BGR2RGB)).save(path, exif=meta)
        files.append(path)
    result = suggest_photo_cull(files, tmp_path/'out', retain=1, sensitivity=8)
    report = json.loads((tmp_path/'out'/'culling_report.json').read_text(encoding='utf8'))
    assert report['unique_groups'] == 2
    assert report['duplicate_alternates'] == 2
    with (tmp_path/'out'/'selection_report.csv').open(encoding='utf-8-sig') as f:
        rows = list(csv.DictReader(f))
    assert sum(row['selection_reason']=='alternate_for_quota' for row in rows) == 2
    assert 'selected_photos.zip' in result['outputs']


def test_low_memory_machine_limits_burst_even_if_generic_cap_is_high(tmp_path, monkeypatch):
    from photorecipelab import performance
    # 10 photos * 4800 * 1400 ≈ 67 million decoded pixels.
    files = []
    for i in range(10):
        path = tmp_path / f'{i:03}.jpg'
        # Test disk/header preflight without decoding all into memory.
        Image.new('RGB', (4800, 1400), (100,100,100)).save(path, quality=10)
        files.append(path)
    monkeypatch.setattr(performance, 'device_capabilities', lambda: {'memory_gb': 7.5})
    with pytest.raises(WorkflowError, match='安全内存预算'):
        _enforce_burst_memory_budget(files, max_edge=0)
    monkeypatch.setattr(performance, 'device_capabilities', lambda: {'memory_gb': 32})
    _enforce_burst_memory_budget(files, max_edge=0)
