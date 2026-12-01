"""COLMAP's documented text geometry, in its original reconstruction units.

No pycolmap runtime dependency. Camera poses remain world-to-camera; a display
normalisation must never be used for triangulation or stereo depth.
"""
from __future__ import annotations

import math
import sqlite3
from pathlib import Path

import numpy as np


def quaternion_rotation(values):
    quaternion = np.asarray(values, dtype=np.float64)
    norm = np.linalg.norm(quaternion)
    if quaternion.shape != (4,) or not np.isfinite(quaternion).all() or norm < 1e-12:
        raise ValueError('COLMAP 相机旋转无效')
    w, x, y, z = quaternion / norm
    return np.array([[1-2*(y*y+z*z), 2*(x*y-z*w), 2*(x*z+y*w)],
                     [2*(x*y+z*w), 1-2*(x*x+z*z), 2*(y*z-x*w)],
                     [2*(x*z-y*w), 2*(y*z+x*w), 1-2*(x*x+y*y)]])


def _rows(path):
    with path.open(encoding='utf8') as stream:
        for line in stream:
            if line.lstrip().startswith('#'):
                continue
            yield line.strip()


def read_text_reconstruction(folder: Path):
    """Read finite poses, physical points and observation links from COLMAP TXT.

    A blank observations row is a valid second image line. Some COLMAP models
    contain multiple distinct features in one image's track; retain them but do
    not count them as independent cameras when assessing geometric support.
    """
    folder = Path(folder)
    if not all((folder / name).is_file() for name in ('images.txt', 'points3D.txt')):
        raise ValueError('COLMAP 模型 TXT 输出不完整')
    cameras = {}
    camera_path = folder/'cameras.txt'
    if camera_path.is_file():
        for line in _rows(camera_path):
            if not line:
                continue
            fields = line.split()
            try:
                identifier, width, height = int(fields[0]), int(fields[2]), int(fields[3])
                params = np.asarray(fields[4:], dtype=np.float64)
                if identifier <= 0 or identifier in cameras or min(width, height) <= 0 or not len(params) or not np.isfinite(params).all():
                    raise ValueError
                cameras[identifier] = {'id': identifier, 'model': fields[1], 'width': width, 'height': height, 'params': params}
            except (ValueError, IndexError) as exc:
                raise ValueError('COLMAP cameras.txt 相机内参无效') from exc
    images = {}
    lines = iter(_rows(folder/'images.txt'))
    for line in lines:
        if not line:
            continue
        fields = line.split(maxsplit=9)
        try:
            if len(fields) != 10:
                raise ValueError
            identifier, camera_id = int(fields[0]), int(fields[8])
            rotation = quaternion_rotation([float(v) for v in fields[1:5]])
            translation = np.asarray(fields[5:8], dtype=np.float64)
            observations = next(lines).split()
            if len(observations) % 3 or not np.isfinite(translation).all() or identifier <= 0 or identifier in images:
                raise ValueError
            if cameras and camera_id not in cameras:
                raise ValueError
            images[identifier] = {'id': identifier, 'camera_id': camera_id, 'name': fields[9],
                                  'rotation': rotation, 'translation': translation,
                                  'center': -rotation.T @ translation, 'feature_count': len(observations)//3}
        except StopIteration as exc:
            raise ValueError('COLMAP images.txt 数据行数量不完整') from exc
        except (ValueError, IndexError) as exc:
            raise ValueError('COLMAP images.txt 相机记录不完整或无效') from exc
    points = {}
    for line in _rows(folder/'points3D.txt'):
        if not line:
            continue
        fields = line.split()
        try:
            if len(fields) < 12 or (len(fields)-8) % 2:
                raise ValueError
            identifier = int(fields[0])
            xyz = np.asarray(fields[1:4], dtype=np.float64)
            color = np.asarray([int(v) for v in fields[4:7]], dtype=np.int16)
            error = float(fields[7])
            track = [(int(fields[i]), int(fields[i+1])) for i in range(8, len(fields), 2)]
            if identifier <= 0 or identifier in points or not np.isfinite(xyz).all() or not math.isfinite(error) or error < 0:
                raise ValueError
            if np.any(color < 0) or np.any(color > 255) or len(set(track)) != len(track):
                raise ValueError
            if any(image not in images or index < 0 for image, index in track):
                raise ValueError
            points[identifier] = {'id': identifier, 'xyz': xyz, 'color': color.astype(np.uint8), 'error': error, 'track': track}
        except (ValueError, IndexError, OverflowError) as exc:
            raise ValueError('COLMAP points3D.txt 点坐标、误差或观测轨迹无效') from exc
    return {'cameras': cameras, 'images': images, 'points': points}


def point_geometry(point, images):
    """Largest observed ray angle and all-camera positive-depth condition."""
    xyz = point['xyz']
    observations = [images[identifier] for identifier in dict.fromkeys(identifier for identifier, _ in point['track'])]
    rays = np.asarray([xyz-image['center'] for image in observations])
    lengths = np.linalg.norm(rays, axis=1)
    if np.any(lengths <= 1e-12):
        return 0., False
    rays /= lengths[:, None]
    cosine = np.clip(np.min(rays @ rays.T), -1., 1.)
    angle = float(np.degrees(np.arccos(cosine)))
    positive = all(float((image['rotation'] @ xyz + image['translation'])[2]) > 1e-10 for image in observations)
    return angle, positive


def geometric_quality(model):
    points, images = model['points'], model['images']
    angles, errors, lengths = [], [], []
    observations = {identifier: 0 for identifier in images}
    positive_count = reliable_count = triangulatable_count = duplicate_image_observations = 0
    for point in points.values():
        angle, positive = point_geometry(point, images)
        angles.append(angle); errors.append(point['error']); lengths.append(len(point['track']))
        positive_count += int(positive)
        distinct_images = set(identifier for identifier, _ in point['track'])
        duplicate_image_observations += len(point['track'])-len(distinct_images)
        triangulatable_count += int(positive and angle >= 1.5 and point['error'] <= 4. and len(distinct_images) >= 2)
        reliable_count += int(positive and angle >= 1.5 and point['error'] <= 2. and len(distinct_images) >= 3)
        for identifier, _ in point['track']:
            observations[identifier] += 1
    percentile = lambda values: [round(float(v), 5) for v in np.percentile(values, [10, 50, 90])] if len(values) else None
    return {'reliable_points': reliable_count,
            'triangulatable_points':triangulatable_count,
            'triangulatable_definition':'at least 2 distinct registered observations, positive depth in all, max ray angle >=1.5deg, mean reprojection error <=4px',
            'reliable_definition': 'at least 3 distinct registered observations, positive depth in all, max ray angle >=1.5deg, mean reprojection error <=2px',
            'positive_depth_points': positive_count,
            'two_view_points': sum(length == 2 for length in lengths),
            'repeated_image_observations': duplicate_image_observations,
            'triangulation_angle_deg_p10_p50_p90': percentile(angles),
            'reprojection_error_px_p10_p50_p90': percentile(errors),
            'track_length_p10_p50_p90': percentile(lengths),
            'observations_per_registered_image_p10_p50_p90': percentile(list(observations.values())),
            'observations_per_image': {images[i]['name']: value for i, value in observations.items()},
            'geometry_units': 'COLMAP world units; absolute scale is uncalibrated'}


def intrinsic_diagnostics(model, database: Path):
    """Compare solved focal lengths with the actual feature-import hints.

    A large change can be legitimate for macro optics, digital crops or weak
    EXIF. It is a calibration diagnostic, never a reason to force a hint as truth.
    """
    initial = {}
    if Path(database).is_file():
        try:
            with sqlite3.connect(Path(database).resolve().as_uri()+'?mode=ro', uri=True) as connection:
                for identifier, params, prior in connection.execute('SELECT camera_id, params, prior_focal_length FROM cameras'):
                    values=np.frombuffer(params,dtype='<f8')
                    if len(values) and np.isfinite(values).all():initial[identifier]=(values,bool(prior))
        except (sqlite3.Error,ValueError,TypeError):
            initial={}
    records=[]
    simple={'SIMPLE_PINHOLE','SIMPLE_RADIAL','RADIAL','SIMPLE_RADIAL_FISHEYE','RADIAL_FISHEYE'}
    for identifier,camera in model['cameras'].items():
        values=camera['params'];focal=values[0] if camera['model'] in simple else np.mean(values[:2])
        prior=initial.get(identifier)
        imported_focal=None
        if prior:
            imported_focal=float(prior[0][0] if camera['model'] in simple else np.mean(prior[0][:2]))
        ratio=float(focal/imported_focal) if imported_focal and imported_focal>0 else None
        records.append({'camera_id':identifier,'model':camera['model'],'size':[camera['width'],camera['height']],
                        'solved_focal_px':float(focal),'imported_focal_px':imported_focal,
                        'has_imported_focal_prior':prior[1] if prior else None,
                        'solved_to_imported_focal_ratio':ratio,
                        'approximate_horizontal_fov_deg':float(np.degrees(2*np.arctan(camera['width']/(2*values[0])))) if values[0]>0 else None,
                        'solved_parameters':values.tolist(),
                        'large_focal_change':bool(prior and prior[1] and ratio is not None and (ratio<.7 or ratio>1.4))})
    return {'cameras':records,'large_focal_change_cameras':sum(record['large_focal_change'] for record in records),
            'interpretation':'Large EXIF-to-solved focal changes require inspecting calibration and scene geometry; EXIF is not calibrated truth'}
