"""Local sparse-model viewer, with real COLMAP camera centres and source thumbnails."""
from __future__ import annotations

import base64
import io
import json
from pathlib import Path

import numpy as np
from PIL import Image

from .reconstruction_model import quaternion_rotation


def _camera_projections(path: Path) -> dict[int, dict]:
    """Retain the original solved intrinsics, including unsupported models."""
    projections = {}
    ambiguous = set()
    if not path.is_file():
        return projections
    for line in path.read_text(encoding='utf8').splitlines():
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        fields = line.split()
        try:
            identifier, width, height = int(fields[0]), int(fields[2]), int(fields[3])
            params = [float(value) for value in fields[4:]]
            if identifier <= 0 or min(width, height) <= 0 or not params or not np.isfinite(params).all():
                continue
            if identifier in projections or identifier in ambiguous:
                projections.pop(identifier, None)
                ambiguous.add(identifier)
                continue
            projections[identifier] = {'model': fields[1], 'width': width, 'height': height, 'params': params}
        except (ValueError, IndexError, OverflowError):
            continue
    return projections


def _projection_rays(projection: dict | None) -> np.ndarray | None:
    """Invert supported COLMAP intrinsics at the four image boundaries.

    Rays use COLMAP's +X right, +Y down, +Z forward convention. Round-trip
    verification rejects non-convergent distortion inverses instead of giving
    an unsupported lens an invented calibrated frustum.
    """
    if projection is None:
        return None
    import cv2
    from .reconstruction_dense import DenseUnsupported, opencv_camera

    try:
        intrinsic, distortion = opencv_camera(projection)
        width, height = projection['width'], projection['height']
        pixels = np.array([[0., 0.], [width, 0.], [width, height], [0., height]], dtype=np.float64)
        criteria = (cv2.TERM_CRITERIA_COUNT | cv2.TERM_CRITERIA_EPS, 100, 1e-12)
        if hasattr(cv2, 'undistortPointsIter'):
            normalized = cv2.undistortPointsIter(pixels[:, None], intrinsic, distortion,
                                                 None, None, criteria)
        else:
            # OpenCV 5 folds the iteration argument into undistortPoints.
            normalized = cv2.undistortPoints(pixels[:, None], intrinsic, distortion, criteria=criteria)
        normalized = normalized.reshape(-1, 2)
        rays = np.column_stack((normalized, np.ones(4)))
        projected, _ = cv2.projectPoints(rays, np.zeros(3), np.zeros(3), intrinsic, distortion)
        if not np.isfinite(rays).all() or not np.allclose(projected.reshape(-1, 2), pixels, atol=1e-5, rtol=0):
            return None
        return rays
    except (DenseUnsupported, cv2.error, ValueError):
        return None


def camera_views(images_txt: Path, records: list[dict], images_dir: Path,
                 center: np.ndarray, scale: float) -> list[dict]:
    if not np.isfinite(scale) or scale <= 0:
        raise ValueError('点云显示尺度无效')
    mapping = {record['working_name']: record for record in records}
    if not images_txt.is_file():
        return []
    projections = _camera_projections(images_txt.with_name('cameras.txt'))
    # All images sharing an intrinsic record share the same boundary rays.
    projection_rays = {identifier: _projection_rays(value) for identifier, value in projections.items()}
    lines = [line for line in images_txt.read_text(encoding='utf8').splitlines()
             if not line.lstrip().startswith('#')]
    views = []
    for line in lines[::2]:
        parts = line.split(maxsplit=9)
        if len(parts) != 10 or parts[9] not in mapping:
            continue
        try:
            rotation = quaternion_rotation([float(v) for v in parts[1:5]])
            t = np.array([float(v) for v in parts[5:8]])
            camera_id = int(parts[8])
            if not np.isfinite(t).all() or camera_id <= 0:
                continue
            position = (-rotation.T @ t - center) / scale
            projection = projections.get(camera_id)
            rays = projection_rays.get(camera_id)
            supported = rays is not None
            if rays is None:
                # A generic orientation marker remains usable without claiming
                # the unprovided/unsupported intrinsics define its field of view.
                rays = np.array([[-.10, -.07, .18], [.10, -.07, .18],
                                 [.10, .07, .18], [-.10, .07, .18]]) / .18
            corners = (position + rays @ rotation * .18).tolist()
            record = mapping[parts[9]]
            path = (images_dir / parts[9]).resolve()
            if not path.is_relative_to(images_dir.resolve()):
                continue
            with Image.open(path) as image:
                image.thumbnail((640, 480))
                buffer = io.BytesIO()
                image.convert('RGB').save(buffer, format='JPEG', quality=78)
            views.append({'name': record['filename'], 'position': position.tolist(),
                          'rotation': rotation.tolist(),
                          'right': rotation[0].tolist(), 'up': (-rotation[1]).tolist(),
                          'forward': rotation[2].tolist(), 'corners': corners,
                          'projection': projection, 'projection_supported': supported,
                          'image': 'data:image/jpeg;base64,' + base64.b64encode(buffer.getvalue()).decode('ascii')})
        except (ValueError, OSError, KeyError):
            continue
    return views


def write_point_viewer(points: np.ndarray, target: Path, *, images_txt: Path,
                       records: list[dict], images_dir: Path, kind: str = 'sparse') -> dict:
    """Normalize a display copy without clipping or moving recovered samples."""
    cloud = np.asarray(points, dtype=np.float64)
    if cloud.ndim != 2 or cloud.shape[1] != 6:
        raise ValueError('点云显示需要XYZ和RGB六列')
    cloud = cloud[np.isfinite(cloud).all(axis=1)].copy()
    if len(cloud) < 8:
        raise ValueError('可显示的三维点不足')
    center = np.median(cloud[:, :3], axis=0)
    distances = np.linalg.norm(cloud[:, :3] - center, axis=1)
    scale = float(np.percentile(distances, 90))
    if scale < 1e-12:
        raise ValueError('三维点没有可显示的空间跨度')
    cloud[:, :3] = (cloud[:, :3] - center) / scale
    cameras = camera_views(images_txt, records, images_dir, center, scale)
    target.write_text(viewer_html(np.round(cloud, 6).tolist(), cameras, kind=kind), encoding='utf8')
    return {'displayed_points': len(cloud), 'registered_cameras': len(cameras),
            'center': center.tolist(), 'scale': scale, 'kind': kind}


def viewer_html(points: list, cameras: list[dict], *, kind: str = 'sparse') -> str:
    if kind not in {'sparse', 'dense'}:
        raise ValueError('三维查看器类型无效')
    payload = json.dumps({'points': points, 'cameras': cameras, 'kind': kind}, ensure_ascii=False,
                         separators=(',', ':')).replace('<', '\\u003c')
    resources = Path(__file__).with_name('static')
    return (_HTML.replace('__STYLE__', (resources/'cloud-viewer.css').read_text(encoding='utf8'))
            .replace('__SCRIPT__', (resources/'cloud-viewer.js').read_text(encoding='utf8'))
            .replace('__MODEL__', payload))


_HTML = r"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>三维重建 · PhotoStudio</title><style>__STYLE__</style></head><body>
<header><b id="kind">稀疏三维重建</b><div class="tools">
<button id="cameras" type="button" aria-pressed="true"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 7h4l2-3h4l2 3h4v13H4Z"/><circle cx="12" cy="13" r="4"/></svg>相机</button>
<button id="cloud" type="button" aria-pressed="true"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="m12 3 8 5v8l-8 5-8-5V8Zm0 0v18M4 8l8 5 8-5"/></svg>点云</button>
<button id="reset" type="button"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M8 4H4v4m12-4h4v4M4 16v4h4m8 0h4v-4"/></svg>适应模型</button>
<div class="source-control"><button id="sources" type="button" aria-expanded="false" aria-controls="source-menu" aria-haspopup="listbox"><span id="source-name">源视角</span><svg viewBox="0 0 24 24" aria-hidden="true"><path d="m7 10 5 5 5-5"/></svg></button><div class="source-menu" id="source-menu" role="listbox" aria-label="注册相机" hidden></div></div>
</div></header><main><canvas id="c" tabindex="0" role="img" aria-label="实际重建点云，拖动旋转、Shift拖动平移、滚轮缩放"></canvas><img id="source-overlay" alt="原照片与重建视角对照" hidden><aside id="photo" hidden><img id="photo-image" alt="所选相机的源视角"><button id="close-photo" class="photo-close" type="button" aria-label="关闭源照片"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="m6 6 12 12M6 18 18 6"/></svg></button><p id="photo-name"></p><div class="photo-actions"><button id="align" type="button" aria-pressed="false">对准此视角</button><button id="compare" type="button" aria-pressed="false">对照原片</button></div></aside></main>
<footer><span id="status"></span><span id="render-status"></span><span class="key-help">拖动旋转 · Shift 平移 · 滚轮缩放 · Home 归位</span></footer>
<script id="model" type="application/json">__MODEL__</script><script>__SCRIPT__</script></body></html>"""
