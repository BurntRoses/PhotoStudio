"""On-device OpenCV CPU profile benchmark. Never infer Metal or Neural Engine use.

Usage (macOS): PYTHONPATH=apps/engine python scripts/benchmark_devices.py
Creates a dated JSON report under docs/quality/stage-09. No photo uploads.
"""
from __future__ import annotations

import json
import platform
import statistics
import sys
from pathlib import Path
from time import perf_counter

import cv2
import numpy as np

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'apps/engine'))
from photorecipelab.performance import device_capabilities,apply_performance_mode


def run_benchmark():
    rng=np.random.default_rng(111)
    # Deterministic realistic-ish uint8 frame; no disk or camera dependency.
    image=rng.integers(0,256,size=(1440,2560,3),dtype=np.uint8)
    report={'environment':{'system':platform.system(),'machine':platform.machine(),
         'processor':platform.processor(),'python':sys.version.split()[0],
         'opencv':cv2.__version__,'build_has_opencl':bool(cv2.ocl.haveOpenCL()),
         'opencl_currently_enabled':bool(cv2.ocl.useOpenCL())},
        'device_capabilities':device_capabilities(), 'test':'GaussianBlur + resize + grayscale, 2560x1440 uint8 BGR',
        'modes':{},'interpretation':'CPU throughput only; OpenCL flag does not demonstrate Metal GPU or ANE use'}
    for profile in ('eco','balanced','performance'):
        config=apply_performance_mode(profile)
        times=[]
        for trial in range(5):
            start=perf_counter()
            processed=cv2.GaussianBlur(image,(5,5),1.15)
            reduced=cv2.resize(processed,(1280,720),interpolation=cv2.INTER_AREA)
            cv2.cvtColor(reduced,cv2.COLOR_BGR2GRAY)
            elapsed=perf_counter()-start
            if trial>0:times.append(elapsed)
        report['modes'][profile]={'threads':config['threads'],
            'seconds_median':round(statistics.median(times),5),
            'seconds_min':round(min(times),5)}
    return report

if __name__=='__main__':
    data=run_benchmark()
    out=ROOT/'docs/quality/stage-09'/f'device_{platform.system().lower()}_{platform.machine()}.json'
    out.parent.mkdir(parents=True,exist_ok=True)
    out.write_text(json.dumps(data,indent=2,ensure_ascii=False),encoding='utf8')
    print(json.dumps(data,ensure_ascii=False,indent=2))
