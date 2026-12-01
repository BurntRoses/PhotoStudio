import os
import time

import psutil
import pytest

from photorecipelab.isolated_worker import IsolatedWorker, WorkerUnavailable


def test_timeout_terminates_process_and_next_call_recovers():
    worker = IsolatedWorker('timeout test')
    try:
        original = worker.call(os.getpid, timeout=10)
        with pytest.raises(TimeoutError):
            worker.call(time.sleep, 10, timeout=.05)
        assert not psutil.pid_exists(original)
        replacement = worker.call(os.getpid, timeout=10)
        assert replacement != original
    finally:
        worker.close()
    assert not psutil.pid_exists(replacement)
    with pytest.raises(WorkerUnavailable):
        worker.call(os.getpid)


def test_crashed_process_recovers_without_hanging():
    worker = IsolatedWorker('crash test')
    try:
        with pytest.raises(WorkerUnavailable):
            worker.call(os._exit, 7, timeout=10)
        assert worker.call(pow, 2, 4, timeout=10) == 16
        with pytest.raises(ValueError):
            worker.call(int, 'invalid', timeout=10)
        assert worker.call(pow, 3, 2, timeout=10) == 9
    finally:
        worker.close()
