"""Strict categorical majorities, including stripe halos and source order."""
import cv2
import numpy as np
import pytest

from photorecipelab.quality_fusion import _focus_consistency
from photorecipelab.task_control import WorkflowCancelled, task_context


def categorical_reference(labels, frames):
    result = labels.copy()
    if min(labels.shape) < 3:
        return result
    for index in range(frames):
        support = cv2.boxFilter(np.uint8(labels == index), cv2.CV_16U, (3, 3),
                                normalize=False, borderType=cv2.BORDER_REFLECT_101)
        result[support >= 5] = index
    return result


@pytest.mark.parametrize('frames', [2, 8, 9, 16, 50, 200])
@pytest.mark.parametrize('shape', [(1, 7), (2, 3), (3, 3), (127, 13),
                                   (128, 23), (129, 31), (257, 41)])
def test_matches_categorical_reference_at_edges_and_stripes(frames, shape):
    rng = np.random.default_rng(712 + frames)
    labels = rng.integers(0, frames, shape, dtype=np.uint16)
    # Coherent regions exercise real majorities; the rest exercise rejection
    # of numeric medians. Reverse columns to keep noncontiguous input covered.
    labels[:, :max(1, shape[1]//3)] = frames-1
    labels = labels[:, ::-1]
    original = labels.copy()
    labels.setflags(write=False)
    np.testing.assert_array_equal(_focus_consistency(labels, frames),
                                  categorical_reference(labels, frames))
    np.testing.assert_array_equal(labels, original)


def test_numeric_median_without_strict_majority_is_not_a_decision():
    labels = np.uint16([[0, 0, 0], [1, 8, 2], [2, 2, 2]])
    assert np.median(labels) == 2
    assert _focus_consistency(labels, 9)[1, 1] == 8
    labels[0, 0] = 2
    assert _focus_consistency(labels, 9)[1, 1] == 2


def test_many_source_cleanup_is_invariant_to_source_permutation():
    rng = np.random.default_rng(817)
    labels = np.repeat(np.repeat(rng.integers(0, 200, (27, 31), dtype=np.uint16),
                                 5, axis=0), 3, axis=1)
    permutation = rng.permutation(200).astype(np.uint16)
    np.testing.assert_array_equal(_focus_consistency(permutation[labels], 200),
                                  permutation[_focus_consistency(labels, 200)])


def test_cleanup_can_cancel_between_stripes():
    calls = 0
    def cancel(message):
        nonlocal calls
        if message == '清理焦点来源离散点':
            calls += 1
            if calls == 2:
                raise WorkflowCancelled()
    with task_context(cancel), pytest.raises(WorkflowCancelled):
        _focus_consistency(np.zeros((257, 41), np.uint16), 16)
    assert calls == 2
