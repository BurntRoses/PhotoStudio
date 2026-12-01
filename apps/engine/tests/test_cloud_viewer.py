import json

import numpy as np
import pytest
from PIL import Image

from photorecipelab.cloud_viewer import camera_views, viewer_html, write_point_viewer


def test_camera_centres_use_real_colmap_pose_and_source(tmp_path):
    Image.new('RGB', (400, 200), (30, 90, 150)).save(tmp_path/'frame.jpg')
    model = tmp_path/'images.txt'
    model.write_text('# COLMAP images\n1 1 0 0 0 -2 0 0 1 frame.jpg\n0 0 -1\n', encoding='utf8')
    cameras = camera_views(model, [{'working_name':'frame.jpg', 'filename':'source.jpg'}],
                           tmp_path, np.array([1., 0., 0.]), 2.)
    assert len(cameras) == 1
    assert cameras[0]['position'] == [.5, 0., 0.]
    assert cameras[0]['name'] == 'source.jpg'
    assert cameras[0]['image'].startswith('data:image/jpeg;base64,')
    assert len(cameras[0]['corners']) == 4
    assert cameras[0]['projection'] is None
    assert cameras[0]['projection_supported'] is False
    np.testing.assert_allclose(cameras[0]['rotation'], np.eye(3))
    assert cameras[0]['right'] == [1., 0., 0.]
    assert cameras[0]['up'] == [0., -1., 0.]
    assert cameras[0]['forward'] == [0., 0., 1.]


@pytest.mark.parametrize('model,params', [
    ('SIMPLE_PINHOLE', [480., 317., 203.]),
    ('PINHOLE', [480., 510., 317., 203.]),
    ('SIMPLE_RADIAL', [480., 317., 203., .08]),
    ('RADIAL', [480., 317., 203., .08, -.015]),
    ('OPENCV', [480., 510., 317., 203., .08, -.015, .003, -.002]),
    ('FULL_OPENCV', [480., 510., 317., 203., .08, -.015, .003, -.002, .004, .006, -.003, .001]),
])
def test_synthetic_camera_frustum_roundtrips_actual_colmap_intrinsics(tmp_path, model, params):
    """Analytic camera fixtures test geometry; these are not real-photo evidence."""
    Image.new('RGB', (320, 200), (30, 90, 150)).save(tmp_path/'frame.jpg')
    (tmp_path/'cameras.txt').write_text(f'7 {model} 640 400 ' + ' '.join(map(str, params)) + '\n')
    angle = .64
    q = [np.cos(angle / 2), 0., np.sin(angle / 2), 0.]
    translation = np.array([.7, -.2, 1.3])
    (tmp_path/'images.txt').write_text(
        '1 ' + ' '.join(map(str, [*q, *translation])) + ' 7 frame.jpg\n\n')
    center, scale = np.array([1.2, -.3, .4]), 2.7
    view, = camera_views(tmp_path/'images.txt', [{'working_name': 'frame.jpg', 'filename': 'source.jpg'}],
                         tmp_path, center, scale)
    rotation = np.array([[np.cos(angle), 0., np.sin(angle)], [0., 1., 0.],
                         [-np.sin(angle), 0., np.cos(angle)]])
    np.testing.assert_allclose(view['rotation'], rotation, atol=1e-14)
    np.testing.assert_allclose(view['position'], (-rotation.T @ translation - center) / scale)
    np.testing.assert_allclose(view['right'], rotation[0])
    np.testing.assert_allclose(view['up'], -rotation[1])
    np.testing.assert_allclose(view['forward'], rotation[2])
    assert view['projection'] == {'model': model, 'width': 640, 'height': 400, 'params': params}
    assert view['projection_supported'] is True
    rays = (np.array(view['corners']) - view['position']) @ rotation.T
    np.testing.assert_allclose(rays[:, 2], .18)
    x, y = (rays[:, :2] / rays[:, 2, None]).T
    if model in {'SIMPLE_PINHOLE', 'SIMPLE_RADIAL', 'RADIAL'}:
        fx = fy = params[0]; cx, cy = params[1:3]
        distortion = [0.] * 8
        if model != 'SIMPLE_PINHOLE': distortion[0] = params[3]
        if model == 'RADIAL': distortion[1] = params[4]
    else:
        fx, fy, cx, cy = params[:4]
        distortion = [0.] * 8
        if model != 'PINHOLE': distortion[:4] = params[4:8]
        if model == 'FULL_OPENCV': distortion[4:] = params[8:12]
    k1, k2, p1, p2, k3, k4, k5, k6 = distortion
    r2 = x*x + y*y
    radial = (1+k1*r2+k2*r2**2+k3*r2**3)/(1+k4*r2+k5*r2**2+k6*r2**3)
    distorted_x = x*radial+2*p1*x*y+p2*(r2+2*x*x)
    distorted_y = y*radial+p1*(r2+2*y*y)+2*p2*x*y
    projected = np.column_stack((fx*distorted_x+cx, fy*distorted_y+cy))
    np.testing.assert_allclose(projected, [[0., 0.], [640., 0.], [640., 400.], [0., 400.]], atol=1e-5)


@pytest.mark.parametrize('camera_line,expected_projection', [
    ('1 OPENCV_FISHEYE 400 200 300 300 200 100 0 0 0 0',
     {'model': 'OPENCV_FISHEYE', 'width': 400, 'height': 200, 'params': [300., 300., 200., 100., 0., 0., 0., 0.]}),
    ('1 PINHOLE 400 200 -300 300 200 100',
     {'model': 'PINHOLE', 'width': 400, 'height': 200, 'params': [-300., 300., 200., 100.]}),
    ('1 PINHOLE 400 200 300 300 200',
     {'model': 'PINHOLE', 'width': 400, 'height': 200, 'params': [300., 300., 200.]}),
    ('1 PINHOLE 400 200 nan 300 200 100', None),
])
def test_unknown_invalid_intrinsics_never_claim_supported_projection(tmp_path, camera_line, expected_projection):
    Image.new('RGB', (400, 200)).save(tmp_path/'frame.jpg')
    (tmp_path/'images.txt').write_text('1 1 0 0 0 0 0 0 1 frame.jpg\n\n')
    (tmp_path/'cameras.txt').write_text(camera_line + '\n')
    view, = camera_views(tmp_path/'images.txt', [{'working_name': 'frame.jpg', 'filename': 'frame.jpg'}],
                         tmp_path, np.zeros(3), 1.)
    assert view['projection'] == expected_projection
    assert view['projection_supported'] is False
    assert len(view['corners']) == 4


def test_missing_invalid_and_external_sources_are_not_camera_views(tmp_path):
    assert camera_views(tmp_path/'missing', [], tmp_path, np.zeros(3), 1.) == []
    model = tmp_path/'images.txt'
    model.write_text('1 nan 0 0 0 0 0 0 1 frame.jpg\n\n2 1 0 0 0 0 0 0 1 ../outside.jpg\n\n', encoding='utf8')
    records = [{'working_name':n, 'filename':n} for n in ['frame.jpg','../outside.jpg']]
    assert camera_views(model, records, tmp_path, np.zeros(3), 1.) == []


def test_viewer_preserves_data_without_interpreting_filenames_as_markup():
    name = '</script><img src=x onerror=alert(1)>'
    html = viewer_html([[0, 0, 0, 10, 20, 30]], [{'name':name}])
    payload = html.split('<script id="model" type="application/json">', 1)[1].split('</script>', 1)[0]
    assert '<' not in payload
    assert json.loads(payload)['cameras'][0]['name'] == name
    assert "get('photo-name').textContent=camera.name" in html


def test_viewer_display_copy_preserves_geometry_and_has_no_remote_runtime(tmp_path):
    points=np.column_stack([np.arange(12),np.sin(np.arange(12)),np.cos(np.arange(12)),
                            np.full((12,3),128.)]).astype(float)
    points[0,0]=1000.
    source=points.copy()
    stats=write_point_viewer(points,tmp_path/'viewer.html',images_txt=tmp_path/'missing',
                             records=[],images_dir=tmp_path,kind='dense')
    html=(tmp_path/'viewer.html').read_text()
    payload=json.loads(html.split('<script id="model" type="application/json">')[1].split('</script>')[0])
    recovered=np.array(payload['points'])[:,:3]*stats['scale']+np.array(stats['center'])
    np.testing.assert_allclose(recovered,source[:,:3],atol=stats['scale']*1e-6)
    np.testing.assert_array_equal(points,source)
    assert len(payload['points'])==12 and payload['kind']=='dense'
    assert '<script src=' not in html and '<link rel="stylesheet"' not in html
    assert "requestAnimationFrame(draw)" in html and 'gl.drawArrays(gl.POINTS' in html
