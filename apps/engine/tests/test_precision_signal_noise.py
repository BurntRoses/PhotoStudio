"""Radiometric shot/read noise, spatial-floor fallback and common RGB counts."""
import copy
import numpy as np
import pytest

from photorecipelab import precision_robust as reducer
from photorecipelab.task_control import WorkflowCancelled, task_context


def noisy_scene(seed=1029, *, gaussian=False):
    rng=np.random.default_rng(seed);yy,xx=np.mgrid[:160,:224]
    levels=np.float32([1024,14000,42000])[(xx//9+yy//11)%3]
    truth=np.repeat(levels[...,None],3,axis=2)
    truth[...,1]*=.8;truth[...,2]*=.6
    frames=[]
    for _ in range(5):
        image=truth if gaussian else rng.poisson(truth/2)*2
        frames.append(np.uint16(np.clip(image+rng.normal(0,80 if gaussian else 12,truth.shape)+.5,0,65535)))
    return np.uint16(truth+.5),frames


def spatial_only(monkeypatch):
    original=reducer.estimate_temporal_noise
    def estimate(*args):
        grid,report=original(*args)
        report['signal_variance_models']=[None]*3
        return grid,report
    monkeypatch.setattr(reducer,'estimate_temporal_noise',estimate)


def rmse(image,truth):
    return float(np.sqrt(np.mean((image.astype(np.float64)-truth)**2)))


def test_signal_variance_preserves_real_shot_noise_instead_of_false_outliers(monkeypatch):
    truth,frames=noisy_scene()
    original=[frame.copy() for frame in frames]
    for frame in frames:frame.setflags(write=False)
    counts=[np.empty(truth.shape[:2],np.uint16) for _ in range(2)]
    actual,report=reducer.robust_mean16(frames,contribution_output=counts)
    models=report['noise_estimation']['signal_variance_models']
    assert all(model is not None for model in models)
    for model in models:
        assert 1.6<model['variance_slope_dn']<2.4
        assert model['variance_offset_dn2']>=0 and model['r_squared']>.9
    spatial_only(monkeypatch)
    previous,old_report=reducer.robust_mean16(frames)
    assert rmse(actual,truth)<rmse(previous,truth)*.95
    assert report['rejected_observation_fraction']<old_report['rejected_observation_fraction']*.5
    assert np.all(counts[1]==5) and np.all((counts[0]>=1)&(counts[0]<=5))
    for frame,before in zip(frames,original):np.testing.assert_array_equal(frame,before)


def test_constant_variance_keeps_spatial_path_exactly(monkeypatch):
    _,frames=noisy_scene(1782,gaussian=True)
    result,report=reducer.robust_mean16(frames)
    assert report['noise_estimation']['signal_variance_models']==[None]*3
    spatial_only(monkeypatch)
    np.testing.assert_array_equal(result,reducer.robust_mean16(frames)[0])


def test_shot_noise_model_does_not_hide_large_short_transients():
    truth,frames=noisy_scene(601)
    dark=truth[...,0]==1024
    frames[2][dark]+=2000
    counts=[np.empty(truth.shape[:2],np.uint16) for _ in range(2)]
    result,_=reducer.robust_mean16(frames,contribution_output=counts)
    naive=np.mean(frames,axis=0)
    assert rmse(result[dark],truth[dark])<rmse(naive[dark],truth[dark])*.1
    assert np.mean(counts[0][dark])>3.9 and np.max(counts[0][dark])<=4


def test_masks_make_unobserved_pixels_irrelevant_to_fitted_models_and_result():
    _,frames=noisy_scene(112)
    masks=[np.ones(frames[0].shape[:2],bool) for _ in frames]
    masks[-1][:,:29]=False;masks[0][40:80,60:90]=False
    changed=[frame.copy() for frame in frames]
    rng=np.random.default_rng(381)
    for frame,mask in zip(changed,masks):
        frame[~mask]=rng.integers(0,65536,(np.count_nonzero(~mask),3),dtype=np.uint16)
    first=reducer.robust_mean16(frames,validity=masks)
    second=reducer.robust_mean16(changed,validity=masks)
    np.testing.assert_array_equal(first[0],second[0])
    assert first[1]==second[1]


def test_channel_permutation_and_stripe_budget_preserve_fitted_result():
    _,frames=noisy_scene(478)
    first,report=reducer.robust_mean16(frames,memory_budget_mb=16)
    second,_=reducer.robust_mean16(frames,memory_budget_mb=128)
    order=[2,0,1]
    third,permuted=reducer.robust_mean16([frame[...,order] for frame in frames],memory_budget_mb=16)
    np.testing.assert_array_equal(first,second)
    np.testing.assert_array_equal(first[...,order],third)
    assert [report['noise_estimation']['signal_variance_models'][i] for i in order]==permuted['noise_estimation']['signal_variance_models']


def test_unsupported_brightness_retains_spatial_noise_floor(monkeypatch):
    truth,frames=noisy_scene(129)
    original=reducer.estimate_temporal_noise
    def estimate(*args):
        grid,report=original(*args)
        report=copy.deepcopy(report)
        # No working pixel is inside this sampled range. A fitted curve must
        # never extrapolate merely because a model exists for the colour.
        for model in report['signal_variance_models']:
            assert model is not None
            model['signal_range_dn']=[50000,51000]
        return grid,report
    monkeypatch.setattr(reducer,'estimate_temporal_noise',estimate)
    result,_=reducer.robust_mean16(frames)
    monkeypatch.setattr(reducer,'estimate_temporal_noise',original)
    spatial_only(monkeypatch)
    np.testing.assert_array_equal(result,reducer.robust_mean16(frames)[0])


def test_explicit_residual_floor_skips_noise_fitting(monkeypatch):
    _,frames=noisy_scene()
    def forbidden(*args):raise AssertionError('explicit floor must not estimate noise')
    monkeypatch.setattr(reducer,'estimate_temporal_noise',forbidden)
    _,report=reducer.robust_mean16(frames,noise_floor_dn=96)
    assert report['noise_estimation'] is None


def test_clipped_endpoints_cannot_supply_missing_variance_bins():
    truth,frames=noisy_scene(840)
    dark=truth[...,0]==1024;bright=truth[...,0]==42000
    for frame in frames:
        frame[dark]=0;frame[bright]=65535
    result,report=reducer.robust_mean16(frames)
    assert report['noise_estimation']['signal_variance_models']==[None]*3
    assert np.all(result[dark]==0) and np.all(result[bright]==65535)


def test_model_fitting_is_cancellable():
    _,frames=noisy_scene()
    def cancel(message):
        if message=='拟合16位信号相关噪声':raise WorkflowCancelled()
    with task_context(cancel),pytest.raises(WorkflowCancelled):reducer.robust_mean16(frames)
