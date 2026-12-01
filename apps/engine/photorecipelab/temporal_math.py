"""Bounded log-luminance trend correction for photographic time series.

Original implementation; rejects short-term exposure spikes while retaining slow
illumination trends. Relative exposure estimates require stable scene content.
"""
from __future__ import annotations
import numpy as np
from typing import Sequence


def _rolling_robust(values: np.ndarray, window: int, reliable=None) -> np.ndarray:
    """Robust local lines on real frames, including asymmetric end windows.

    Reflect padding creates an artificial turnaround at the start/end of a
    perfectly smooth exposure ramp. Fit the available samples instead, keeping
    a slope term so natural linear illumination changes are reproduced exactly.
    Theil-Sen slopes resist high-leverage endpoint jumps. A Hodges-Lehmann
    location of detrended samples avoids a moving median locking to the
    majority phase of alternating exposures. Each fit uses at most 41 samples
    and 861 pair averages. Poorly metered frames are omitted, keeping the
    original index spacing of reliable observations. A local fit needs at
    least three real samples; unsupported positions receive no correction.
    """
    from .task_control import checkpoint
    half=window//2;count=len(values)
    trend=np.full(count,np.nan);slopes=np.full(count,np.nan)
    full=reliable is None or reliable.all()
    first,second=np.triu_indices(window,1)
    a,b=np.triu_indices(window,0)
    for index in range(count):
        if index%128==0:checkpoint('估计保留自然曝光变化的局部趋势')
        left=min(max(0,index-half),count-window)
        x=np.arange(left,left+window,dtype=np.float64)-index
        y=values[left:left+window]
        if full or reliable[left:left+window].all():
            lo,hi=first,second
            p,q=a,b
        else:
            keep=reliable[left:left+window]
            n_observed=int(keep.sum())
            if n_observed<3:continue
            x=x[keep];y=y[keep]
            lo,hi=np.triu_indices(n_observed,1)
            p,q=np.triu_indices(n_observed)
        slope=float(np.median((y[hi]-y[lo])/(x[hi]-x[lo])))
        residual=y-slope*x
        level=float(np.median((residual[p]+residual[q])*.5))
        trend[index]=level;slopes[index]=slope
    # Extend only the already fitted local line at a boundary or data gap.
    # A missing neighbor cannot add an artificial exposure plateau.
    left=np.r_[np.nan,trend[:-1]];right=np.r_[trend[1:],np.nan]
    left=np.where(np.isfinite(left),left,trend-slopes)
    right=np.where(np.isfinite(right),right,trend+slopes)
    filtered=(left+2*trend+right)/4
    return np.where(np.isfinite(filtered),filtered,values)


def deflicker_curve(log_luminances: Sequence[float], *, strength=.85,
                    window=7, max_ev=.5, reliable=None) -> tuple[np.ndarray,dict]:
    """Robust local linear LOG-luminance trend; bounded per-frame EV correction.

    A rapid *real* lighting transition may look like flicker without an ROI or
    exposure metadata; this implementation reports that ambiguity honestly.
    """
    measured=np.asarray(log_luminances,dtype=np.float64)
    n=len(measured)
    if measured.ndim!=1 or n<4 or not np.isfinite(measured).all():
        raise ValueError('去闪烁需要至少四个有效亮度样本')
    if not 0 <= strength <= 1 or not 3 <= window <= 41 or window % 2 == 0 or not .1 <= max_ev <= 1.0:
        raise ValueError('去闪烁平滑参数越界')
    if window > n:
        window = n if n%2 else n-1
    reliable=np.ones(n,bool) if reliable is None else np.asarray(reliable,bool)
    if reliable.shape!=(n,):
        raise ValueError('测光有效标记必须与帧数一致')
    # Do not brighten black/clipped frames based on an unreliable measurement.
    if reliable.sum()>=4:
        target=_rolling_robust(measured,window,reliable)
    else:
        target=measured.copy()
    raw_ev=np.clip((target-measured)*strength,-max_ev,max_ev)
    raw_ev[np.abs(raw_ev)<1e-10]=0
    raw_ev[~reliable]=0
    # Apply strictly local correction; do not force a global exposure target.
    corrected=measured+raw_ev
    report={'algorithm':'robust-local-linear-log-luminance-deflicker-v3',
            'trend_estimator':{'model':'Theil-Sen slope with Hodges-Lehmann detrended location; [1,2,1]/4 temporal pass',
                'maximum_pairwise_slopes':820,'maximum_pairwise_averages':861,
                'boundary':'shift full real-frame window; extend fitted slope around missing fits for final pass',
                'unreliable_samples':'excluded before fitting; frame indices preserved; no correction with fewer than three reliable local samples',
                'affine_trend_preserved':True},
            'input_log2':np.round(measured,5).tolist(),
            'target_log2':np.round(target,5).tolist(),'output_log2_predicted':np.round(corrected,5).tolist(),
            'correction_ev':np.round(raw_ev,5).tolist(),'strength':float(strength),
            'window':window,'max_ev':float(max_ev),
            'max_applied_correction_ev':round(float(np.max(np.abs(raw_ev))),4),
            'before_median_abs_temporal_second_difference':round(float(np.median(np.abs(np.diff(measured,n=2)))),5),
            'after_median_abs_temporal_second_difference':round(float(np.median(np.abs(np.diff(corrected,n=2)))),5),
            'unreliable_metering_frames':np.flatnonzero(~reliable).tolist(),
            'warnings':['Estimates relative luminance only; scene composition/fast natural lighting changes can be misread as flicker.']}
    if reliable.sum()<4:
        report['warnings'].append('Fewer than four reliable metering frames: all corrections are disabled.')
    return raw_ev,report


