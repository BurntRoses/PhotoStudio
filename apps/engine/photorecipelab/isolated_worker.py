"""A restartable single process with bounded waits and explicit ownership.

Python 3.11–3.13 executors cannot terminate a running future through a public
API. Owning the Process directly also lets desktop shutdown reap native work.
"""
from __future__ import annotations

import multiprocessing
import signal
import threading


class WorkerUnavailable(RuntimeError):
    pass


def _serve(connection):
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        while True:
            try:
                function, arguments = connection.recv()
            except EOFError:
                break
            try:
                result = (True, function(*arguments))
            except Exception as exc:
                result = (False, exc)
            try:
                connection.send(result)
            except Exception:
                break
    finally:
        connection.close()


class IsolatedWorker:
    def __init__(self, name):
        self.name = name
        self._state = threading.Lock()
        self._call = threading.Lock()
        self._process = self._connection = None
        self._closed = False

    def _retire(self, process):
        with self._state:
            if self._process is process:
                connection, self._connection = self._connection, None
                self._process = None
            else:
                connection = None
        if process is not None:
            if process.is_alive():
                process.terminate()
            process.join(timeout=2)
            if process.is_alive():
                process.kill()
                process.join(timeout=1)
        if connection:
            connection.close()

    def call(self, function, *arguments, timeout=90):
        with self._call:
            with self._state:
                if self._closed:
                    raise WorkerUnavailable('工作进程已关闭')
                process = self._process
            if process is not None and not process.is_alive():
                self._retire(process)
            with self._state:
                if self._closed:
                    raise WorkerUnavailable('工作进程已关闭')
                if self._process is None:
                    context = multiprocessing.get_context('spawn')
                    connection, child = context.Pipe()
                    process = context.Process(target=_serve, args=(child,), name=self.name, daemon=True)
                    process.start()
                    child.close()
                    self._process, self._connection = process, connection
                process, connection = self._process, self._connection
            try:
                connection.send((function, arguments))
                if not connection.poll(timeout):
                    self._retire(process)
                    raise TimeoutError('工作进程超时，已停止本次计算')
                succeeded, value = connection.recv()
            except TimeoutError:
                raise
            except (EOFError, BrokenPipeError, OSError, ValueError) as exc:
                self._retire(process)
                raise WorkerUnavailable('工作进程中断，请重试') from exc
            if not succeeded:
                raise value
            return value

    def reset(self):
        with self._state:
            process = self._process
        self._retire(process)

    def close(self):
        with self._state:
            self._closed = True
        self.reset()
