"""OpenCV codecs with Python filesystem I/O for Windows Unicode paths.

Keep native streaming I/O where it supports the path. The Windows Unicode
fallback keeps channel order, depth and orientation flags; its compressed
buffer is written by memoryview to avoid a second bytes copy.
"""
from pathlib import Path
import sys

import cv2
import numpy as np

_NATIVE_UNICODE_PATHS = sys.platform != 'win32'


def _native_path(path: Path) -> bool:
    return _NATIVE_UNICODE_PATHS or str(path).isascii()


def imread(path: Path, flags: int = cv2.IMREAD_COLOR) -> np.ndarray | None:
    if _native_path(path):
        return cv2.imread(str(path), flags)
    try:
        with Path(path).open('rb') as handle:
            encoded = np.fromfile(handle, dtype=np.uint8)
    except OSError:
        return None
    if not encoded.size:
        return None
    return cv2.imdecode(encoded, flags)


def imwrite(path: Path, image: np.ndarray, params=None) -> bool:
    path = Path(path)
    if _native_path(path):
        return cv2.imwrite(str(path), image, [] if params is None else params)
    ok, encoded = cv2.imencode(path.suffix.lower(), image, [] if params is None else params)
    if not ok:
        return False
    with path.open('wb') as handle:
        return handle.write(memoryview(encoded).cast('B')) == encoded.nbytes
