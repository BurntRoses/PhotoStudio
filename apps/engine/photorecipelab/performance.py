"""CPU policies and observed OpenCV settings for the serial local worker."""
from __future__ import annotations

import os
import platform
import subprocess
from functools import lru_cache

PROFILES = ('auto', 'eco', 'balanced', 'performance')


def _total_memory_bytes() -> int | None:
    if platform.system() == 'Darwin':
        try:
            return int(subprocess.check_output(['sysctl', '-n', 'hw.memsize'], timeout=2, text=True).strip())
        except (OSError, ValueError, subprocess.SubprocessError):
            return None
    if platform.system() == 'Linux':
        try:
            for line in open('/proc/meminfo', encoding='utf-8'):
                if line.startswith('MemTotal:'):
                    return int(line.split()[1]) * 1024
        except (OSError, ValueError, IndexError):
            return None
    return None


@lru_cache(maxsize=1)
def device_capabilities() -> dict:
    import cv2
    cores = max(1, os.cpu_count() or 1)
    memory = _total_memory_bytes()
    memory_gb = round(memory / (1024 ** 3), 1) if memory is not None else None
    low_memory = memory_gb is not None and memory_gb < 8
    chosen = 'eco' if low_memory or cores <= 2 else 'balanced'
    framework = next((line.partition(':')[2].strip()
                      for line in cv2.getBuildInformation().splitlines()
                      if line.strip().startswith('Parallel framework:')), 'unknown')
    return {
        'platform': platform.system(), 'architecture': platform.machine(),
        'logical_cpu_count': cores, 'memory_gb': memory_gb,
        'recommended_mode': chosen, 'backend': 'OpenCV CPU',
        'parallel_framework': framework,
        'thread_control_supported': framework.upper() != 'GCD',
        'gpu_acceleration': False,
        'explanation': ('CPU 由系统调度。' if framework.upper() == 'GCD'
                        else '根据 CPU 和内存容量选择目标计算线程数。'),
        'profiles': {
            key: {'threads': thread_count(key, cores, memory_gb)}
            for key in PROFILES
        }
    }


def thread_count(mode: str, cpu_count: int, memory_gb: float | None) -> int:
    if mode not in PROFILES:
        raise ValueError('不支持的计算策略')
    if mode == 'auto':
        mode = 'eco' if cpu_count <= 2 or (memory_gb is not None and memory_gb < 8) else 'balanced'
    if mode == 'eco':
        return min(cpu_count, 2)
    if mode == 'balanced':
        return min(cpu_count, 4)
    return min(cpu_count, 8 if memory_gb is None or memory_gb >= 12 else 4)


def apply_performance_mode(mode: str) -> dict:
    """Used inside the singleton background worker, not in each HTTP request."""
    import cv2
    caps = device_capabilities()
    threads = thread_count(mode, caps['logical_cpu_count'], caps['memory_gb'])
    cv2.setUseOptimized(True)
    cv2.setNumThreads(threads)
    reported = cv2.getNumThreads()
    return {'mode': mode, 'threads': reported, 'requested_threads': threads,
            'thread_limit_applied': caps['thread_control_supported'] and reported == threads,
            'parallel_framework': caps['parallel_framework'], 'backend': 'OpenCV CPU'}
