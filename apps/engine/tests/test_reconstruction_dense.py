"""Measured CPU stereo against known geometry; no mocked depth provider."""
import json
from pathlib import Path

import cv2
import numpy as np
import pytest

from photorecipelab.reconstruction_dense import (DenseUnsupported, opencv_camera,
    stereo_depth, consistent_samples, reconstruct_dense, select_pairs,
    sparse_support_index, within_sparse_support,refine_disparity)
from photorecipelab.reconstruction_model import quaternion_rotation, read_text_reconstruction, geometric_quality


def camera(model='PINHOLE'):
    return {'id':1,'model':model,'width':480,'height':320,'params':np.array([300.,300.,240.5,160.5])}


def plane_scene(centers, occluder=False):
    """Two truly separate textured planes, rendered by calibrated ray casting."""
    rng=np.random.default_rng(20261116)
    texture=rng.integers(15,240,(640,960,3),dtype=np.uint8)
    texture=cv2.GaussianBlur(texture,(3,3),.6)
    second=rng.integers(15,240,(640,960,3),dtype=np.uint8)
    second=cv2.GaussianBlur(second,(3,3),.6)
    y,x=np.indices((320,480),dtype=np.float32);images=[];truth=[];poses=[]
    for center in centers:
        center=np.asarray(center,dtype=np.float64)
        def plane(depth,source):
            world_x=(x-240)/300*depth+center[0];world_y=(y-160)/300*depth+center[1]
            pixels=cv2.remap(source,(world_x*100+480).astype(np.float32),(world_y*100+320).astype(np.float32),cv2.INTER_LINEAR)
            return pixels,world_x,world_y
        image,_,_=plane(3.,texture);depth=np.full((320,480),3.,dtype=np.float32)
        if occluder:
            front,wx,wy=plane(2.2,second);inside=(np.abs(wx)<.35)&(np.abs(wy)<.35)
            image[inside]=front[inside];depth[inside]=2.2
        images.append(image);truth.append(depth)
        poses.append({'rotation':np.eye(3),'translation':-center,'center':center})
    return images,truth,poses


@pytest.mark.parametrize('center',[(.15,0.,0.),(-.15,0.,0.),(0.,.15,0.)])
def test_stereo_actual_correspondence_recovers_metric_plane(center):
    images,truth,poses=plane_scene([(0,0,0),center])
    xx,yy=np.meshgrid(np.linspace(-1.5,1.5,8),np.linspace(-.8,.8,5))
    sparse=np.column_stack([xx.ravel(),yy.ravel(),np.full(xx.size,3.)])
    view=stereo_depth(images[0],images[1],camera(),camera(),poses[0],poses[1],sparse,480)
    valid=view['depth']>0
    assert valid.sum()>20000
    # These are independent world-depth targets, not reapplication of Q.
    assert np.median(np.abs(view['depth'][valid]-3.))<.03
    assert np.percentile(np.abs(view['depth'][valid]-3.),95)<.06
    assert view['statistics']['left_right_consistent_pixels']<=view['statistics']['matched_pixels']


def text_scene(root,centers,occluder=False):
    images,truth,poses=plane_scene(centers,occluder)
    model=root/'text';source=root/'images';model.mkdir();source.mkdir()
    (model/'cameras.txt').write_text('1 PINHOLE 480 320 300 300 240.5 160.5\n')
    points=[]
    for depth in ([2.2,3.] if occluder else [3.]):
        for x in np.linspace(-.7,.7,10):
            for y in np.linspace(-.6,.6,8):points.append((x,y,depth))
    rows=[];p_rows=[]
    for i,(image,pose) in enumerate(zip(images,poses),1):
        cv2.imwrite(str(source/f'{i}.png'),image)
        t=pose['translation'];rows.append(f'{i} 1 0 0 0 {t[0]} {t[1]} {t[2]} 1 {i}.png')
        observations=[]
        for j,point in enumerate(points,1):
            p=np.asarray(point)+t;observations.extend([str(300*p[0]/p[2]+240.5),str(300*p[1]/p[2]+160.5),str(j)])
        rows.append(' '.join(observations))
    for i,(x,y,z) in enumerate(points,1):
        tracks=' '.join(f'{view} {i-1}' for view in range(1,len(images)+1))
        p_rows.append(f'{i} {x} {y} {z} 120 130 140 .1 {tracks}')
    (model/'images.txt').write_text('\n'.join(rows)+'\n');(model/'points3D.txt').write_text('\n'.join(p_rows)+'\n')
    return model,source


def read_ply(path):
    with path.open('rb') as stream:
        lines=[]
        while True:
            line=stream.readline().decode('ascii').strip();lines.append(line)
            if line=='end_header':break
        count=int(next(line.split()[-1] for line in lines if line.startswith('element vertex')))
        records=np.frombuffer(stream.read(),dtype=[('xyz','<f4',(3,)),('rgb','u1',(3,))])
    assert len(records)==count
    return records


def test_three_view_fusion_keeps_real_planes_and_rejects_occlusion_interpolation(tmp_path):
    model,source=text_scene(tmp_path,[(-.3,0,0),(-.15,0,0),(0,0,0),(.15,0,0),(.3,0,0)],occluder=True)
    outputs,report=reconstruct_dense(model,source,tmp_path/'out',480)
    assert report['status']=='completed' and report['accepted_points']>5000
    assert report['computed_reference_views']==5
    assert report['accepted_points']<=report['three_view_consistent_samples']<=report['tested_samples']
    assert 'dense_cloud.ply' in outputs
    points=read_ply(tmp_path/'out/dense_cloud.ply')['xyz']
    plane_error=np.minimum(np.abs(points[:,2]-3.),np.abs(points[:,2]-2.2))
    assert np.median(plane_error)<.03
    assert np.percentile(plane_error,95)<.08
    assert np.mean((points[:,2]>2.32)&(points[:,2]<2.86))<.01
    assert (tmp_path/'out/dense_reconstruction_report.json').is_file()


def test_third_view_is_required_and_occluded_points_supply_no_confirmation():
    world=np.array([[0.,0.,3.],[0.,0.,2.],[0.,0.,1.]])
    view={'rotation':np.eye(3),'translation':np.zeros(3),'intrinsic':np.array([[10.,0,5],[0,10,5],[0,0,1]]),
          'depth':np.full((10,10),2.,dtype=np.float32)}
    support,conflicts,error=consistent_samples(world,{1:view})
    np.testing.assert_array_equal(support,[0,1,0]);np.testing.assert_array_equal(conflicts,[0,0,1])
    assert np.isinf(error[0]) and error[1]==0
    assert not consistent_samples(world,{1:view},exclude=(1,))[0].any()


def test_only_independent_precise_free_space_observations_can_outvote_support():
    world=np.array([[0.,0.,3.]])
    source={'rotation':np.eye(3),'translation':np.zeros(3),'focal_baseline_world_pixels':300.}
    view={**source,'intrinsic':np.array([[10.,0,5.],[0,10.,5.],[0,0,1.]])}
    def measurement(z,**overrides):
        return {**view,'depth':np.full((10,10),z,np.float32),**overrides}
    evidence={1:measurement(3.),2:measurement(3.085,partner=6),3:measurement(3.085,partner=7)}
    assert consistent_samples(world,evidence,source=source)[1][0] == 1
    assert consistent_samples(world,{1:evidence[1],2:evidence[2]},source=source)[1][0] == 0
    reversed_pair={1:evidence[1],2:measurement(3.085,partner=3),3:measurement(3.085,partner=2)}
    assert consistent_samples(world,reversed_pair,source=source)[1][0] == 0
    for reference in [measurement(2.91),measurement(3.05,focal_baseline_world_pixels=12.)]:
        assert consistent_samples(world,{1:evidence[1],2:reference,3:reference},source=source)[1][0] == 0


def test_sparse_support_nearest_and_local_spacing_match_brute_force(tmp_path):
    model,source=text_scene(tmp_path,[(-.15,0,0),(0,0,0),(.15,0,0)])
    raw=read_text_reconstruction(model)
    index=sparse_support_index(raw)
    assert index['points']==len(raw['points'])
    xyz=np.asarray([point['xyz'] for point in raw['points'].values()])
    features=np.float32((xyz-index['center'])/index['radius'])
    pairwise=np.square(features[:,None]-features[None,:]).sum(axis=-1)
    limits=np.clip(3*np.sqrt(np.sort(pairwise,axis=1)[:,6]),.005,.07)
    rng=np.random.default_rng(220)
    query=np.vstack([xyz+rng.normal(0,.02,xyz.shape),xyz+rng.normal(0,.07,xyz.shape)])
    distances=np.square(np.float32((query-index['center'])/index['radius'])[:,None]-features[None,:]).sum(axis=-1)
    nearest=distances.argmin(axis=1)
    expected=distances.min(axis=1) <= limits[nearest]**2
    assert expected.any() and (~expected).any()
    np.testing.assert_array_equal(within_sparse_support(query,index),expected)


@pytest.mark.parametrize('brightness',[1,80,220])
def test_untextured_surfaces_have_no_measured_stereo_evidence(brightness):
    images,_,poses=plane_scene([(0,0,0),(.15,0,0)])
    images=[np.full_like(image,brightness) for image in images]
    sparse=np.array([[x,y,3.] for x in np.linspace(-1,1,8) for y in np.linspace(-.6,.6,5)])
    view=stereo_depth(images[0],images[1],camera(),camera(),poses[0],poses[1],sparse,480)
    assert not (view['depth']>0).any()


def test_independent_sensor_noise_is_not_a_recoverable_surface():
    images,_,poses=plane_scene([(0,0,0),(.15,0,0)])
    rng=np.random.default_rng(431)
    images=[np.clip(120+rng.normal(0,8,image.shape),0,255).astype(np.uint8) for image in images]
    sparse=np.array([[x,y,3.] for x in np.linspace(-1,1,8) for y in np.linspace(-.6,.6,5)])
    view=stereo_depth(images[0],images[1],camera(),camera(),poses[0],poses[1],sparse,480)
    assert np.count_nonzero(view['depth'])<100


def test_periodic_single_axis_stripes_are_rejected_as_ambiguous():
    images,_,poses=plane_scene([(0,0,0),(.15,0,0)])
    x=np.arange(480);stripe=np.tile(((x//5)%2*120+50).astype(np.uint8),(320,1))
    images=[cv2.cvtColor(stripe,cv2.COLOR_GRAY2BGR),cv2.cvtColor(np.roll(stripe,-15,axis=1),cv2.COLOR_GRAY2BGR)]
    sparse=np.array([[x,y,3.] for x in np.linspace(-1,1,8) for y in np.linspace(-.6,.6,5)])
    view=stereo_depth(images[0],images[1],camera(),camera(),poses[0],poses[1],sparse,480)
    assert not (view['depth']>0).any()


def test_dark_textured_material_is_not_removed_by_a_brightness_cutoff():
    images,_,poses=plane_scene([(0,0,0),(.15,0,0)])
    images=[np.uint8(image.astype(np.float32)*.35) for image in images]
    sparse=np.array([[x,y,3.] for x in np.linspace(-1,1,8) for y in np.linspace(-.6,.6,5)])
    view=stereo_depth(images[0],images[1],camera(),camera(),poses[0],poses[1],sparse,480)
    assert np.count_nonzero(view['depth'])>10000


def test_ncc_peak_refines_a_biased_fractional_match_against_real_pixels():
    images,_,_=plane_scene([(0,0,0),(.15,0,0)])
    gray=[cv2.cvtColor(image,cv2.COLOR_BGR2GRAY) for image in images]
    # The independent calibrated scene has 300*.15/3 == 15 px disparity.
    biased=np.full(gray[0].shape,15.35,dtype=np.float32)
    refined,distinct,_,_=refine_disparity(*gray,biased)
    interior=np.zeros(distinct.shape,dtype=bool);interior[15:-15,70:-20]=True
    valid=distinct&interior
    assert valid.sum()>20000 and np.median(np.abs(refined[valid]-15.))<.1
    flat=np.full(gray[0].shape,80,dtype=np.uint8)
    assert not refine_disparity(flat,flat,biased)[1].any()


def test_flat_background_cannot_borrow_the_object_edges_texture():
    centers=[(0,0,0),(.15,0,0)]
    images,_,poses=plane_scene(centers)
    yy,xx=np.indices((320,480));source_mask=None
    for index,(center,image) in enumerate(zip(centers,images)):
        world_x=(xx-240)/300*3.+center[0];world_y=(yy-160)/300*3.
        inside=(np.abs(world_x)<.6)&(np.abs(world_y)<.4)
        image[~inside]=24
        if index==0:source_mask=inside
    sparse=np.array([[x,y,3.] for x in np.linspace(-.5,.5,8) for y in np.linspace(-.3,.3,5)])
    view=stereo_depth(*images,camera(),camera(),*poses,sparse,480)
    definite_background=cv2.dilate(source_mask.astype(np.uint8),np.ones((7,7),np.uint8))==0
    assert np.count_nonzero(view['depth'][source_mask])>4000
    assert not np.count_nonzero(view['depth'][definite_background])


def test_convergent_telephoto_views_keep_the_common_subject_inside_rectification():
    from photorecipelab.reconstruction_dense import _candidate_samples
    focal=3000.;cx=240.;cy=160.;depth=3.
    c=camera();c['params']=np.array([focal,focal,cx+.5,cy+.5])
    rng=np.random.default_rng(217)
    texture=cv2.GaussianBlur(rng.integers(10,245,(800,800,3),dtype=np.uint8),(3,3),.6)
    y,x=np.indices((320,480),dtype=np.float64)
    rays=np.stack([(x-cx)/focal,(y-cy)/focal,np.ones_like(x)],axis=-1)
    images=[];poses=[]
    for camera_x in [-.45,.45]:
        center=np.array([camera_x,0.,0.]);forward=np.array([-camera_x,0.,depth]);forward/=np.linalg.norm(forward)
        right=np.cross([0.,1.,0.],forward);right/=np.linalg.norm(right)
        rotation=np.vstack([right,[0.,1.,0.],forward])
        world_rays=rays@rotation;scale=depth/world_rays[...,2]
        world=center+world_rays*scale[...,None]
        pixels=cv2.remap(texture,np.float32(world[...,0]*1200+400),np.float32(world[...,1]*1200+400),cv2.INTER_LINEAR)
        images.append(pixels);poses.append({'rotation':rotation,'translation':-rotation@center,'center':center})
    sparse=np.array([[xx,yy,depth] for xx in np.linspace(-.1,.1,8) for yy in np.linspace(-.1,.1,6)])
    view=stereo_depth(images[0],images[1],c,c,poses[0],poses[1],sparse,480)
    world,_,_=_candidate_samples(view)
    assert len(world)>20000
    assert np.median(np.abs(world[:,2]-depth))<.02
    assert abs(view['statistics']['rectified_principal_offset_px'])>480


def test_pure_rotation_cannot_become_a_dense_surface(tmp_path):
    model,source=text_scene(tmp_path,[(0,0,0)]*4)
    assert not select_pairs(read_text_reconstruction(model))
    outputs,report=reconstruct_dense(model,source,tmp_path/'out',480)
    assert report['status']=='unsupported' and report['accepted_points']==0
    assert outputs==['dense_reconstruction_report.json'] and not (tmp_path/'out/dense_cloud.ply').exists()


def test_dense_cancel_does_not_publish_a_partial_cloud(tmp_path):
    from photorecipelab.task_control import task_context,WorkflowCancelled
    model,source=text_scene(tmp_path,[(-.15,0,0),(0,0,0),(.15,0,0)])
    def stop(message):
        if message and message.startswith('CPU 稠密深度 2/'):
            raise WorkflowCancelled()
    with task_context(stop),pytest.raises(WorkflowCancelled):reconstruct_dense(model,source,tmp_path/'out',480)
    assert not (tmp_path/'out/dense_cloud.ply').exists()
    assert not (tmp_path/'out/dense_reconstruction_report.json').exists()


def test_native_dense_failure_records_the_error_without_publishing_a_cloud(tmp_path,monkeypatch):
    import photorecipelab.reconstruction_dense as dense
    model,source=text_scene(tmp_path,[(-.15,0,0),(0,0,0),(.15,0,0)])
    def failed_index(model):raise cv2.error('native sparse support failure')
    monkeypatch.setattr(dense,'sparse_support_index',failed_index)
    outputs,report=reconstruct_dense(model,source,tmp_path/'out',480)
    assert report['status']=='failed' and report['accepted_points']==0
    assert 'native sparse support failure' in report['reason']
    assert 'dense_reconstruction_report.json' in outputs and 'dense_cloud.ply' not in outputs
    assert not (tmp_path/'out/dense_cloud.ply').exists()


def test_unsupported_projection_never_silently_uses_pinhole(tmp_path):
    model,source=text_scene(tmp_path,[(-.15,0,0),(0,0,0),(.15,0,0)])
    (model/'cameras.txt').write_text('1 OPENCV_FISHEYE 480 320 300 300 240 160 0 0 0 0\n')
    _,report=reconstruct_dense(model,source,tmp_path/'out',480)
    assert report['status']=='unsupported' and 'OPENCV_FISHEYE' in report['reason']


@pytest.mark.parametrize('model,params,expected',[
    ('SIMPLE_PINHOLE',[300,240,160],[0,0,0,0,0]),
    ('SIMPLE_RADIAL',[300,240,160,.01],[.01,0,0,0,0]),
    ('RADIAL',[300,240,160,.01,.02],[.01,.02,0,0,0]),
    ('OPENCV',[300,310,240,160,.01,.02,.03,.04],[.01,.02,.03,.04,0]),
    ('FULL_OPENCV',[300,310,240,160,.01,.02,.03,.04,.05,.06,.07,.08],[.01,.02,.03,.04,.05,.06,.07,.08])])
def test_supported_distortion_has_exact_coefficient_order(model,params,expected):
    c=camera();c.update(model=model,params=np.array(params))
    k,d=opencv_camera(c,(240,160));np.testing.assert_allclose(d,expected)
    assert k[0,0]==150 and k[0,2]==119.5 and k[1,2]==79.5


def test_dense_projection_matches_colmap_ray_on_rounded_resize():
    c = {'model':'OPENCV','width':1537,'height':1025,
         'params':np.array([1150.,1120.,800.,492.,.022,-.01,.004,-.003])}
    size = (960,640)
    ray = [.31,-.26,1.]
    # Independently project to the COLMAP pixel lattice, then ask where that
    # center lands under resize's half-pixel inverse mapping.
    x,y,_ = ray
    r2 = x*x+y*y
    radial = 1+.022*r2-.01*r2*r2
    u = 1150*(x*radial+2*.004*x*y-.003*(r2+2*x*x))+800
    v = 1120*(y*radial+.004*(r2+2*y*y)-2*.003*x*y)+492
    expected = [u*size[0]/1537-.5, v*size[1]/1025-.5]
    k,d = opencv_camera(c,size)
    projected,_ = cv2.projectPoints(np.float64([ray]),np.zeros(3),np.zeros(3),k,d)
    np.testing.assert_allclose(projected[0,0],expected,atol=1e-10,rtol=0)
    source_k,_ = opencv_camera(c)
    np.testing.assert_array_equal(source_k[:2,2],[800,492])


def test_geometry_report_uses_camera_rays_and_tracks(tmp_path):
    model,_=text_scene(tmp_path,[(-.15,0,0),(0,0,0),(.15,0,0)])
    quality=geometric_quality(read_text_reconstruction(model))
    assert quality['reliable_points']==80 and quality['positive_depth_points']==80
    assert quality['triangulation_angle_deg_p10_p50_p90'][0]>1.5
    assert quality['observations_per_registered_image_p10_p50_p90']==[80,80,80]


def test_multiple_features_from_one_camera_are_not_independent_views(tmp_path):
    model,_=text_scene(tmp_path,[(-.15,0,0),(0,0,0),(.15,0,0)])
    (model/'points3D.txt').write_text('1 0 0 3 120 130 140 .1 1 0 1 1 2 0\n')
    quality=geometric_quality(read_text_reconstruction(model))
    assert quality['repeated_image_observations']==1 and quality['reliable_points']==0


def test_depth_agreement_outside_observed_geometry_cannot_create_background_plane(tmp_path):
    model,_=text_scene(tmp_path,[(-.15,0,0),(0,0,0),(.15,0,0)])
    index=sparse_support_index(read_text_reconstruction(model))
    world=np.array([[-.7,-.6,3.],[.7,.6,3.],[0,0,30.],[10.,0.,3.]])
    np.testing.assert_array_equal(within_sparse_support(world,index),[True,True,False,False])


def test_dense_parameters_are_frozen_in_the_preparation_receipt(tmp_path):
    from photorecipelab.operations import run_workflow
    from photorecipelab.parameters import validate_parameters
    paths=[]
    for index in range(12):
        path=tmp_path/f'{index}.png';cv2.imwrite(str(path),np.full((48,64,3),100,dtype=np.uint8));paths.append(path)
    result=run_workflow('colmap3d',paths,tmp_path/'preview',max_edge=800,
                        parameters={'colmap_stage':'preview','colmap_dense':'on','colmap_dense_edge':640})
    data=json.loads((tmp_path/'preview/reconstruction_preparation.json').read_text())
    assert data['options']['dense'] is True and data['options']['dense_max_edge']==640
    assert 'reconstruction_preparation' in result
    with pytest.raises(Exception,match='范围内'):validate_parameters('colmap3d',{'colmap_dense_edge':2000})


def test_intrinsic_diagnostics_measure_focal_drift_without_overriding_it(tmp_path):
    import sqlite3
    from photorecipelab.reconstruction_model import intrinsic_diagnostics
    model,_=text_scene(tmp_path,[(-.15,0,0),(0,0,0),(.15,0,0)])
    database=tmp_path/'database.db'
    with sqlite3.connect(database) as connection:
        connection.execute('CREATE TABLE cameras(camera_id INTEGER, params BLOB, prior_focal_length INTEGER)')
        connection.execute('INSERT INTO cameras VALUES(?,?,?)',(1,np.array([180.,180.,240.,160.],dtype='<f8').tobytes(),1))
    geometry=read_text_reconstruction(model)
    report=intrinsic_diagnostics(geometry,database)
    assert report['large_focal_change_cameras']==1
    assert report['cameras'][0]['solved_to_imported_focal_ratio']==pytest.approx(300/180)
    assert geometry['cameras'][1]['params'][0]==300


@pytest.mark.parametrize('line',[
    '1 nan 0 3 10 20 30 .1 1 0 2 0',
    '1 0 0 3 10 20 300 .1 1 0 2 0',
    '1 0 0 3 10 20 30 -1 1 0 2 0',
    '1 0 0 3 10 20 30 .1 1 0 1 0',
    '1 0 0 3 10 20 30 .1 1 0 99 0',
    '1 0 0 3 10 20 30 .1 1 0 2'])
def test_invalid_model_points_cannot_be_counted_as_geometry(tmp_path,line):
    model,_=text_scene(tmp_path,[(-.15,0,0),(0,0,0),(.15,0,0)])
    (model/'points3D.txt').write_text(line+'\n')
    with pytest.raises(ValueError,match='轨迹无效'):read_text_reconstruction(model)
