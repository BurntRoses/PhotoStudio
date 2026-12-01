"""Worker-local cooperative checkpoints; native calls finish before cancellation."""
from contextlib import contextmanager
from contextvars import ContextVar


class WorkflowCancelled(RuntimeError):
    pass


_callback = ContextVar('photostudio_task_checkpoint', default=None)


def checkpoint(message=None):
    callback = _callback.get()
    if callback is not None:
        callback(message)


@contextmanager
def task_context(callback):
    token = _callback.set(callback)
    try:
        yield
    finally:
        _callback.reset(token)
