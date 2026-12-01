"""Exposure trends with known temporal truth, including the physical endpoints."""
import numpy as np
import pytest

from photorecipelab.temporal_math import deflicker_curve
from photorecipelab.task_control import task_context, WorkflowCancelled


@pytest.mark.parametrize('count,window',[(4,3),(9,7),(31,9),(80,41)])
@pytest.mark.parametrize('slope',[-.08,0.,.08])
def test_natural_affine_exposure_is_not_reinterpreted_as_endpoint_flicker(count,window,slope):
    natural=-3.+slope*np.arange(count)
    ev,report=deflicker_curve(natural,strength=1.,window=window,max_ev=.5)
    np.testing.assert_array_equal(ev,np.zeros(count))
    assert report['trend_estimator']['affine_trend_preserved']


@pytest.mark.parametrize('indices',[[0],[-1],[0,-1],[15]])
def test_isolated_exposure_jump_is_removed_without_creating_a_boundary_ramp(indices):
    truth=np.linspace(-3.,-5.,31)
    measured=truth.copy();measured[indices]+=.4
    ev,_=deflicker_curve(measured,strength=1.,window=9,max_ev=.5)
    assert np.max(np.abs(measured+ev-truth))<.003
    np.testing.assert_allclose((measured+ev)[6:8],truth[6:8],atol=1e-8)


@pytest.mark.parametrize('count,window,dropped',[
    (12,7,[0,1,2,-3,-2,-1]),
    (16,9,[0,1,2,3,9,-3,-2,-1]),
    (31,9,[0,1,2,3,4,5,15,16,17,18,19,20,21,22,-3,-2,-1]),
])
def test_unmeterable_frames_do_not_invent_plateaus_on_a_real_ramp(count,window,dropped):
    truth=np.linspace(-6.,-2.,count)
    measured=truth.copy()
    reliable=np.ones(count,bool);reliable[dropped]=False
    measured[~reliable]=-16.
    ev,_=deflicker_curve(measured,strength=1.,window=window,reliable=reliable)
    np.testing.assert_array_equal(ev,np.zeros(count))


def test_invalid_values_do_not_bias_a_reliably_observed_exposure_jump():
    truth=np.linspace(-6.,-2.,41)
    reliable=np.ones(41,bool);reliable[[0,1,2,19,21,40]]=False
    measured=truth.copy();measured[20]+=.4
    low=np.where(reliable,measured,-20.)
    high=np.where(reliable,measured,0.)
    a,_=deflicker_curve(low,strength=1.,window=11,reliable=reliable)
    b,_=deflicker_curve(high,strength=1.,window=11,reliable=reliable)
    np.testing.assert_array_equal(a,b)
    np.testing.assert_allclose(measured+a,truth,atol=.002)


@pytest.mark.parametrize('phase',[-1,1])
def test_alternating_exposure_does_not_lock_to_the_window_majority(phase):
    truth=np.linspace(-3.,-5.,61)
    measured=truth+.24*phase*np.where(np.arange(61)%2,1.,-1.)
    ev,_=deflicker_curve(measured,strength=1.,window=9,max_ev=.5)
    corrected=measured+ev
    assert np.sqrt(np.mean((corrected-truth)**2))<.025
    assert abs(float(np.mean(corrected-truth)))<.008


def test_multiple_exposure_spikes_including_both_endpoints_do_not_leak_into_trend():
    truth=np.linspace(-3.,-4.2,41)
    measured=truth.copy()
    measured[[0,7,17,31,40]]+=[.4,-.35,.4,-.35,.4]
    ev,_=deflicker_curve(measured,strength=1.,window=9,max_ev=.5)
    np.testing.assert_allclose(measured+ev,truth,atol=.003)


def test_curve_retains_ev_offset_invariance_and_strict_correction_bound():
    values=np.linspace(-3,-4,41)
    values[[0,7,14,40]]+=[.9,-.8,.7,-.6]
    a,_=deflicker_curve(values,strength=.85,window=9,max_ev=.3)
    b,_=deflicker_curve(values+4,strength=.85,window=9,max_ev=.3)
    np.testing.assert_allclose(a,b,atol=1e-12)
    assert np.max(np.abs(a))<=.3


def test_local_curve_fit_remains_cancellable():
    def cancel(message):
        if message=='估计保留自然曝光变化的局部趋势':raise WorkflowCancelled()
    with task_context(cancel),pytest.raises(WorkflowCancelled):
        deflicker_curve(np.linspace(-3,-5,1024))


def test_curve_rejects_a_matrix_as_multiple_temporal_channels():
    with pytest.raises(ValueError,match='亮度样本'):
        deflicker_curve(np.ones((5,2)))
