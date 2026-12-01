"""Reap external algorithm processes on cancellation, failure or timeout."""
import subprocess
import time

from .task_control import checkpoint


def run_process(argv, *, stdout, stderr, timeout,env=None):
    checkpoint()
    process=subprocess.Popen(argv,stdout=stdout,stderr=stderr,env=env)
    start=time.monotonic()
    try:
        while process.poll() is None:
            checkpoint()
            if time.monotonic()-start>timeout:
                raise subprocess.TimeoutExpired(argv,timeout)
            time.sleep(.05)
        checkpoint()
        return subprocess.CompletedProcess(argv,process.returncode)
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=4)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
