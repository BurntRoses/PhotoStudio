"""Registration confidence gates shared by standalone and in-workflow alignment.

A confidence label is a *quality diagnostic*, not ground-truth geometric error.
The caller must provide a transform estimated from ECC/ORB and its valid mask.
"""
from __future__ import annotations
import math


def assess_registration(before: float, after: float, coverage: float) -> dict:
    """Validate overlap and similarity improvement and classify for UI review."""
    if not all(math.isfinite(float(v)) for v in (before, after, coverage)):
        raise ValueError('配准质量统计包含非有限数值')
    if not 0 <= coverage <= 1 or coverage < .45 or after < .25:
        raise ValueError('配准有效覆盖率或相似度过低')
    improvement = after - before
    if after < before - .08 or (before < .75 and improvement < .015):
        raise ValueError('配准后相似度没有显著改善')
    grade = 'high' if after >= .85 and coverage >= .8 else ('medium' if after >= .6 and coverage >= .65 else 'review')
    return {'quality': grade, 'improvement': round(float(improvement), 4),
            'needs_review': grade != 'high'}
