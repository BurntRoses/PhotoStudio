import base64
import json
from pathlib import Path
import subprocess
import tempfile

import cv2
import numpy as np

from .process_control import run_process
from .task_control import checkpoint


def depth_normals(view, rows, columns):
    depth = view['depth']
    rows = np.clip(rows, 1, depth.shape[0] - 2)
    columns = np.clip(columns, 1, depth.shape[1] - 2)
    inverse = np.linalg.inv(view['intrinsic'])
    center_depth = depth[rows, columns]
    valid = center_depth > 0
    points = []
    for delta_x, delta_y in ((-1, 0), (1, 0), (0, -1), (0, 1)):
        neighbor_depth = depth[rows + delta_y, columns + delta_x]
        valid &= (neighbor_depth > 0) & (np.abs(neighbor_depth - center_depth) < center_depth * .025)
        pixel = np.column_stack((columns + delta_x, rows + delta_y, np.ones(len(rows))))
        points.append(pixel @ inverse.T * neighbor_depth[:, None])
    normal = np.cross(points[3] - points[2], points[1] - points[0])
    length = np.linalg.norm(normal, axis=1)
    valid &= length > 1e-12
    normal = normal / np.maximum(length[:, None], 1e-12)
    toward_camera = -(np.column_stack((columns, rows, np.ones(len(rows)))) @ inverse.T)
    normal[np.einsum('ij,ij->i', normal, toward_camera) < 0] *= -1
    normal = normal @ view['rotation']
    normal[~valid] = 0
    return normal


def _write_oriented(path, xyz, normals, colors):
    schema = [('xyz', '<f4', (3,)), ('normals', '<f4', (3,)), ('rgb', 'u1', (3,))]
    records = np.empty(len(xyz), dtype=schema)
    records['xyz'], records['normals'], records['rgb'] = xyz, normals, colors
    header = ('ply\nformat binary_little_endian 1.0\n'
              f'element vertex {len(records)}\n'
              + ''.join(f'property float {key}\n' for key in ('x', 'y', 'z', 'nx', 'ny', 'nz'))
              + 'property uchar red\nproperty uchar green\nproperty uchar blue\nend_header\n')
    with path.open('wb') as stream:
        stream.write(header.encode('ascii'))
        records.tofile(stream)


def read_surface(path):
    with Path(path).open('rb') as stream:
        if stream.readline(100) != b'ply\n' or stream.readline(100).strip() != b'format binary_little_endian 1.0':
            raise ValueError('网格文件的 PLY 格式不受支持')
        counts, properties, element = {}, {}, None
        for _ in range(40):
            row = stream.readline(200).split()
            if row == [b'end_header']:
                break
            if len(row) == 3 and row[0] == b'element':
                element = row[1]
                counts[element] = int(row[2])
                properties[element] = []
            elif row and row[0] == b'property' and element:
                properties[element].append(row[1:])
        else:
            raise ValueError('网格文件缺少结束标记')
        vertex_count, face_count = counts.get(b'vertex', 0), counts.get(b'face', 0)
        if list(counts) != [b'vertex', b'face'] or not (3 < vertex_count <= 1_500_000 and 3 < face_count <= 3_000_000):
            raise ValueError('网格顶点或面数量超出范围')
        scalar = {b'float': '<f4', b'double': '<f8', b'uchar': 'u1'}
        try:
            schema = [(name.decode('ascii'), scalar[kind]) for kind, name in properties[b'vertex']]
            face = properties[b'face'][0]
            if len(properties[b'face']) != 1 or face[:1] != [b'list'] or face[2] not in (b'int', b'uint'):
                raise ValueError()
            count_dtype = {b'int':'<i4', b'uchar':'u1', b'uint':'<u4'}[face[1]]
            vertices = np.fromfile(stream, dtype=schema, count=vertex_count)
            faces = np.fromfile(stream, dtype=[('count',count_dtype),('indices','<i4',(3,))], count=face_count)
            xyz = np.column_stack([vertices[axis] for axis in ('x','y','z')])
            colors = np.column_stack([vertices[channel] for channel in ('red','green','blue')])
        except (KeyError, ValueError, IndexError) as exc:
            raise ValueError('网格需要带顶点颜色的 PLY 三角面') from exc
        if len(vertices) != vertex_count or len(faces) != face_count or np.any(faces['count'] != 3) or stream.read(1):
            raise ValueError('网格文件不完整或包含非三角面')
    return xyz, colors, faces['indices']


def write_surface(path, vertices, colors, faces):
    samples = np.empty(len(vertices), dtype=[('xyz', '<f4', (3,)), ('rgb', 'u1', (3,))])
    samples['xyz'], samples['rgb'] = vertices, colors
    triangles = np.empty(len(faces), dtype=[('count', 'u1'), ('indices', '<i4', (3,))])
    triangles['count'], triangles['indices'] = 3, faces
    header = ('ply\nformat binary_little_endian 1.0\n'
              f'element vertex {len(vertices)}\n'
              'property float x\nproperty float y\nproperty float z\n'
              'property uchar red\nproperty uchar green\nproperty uchar blue\n'
              f'element face {len(faces)}\nproperty list uchar int vertex_indices\nend_header\n')
    with path.open('wb') as stream:
        stream.write(header.encode('ascii'))
        samples.tofile(stream)
        triangles.tofile(stream)


def collapse_degenerate_triangles(vertices, colors, faces):
    span = float(np.ptp(vertices, axis=0).max())
    for _ in range(4):
        triangles = vertices[faces]
        normals = np.cross(triangles[:, 1]-triangles[:, 0], triangles[:, 2]-triangles[:, 0])
        degenerate = faces[np.linalg.norm(normals, axis=1) <= span**2 * 1e-12]
        if not len(degenerate):
            break
        pairs = degenerate[:, [[0, 1], [1, 2], [2, 0]]]
        distances = np.linalg.norm(vertices[pairs[:, :, 0]]-vertices[pairs[:, :, 1]], axis=2)
        edge = distances.argmin(axis=1)
        rows = np.arange(len(edge))
        short = distances[rows, edge] <= span * 1e-5
        if not short.any():
            break
        parents = np.arange(len(vertices))
        for first, second in pairs[rows, edge][short]:
            while parents[first] != first:
                first = parents[first]
            while parents[second] != second:
                second = parents[second]
            parents[max(first, second)] = min(first, second)
        while np.any(parents != parents[parents]):
            parents = parents[parents]
        faces = parents[faces]
        faces = faces[(faces[:, 0] != faces[:, 1]) & (faces[:, 1] != faces[:, 2]) & (faces[:, 2] != faces[:, 0])]
        used, inverse = np.unique(faces, return_inverse=True)
        vertices, colors, faces = vertices[used], colors[used], inverse.reshape(-1, 3)
    return vertices, colors, faces


def mesh_quality(vertices, faces):
    if not len(faces) or not np.isfinite(vertices).all() or faces.min() < 0 or faces.max() >= len(vertices):
        raise ValueError('网格顶点或面索引无效')
    center = np.median(vertices, axis=0)
    triangles = vertices[faces] - center
    normals = np.cross(triangles[:, 1]-triangles[:, 0], triangles[:, 2]-triangles[:, 0])
    area_scale = float(np.max(np.ptp(vertices, axis=0)))**2
    degenerate = int(np.count_nonzero(np.linalg.norm(normals,axis=1) <= area_scale*1e-12))
    edges = np.concatenate((faces[:,[0,1]],faces[:,[1,2]],faces[:,[2,0]]))
    _, inverse, counts = np.unique(np.sort(edges,axis=1),axis=0,return_inverse=True,return_counts=True)
    inverse = inverse.ravel()
    direction = np.bincount(inverse, weights=np.where(edges[:,0]<edges[:,1],1,-1))
    volume = float(np.einsum('ij,ij->i',triangles[:,0],np.cross(triangles[:,1],triangles[:,2])).sum()/6)
    result = {'vertices':len(vertices),'faces':len(faces),'open_edges':int(np.count_nonzero(counts==1)),
              'non_manifold_edges':int(np.count_nonzero(counts>2)),
              'winding_conflicts':int(np.count_nonzero((counts==2)&(direction!=0))),
              'degenerate_faces':degenerate,'signed_volume':volume}
    result['watertight'] = not any(result[key] for key in ('open_edges','non_manifold_edges','winding_conflicts','degenerate_faces')) and abs(volume)>area_scale**1.5*1e-8
    return result


def write_surface_viewer(mesh, target):
    vertices, colors, faces = read_surface(mesh)
    vertices = vertices.astype(np.float64)
    vertices -= (vertices.min(axis=0)+vertices.max(axis=0))/2
    vertices /= np.max(np.linalg.norm(vertices,axis=1))
    triangles = vertices[faces]
    normals = np.cross(triangles[:,1]-triangles[:,0],triangles[:,2]-triangles[:,0])
    if np.einsum('ij,ij->i',triangles[:,0],normals).sum()<0:
        faces=faces[:,[0,2,1]]
        normals=-normals
    smoothed = np.zeros_like(vertices)
    for corner in range(3):
        np.add.at(smoothed,faces[:,corner],normals)
    smoothed /= np.maximum(np.linalg.norm(smoothed,axis=1,keepdims=True),1e-12)
    buffers = {'vertex':np.column_stack((vertices,smoothed,colors/255)).astype('<f4'),
               'faces':faces.astype('<u4')}
    payload = json.dumps({name:base64.b64encode(buffer.tobytes()).decode('ascii') for name,buffer in buffers.items()})
    template = Path(__file__).with_name('static')/'surface-viewer.html'
    target.write_text(template.read_text(encoding='utf8').replace('__PHOTOSTUDIO_MESH__',payload),encoding='utf8')


def build_surface(target, xyz, normals, colors, cameras, mesher):
    valid = np.linalg.norm(normals,axis=1) > .9
    observed_xyz, observed_normals, observed_colors = xyz[valid], normals[valid], colors[valid]
    center = np.median(xyz, axis=0)
    offsets = np.asarray(cameras,dtype=float).reshape(-1,3)-center
    directions = offsets / np.maximum(np.linalg.norm(offsets,axis=1,keepdims=True),1e-12)
    report = {'status':'insufficient','oriented_points':len(observed_xyz),'supporting_views':len(cameras)}
    if len(observed_xyz)<1000 or len(cameras)<4 or np.linalg.norm(directions.mean(axis=0))>.83:
        return {**report,'reason':'各方向的有效表面观测不足，保留点云'}
    try:
        radius = float(np.percentile(np.linalg.norm(observed_xyz-center,axis=1),90))
        if radius<=1e-10:
            return {**report,'reason':'输入表面跨度不足'}
        normalized = (observed_xyz-center)/radius
        tree = cv2.flann_Index(np.float32(normalized),dict(algorithm=1,trees=4))
        _, basis = np.linalg.eigh(normalized.T @ normalized)
        basis = basis[:, ::-1].T.copy()
        basis[-1] *= np.linalg.det(basis)
        oblique = np.array([[1,2,2],[2,1,-2],[-2,2,-1]]) @ basis / 3
        with tempfile.TemporaryDirectory(prefix='surface-',dir=target.parent) as temporary:
            folder = Path(temporary)
            source, product = folder/'observations.ply', folder/'surface.ply'
            original = np.eye(3)
            last_basis = None
            for depth, frame in ((8,original),(8,oblique),(7,oblique),(6,oblique)):
                checkpoint(f'拟合三维表面 · 精度 {depth}')
                if frame is not last_basis:
                    _write_oriented(source,normalized @ frame.T,observed_normals @ frame.T,observed_colors)
                    last_basis = frame
                product.unlink(missing_ok=True)
                try:
                    mesher(source,product,depth)
                    vertices, colors, faces = read_surface(product)
                    if faces.min()<0 or faces.max()>=len(vertices):
                        continue
                    vertices, colors, faces = collapse_degenerate_triangles(vertices, colors, faces)
                    normalized_vertices = vertices @ frame
                    vertices = (normalized_vertices * radius + center).astype('<f4')
                    quality = mesh_quality(vertices,faces)
                except (OSError, ValueError, subprocess.SubprocessError):
                    continue
                report.update(quality, octree_depth=depth)
                if not quality['watertight']:
                    continue
                _, distances = tree.knnSearch(np.float32(normalized_vertices),1,params={'checks':48})
                inferred = float(np.mean(distances[:,0]>.075**2))
                if inferred>.40:
                    continue
                report['inferred_vertex_fraction'] = round(inferred,4)
                if quality['signed_volume'] < 0:
                    faces = faces[:, [0, 2, 1]]
                    report['signed_volume'] = -quality['signed_volume']
                write_surface(product, vertices, colors, faces)
                product.replace(target)
                break
            else:
                if 'watertight' not in report:
                    return {**report,'status':'failed','reason':'COLMAP 未生成可读取的三角网格，保留点云'}
                return {**report,'reason':'表面未通过闭合或观测覆盖检查，保留点云'}
    except (OSError, ValueError, cv2.error, subprocess.SubprocessError) as exc:
        return {**report,'status':'failed','reason':f'网格生成未完成：{exc}'[:280]}
    return {**report,'status':'completed','output_file':target.name,
            'method':'Screened Poisson; unsupported areas estimated, not measured'}


def colmap_surface(binary, source, target, depth, log_file):
    with log_file.open('ab') as log:
        process = run_process([binary,'poisson_mesher','--input_path',str(source),'--output_path',str(target),
            '--PoissonMeshing.depth',str(depth),'--PoissonMeshing.trim','0','--PoissonMeshing.num_threads','4'],
            stdout=log,stderr=subprocess.STDOUT,timeout=180)
    if process.returncode or not target.is_file():
        raise ValueError('COLMAP 未能生成闭合表面，请检查三维运行记录')
