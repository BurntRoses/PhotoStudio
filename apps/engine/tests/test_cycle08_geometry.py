"""Cycle 08: real orbit sequence and COLMAP contract tests (no fake 3D success)."""
from __future__ import annotations
import json
import struct
import zipfile
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from photorecipelab.geometry_quality import (
    natural_key, orbit_sequence_report, binary_model_counts, select_sparse_model,
    summarize_colmap_text,
)
from photorecipelab.geometry_viewers import write_turntable_viewer
from photorecipelab.operations import run_workflow, WorkflowError
from photorecipelab.parameters import validate_parameters


def save(path, image):
    assert cv2.imwrite(str(path),image)
    return path


def synthetic_orbit(tmp_path, n=12, *, gap=False):
    # Circular offset and radial texture. Background stays constant;
    # a rotating-asymmetric off-center shape supplies a changing foreground.
    yy,xx=np.indices((200,220));rng=np.random.default_rng(89)
    base=np.full((200,220,3), 28,np.uint8)
    base[:,:,1]=37
    files=[]
    for i in range(n):
        theta=2*np.pi*i/n
        if gap and i>=n//2:theta+=.6
        frame=base.copy()
        x=int(108+37*np.cos(theta));y=int(98+32*np.sin(theta))
        cv2.circle(frame,(x,y),18,(35,210,145),-1)
        cv2.rectangle(frame,(x-7,y-4),(x+6,y+8),(130,55,230),-1)
        cv2.line(frame,(30,160),(200,160),(40,40,46),2)
        # Some fine foreground detail, stable frame-to-frame.
        noise=rng.integers(0,10,(200,220,1),np.uint8)
        frame=np.uint8(np.clip(frame.astype(np.int16)+noise.astype(np.int16),0,255))
        files.append(save(tmp_path/f'capture_{i+1}.png',frame))
    return files


def test_natural_sort_and_quality_warning(tmp_path):
    assert [p.name for p in sorted(map(Path,['img10.jpg','img2.jpg','img1.jpg']),key=natural_key)]==['img1.jpg','img2.jpg','img10.jpg']
    images=[np.full((100,120,3),65,np.uint8) for i in range(5)]
    report=orbit_sequence_report(images,list('abcde'))
    assert report['possible_duplicate_positions']==[1,2,3,4]
    assert any('变化很小' in w for w in report['warnings'])
    with pytest.raises(ValueError):orbit_sequence_report(images,list('abcd'))


def test_spinning_workflow_viewer_and_provenance(tmp_path):
    inputs=synthetic_orbit(tmp_path,n=12)
    data=run_workflow('spin360',inputs[::-1],tmp_path/'out',max_edge=400,
                      parameters={'spin_order':'natural','spin_speed':15,'spin_reverse':'on'})
    outputs=set(data['outputs'])
    assert {'viewer.html','turntable_contact_sheet.jpg','turntable_report.json','complete_result.zip'}<=outputs
    report=json.loads((tmp_path/'out'/'turntable_report.json').read_text(encoding='utf8'))
    assert report['original_filenames'][1]=='capture_2.png'
    assert report['original_filenames'][-1]=='capture_12.png'
    assert len(report['adjacent_visual_distance'])==11
    assert report['image_sizes'][0]==[220,200]
    viewer=(tmp_path/'out'/'viewer.html').read_text(encoding='utf8')
    assert 'PhotoStudio · 360° 序列' in viewer
    for tag in ('pointermove','keydown','visibilitychange','prefers-reduced-motion','scrub','aria-label'):
        assert tag in viewer
    with zipfile.ZipFile(tmp_path/'out'/'complete_result.zip') as z:
        assert 'frames/0011.png' in z.namelist()
        assert 'turntable_report.json' in z.namelist()
        assert 'viewer.html' in z.namelist()


def test_spin_order_import_and_missing_capture_hint(tmp_path):
    imgs=synthetic_orbit(tmp_path,n=12)
    data=run_workflow('spin360',[imgs[0],imgs[3],imgs[1],*imgs[4:],imgs[2]],tmp_path/'out',
                      parameters={'spin_order':'import','duplicate_threshold':.01})
    report=json.loads((tmp_path/'out'/'turntable_report.json').read_text(encoding='utf8'))
    assert report['original_filenames'][1]==imgs[3].name
    assert 'coverage_claim' in report
    assert len(data['warnings'])>0


def test_viewer_rejects_hostile_paths(tmp_path):
    with pytest.raises(ValueError):
        write_turntable_viewer(tmp_path/'viewer.html',['frames/0000.jpg','frames/../../evil.jpg'])
    with pytest.raises(ValueError):
        write_turntable_viewer(tmp_path/'viewer.html',['frames/0000.jpg'],speed=100)


def make_colmap_model(dir,images=5,points=42):
    dir.mkdir(parents=True)
    (dir/'images.bin').write_bytes(struct.pack('<Q',images))
    (dir/'points3D.bin').write_bytes(struct.pack('<Q',points))
    (dir/'cameras.bin').write_bytes(struct.pack('<Q',1))
    return dir


def test_colmap_model_selection_not_first(tmp_path):
    a=make_colmap_model(tmp_path/'sparse'/'0',3,300)
    b=make_colmap_model(tmp_path/'sparse'/'1',9,100)
    selected,report=select_sparse_model([a,b])
    assert selected==b
    assert report['registered_images']==9
    assert binary_model_counts(a)==(3,300)


def test_colmap_txt_stats_and_corruption(tmp_path):
    model=tmp_path/'converted';model.mkdir()
    lines=['# Registered images', '1 1 0 0 0 0 0 0 1 0001.jpg', '10 10 5',
           '2 1 0 0 0 0 0 0 1 0002.jpg', '13 23 -1']
    (model/'images.txt').write_text('\n'.join(lines))
    (model/'points3D.txt').write_text('# sparse cloud\n1 .1 .2 .3 255 20 30 1.2 1 0 2 1\n2 .2 .3 .4 12 100 80 2.4 1 0 2 1\n')
    d=summarize_colmap_text(model,5)
    assert d['registered_images']==2 and d['registration_fraction']==.4
    assert d['sparse_points']==2 and d['median_reprojection_error_px']==1.8
    assert 'dense point cloud' in d['not_generated']
    (model/'images.txt').write_text('1 0 0 0 0 0 0 0 1 x.jpg')
    with pytest.raises(ValueError,match='不完整'):summarize_colmap_text(model,5)


@pytest.mark.parametrize('point_count',[0,150])
def test_colmap_full_integration_with_fake_executable(tmp_path,monkeypatch,point_count):
    """Mock external binary *only*: test COLMAP IO and model selection.

    This does NOT verify that real COLMAP reconstruction succeeds.
    """
    import photorecipelab.operations as ops
    monkeypatch.setattr(ops.shutil,'which',lambda binary:'/fake/colmap' if binary=='colmap' else None)
    paths=synthetic_orbit(tmp_path,n=12)
    commands=[]
    def fake_run(command, **kwargs):
        commands.append(command)
        if '-h' in command:return SimpleNamespace(returncode=0, stdout='',stderr='--FeatureExtraction.use_gpu --FeatureMatching.use_gpu --FeatureExtraction.num_threads --FeatureMatching.num_threads')
        if 'mapper' in command:
            sparse=Path(command[command.index('--output_path')+1])
            make_colmap_model(sparse/'0',3,150)
            make_colmap_model(sparse/'1',10,500)
        if 'model_converter' in command:
            output=Path(command[command.index('--output_path')+1])
            fmt=command[command.index('--output_type')+1]
            if fmt=='PLY': output.write_bytes(b'ply\nformat ascii 1.0\nelement vertex 1\nend_header\n0 0 0\n')
            else:
                output.mkdir(exist_ok=True)
                lines=[]
                for i in range(10):
                    lines.extend([f'{i+1} 1 0 0 0 {-i*.01} 0 0 1 image_{i:04d}.png','0 0 -1'])
                (output/'images.txt').write_text('\n'.join(lines))
                (output/'cameras.txt').write_text('#\n1 SIMPLE_PINHOLE 200 200 160 100 100\n')
                points=[f'{i+1} {i/100:.4f} .1 .2 255 80 80 0.6 1 1 2 2' for i in range(point_count)]
                (output/'points3D.txt').write_text('\n'.join(points))
        return SimpleNamespace(returncode=0,stdout='')
    monkeypatch.setattr(ops.subprocess,'run',fake_run)
    monkeypatch.setattr(ops,'run_process',fake_run)
    if point_count==0:
        with pytest.raises(WorkflowError,match='有效三维点'):
            run_workflow('colmap3d',paths,tmp_path/'out',max_edge=450,
                parameters={'matcher':'sequential','minimum_registration':.75,'colmap_image_edge':1600})
        assert not (tmp_path/'out/manifest.json').exists()
        return
    data=run_workflow('colmap3d',paths,tmp_path/'out',max_edge=450,
        parameters={'matcher':'sequential','minimum_registration':.75,'colmap_image_edge':1600})
    report=json.loads((tmp_path/'out'/'reconstruction_report.json').read_text(encoding='utf8'))
    assert report['registration_fraction']==pytest.approx(10/12,abs=1e-4)
    assert report['selected_sparse_model']['chosen_model']=='1'
    assert report['sparse_points']==150
    assert report['not_generated']==['dense point cloud','mesh','textures','3d gaussian splatting']
    assert any('sequential_matcher' in cmd for cmd in commands)
    feature=next(cmd for cmd in commands if 'feature_extractor' in cmd and '-h' not in cmd)
    assert feature[feature.index('--FeatureExtraction.use_gpu')+1]=='0'
    match=next(cmd for cmd in commands if 'sequential_matcher' in cmd and '-h' not in cmd)
    assert match[match.index('--FeatureMatching.use_gpu')+1]=='0'
    assert 1<=report['feature_thread_limit']<=4 and 1<=report['matching_thread_limit']<=4
    assert sum('feature_extractor' in cmd and '-h' in cmd for cmd in commands)==1
    assert 'viewer_3d.html' in data['outputs']
    with zipfile.ZipFile(tmp_path/'out'/'complete_result.zip') as z:
        assert 'reconstruction_report.json' in z.namelist()
        assert 'sparse_model_text.zip' in z.namelist()


def test_colmap_rejects_low_registration(tmp_path,monkeypatch):
    import photorecipelab.operations as ops
    monkeypatch.setattr(ops.shutil,'which',lambda _:'/fake/colmap')
    def fake_run(command,**kwargs):
        if '-h' in command:return SimpleNamespace(returncode=0,stdout='--SiftExtraction.use_gpu --SiftMatching.use_gpu')
        if 'mapper' in command:
            sparse=Path(command[command.index('--output_path')+1]);make_colmap_model(sparse/'0',2,22)
        return SimpleNamespace(returncode=0,stdout='')
    monkeypatch.setattr(ops.subprocess,'run',fake_run)
    monkeypatch.setattr(ops,'run_process',fake_run)
    paths=synthetic_orbit(tmp_path,n=12)
    with pytest.raises(WorkflowError,match='未达到最低注册率'):
        run_workflow('colmap3d',paths,tmp_path/'out',max_edge=450)


def test_invalid_geometry_params():
    for method,data in [('spin360',{'spin_speed':100}),('spin360',{'spin_order':'random'}),
                        ('spin360',{'duplicate_threshold':.1}),('colmap3d',{'minimum_registration':.05}),
                        ('colmap3d',{'colmap_image_edge':500})]:
        with pytest.raises(WorkflowError):validate_parameters(method,data)


def test_colmap_txt_empty_observation_row_is_valid(tmp_path):
    model=tmp_path/'empty_observation';model.mkdir()
    (model/'images.txt').write_text('# header\n1 1 0 0 0 0 0 0 1 first.jpg\n\n2 1 0 0 0 0 0 0 1 second.jpg\n\n')
    (model/'points3D.txt').write_text('# header\n')
    assert summarize_colmap_text(model,2)['registered_images']==2


def test_intrinsics_default_safe_without_exif(tmp_path):
    from photorecipelab.geometry_quality import infer_shared_intrinsics
    files=synthetic_orbit(tmp_path,n=4)
    shared,stats=infer_shared_intrinsics(files,'auto')
    assert shared is False and stats['complete_exif'] is False
    assert infer_shared_intrinsics(files,'shared')[0] is True
    assert infer_shared_intrinsics(files,'independent')[0] is False
    with pytest.raises(ValueError):infer_shared_intrinsics(files,'bad')
