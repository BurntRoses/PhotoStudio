#!/usr/bin/env python3
"""Read-only dependency and hardware preflight for PhotoStudio.

No network, upload, file modifications, personal paths, or device benchmarks.
"""
from __future__ import annotations

import argparse
import importlib.metadata
import importlib.util
import json
import platform
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _module(name: str, distribution: str | None = None) -> dict:
    try:
        found = importlib.util.find_spec(name) is not None
    except (ImportError, ValueError, ModuleNotFoundError):
        found = False
    version = None
    if found:
        try:
            version = importlib.metadata.version(distribution or name)
        except importlib.metadata.PackageNotFoundError:
            pass
    return {"available": found, "version": version}


def diagnose() -> dict:
    version = sys.version_info
    supported = (3, 11) <= version[:2] < (3, 15)
    essential = {
        "fastapi": _module('fastapi'),
        "uvicorn": _module('uvicorn'),
        "numpy": _module('numpy'),
        "opencv": _module('cv2', 'opencv-python-headless'),
        "Pillow": _module('PIL', 'Pillow'),
        "imageio": _module('imageio'),
        "imageio-ffmpeg": _module('imageio_ffmpeg', 'imageio-ffmpeg'),
        "tifffile": _module('tifffile'),
        "imagecodecs": _module('imagecodecs'),
    }
    optional = {
        "rawpy": _module('rawpy'),
        "pytest": _module('pytest'),
        "colmap_binary": {"available": bool(shutil.which('colmap'))},
        "node_binary": {"available": bool(shutil.which('node'))},
    }
    root_free = shutil.disk_usage(ROOT).free
    return {
        "product": "PhotoStudio",
        "host": {"os": platform.system(), "machine": platform.machine(), "python": platform.python_version()},
        "supported_python": supported,
        "required_dependencies": essential,
        "optional_components": optional,
        "free_disk_gib_rounded": round(root_free / (1024**3)),
        "hardware_notes": "No RAW camera or Apple Metal benchmark is run by this diagnostic.",
        "ok": supported and all(x['available'] for x in essential.values()),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description='PhotoStudio read-only local dependency check')
    parser.add_argument('--json', action='store_true', help='machine-readable output without local paths')
    parser.add_argument('--strict', action='store_true', help='exit nonzero if Python/dependencies unsupported')
    args = parser.parse_args()
    info = diagnose()
    if args.json:
        print(json.dumps(info, ensure_ascii=False, indent=2))
    else:
        print(f"PhotoStudio | {info['host']['os']} {info['host']['machine']} | Python {info['host']['python']}")
        print('Engine environment:', 'READY' if info['ok'] else 'NEEDS SETUP')
        for group in ('required_dependencies', 'optional_components'):
            for name, meta in info[group].items():
                status = 'OK' if meta['available'] else ('MISSING' if group == 'required_dependencies' else 'OPTIONAL')
                print(f"  {name}: {status}" + (f" ({meta['version']})" if meta.get('version') else ''))
        print('This does not validate Nikon NEF, Safari, Metal, colour accuracy or image quality.')
    return int(args.strict and not info['ok'])


if __name__ == '__main__':
    raise SystemExit(main())
