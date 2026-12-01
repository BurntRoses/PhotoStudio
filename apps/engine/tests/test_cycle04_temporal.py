"""Cycle 04 focused real execution and quality boundaries."""
from __future__ import annotations
import json
import subprocess
from pathlib import Path

import cv2
import numpy as np
import pytest
from PIL import Image
from photorecipelab.operations import WorkflowError, run_workflow
from photorecipelab.temporal_quality import (order_sequence, slice_sequence,
    deflicker_curve, encode_sequence, _match_frame)


def write(path, arr):
    assert cv2.imwrite(str(path), arr)
    return path


def make_set(tmp_path, values, width=160, height=96):
    return [write(tmp_path/f'{i:04d}.png', np.full((height,width,3), val, np.uint8))
            for i,val in enumerate(values)]


def test_order_import_keeps_call_order_and_natural_sorts(tmp_path):
    paths=[tmp_path/n for n in ['2_10.jpg','0_2.jpg','1_1.jpg']]
    assert order_sequence(paths,'import')[0] == paths
    natural, report=order_sequence(paths,'natural')
    assert natural == [paths[2],paths[1],paths[0]]
    assert report['missing_exif_count']==3


def test_missing_exif_rejected_instead_of_nondeterministic_sort(tmp_path):
    imgs=make_set(tmp_path,[10,20])
    with pytest.raises(ValueError,match='EXIF'):
        order_sequence(imgs,'exif')


def test_exif_sort_and_stable_duplicate_timestamp(tmp_path):
    items=[]
    for i,date in enumerate(['2026:10:02 09:30:00','2026:10:01 09:30:00','2026:10:01 09:30:00']):
        p=tmp_path/f'{i:02}.jpg'
        exif=Image.Exif();exif[36867]=date
        Image.new('RGB',(64,64),(i*55,10,5)).save(p,exif=exif)
        items.append(p)
    ordered,report=order_sequence(items,'exif')
    assert ordered==[items[1],items[2],items[0]]
    assert report['duplicate_capture_times']==1


def test_same_exif_instant_with_different_precision_keeps_import_order(tmp_path):
    paths=[]
    for i,fraction in enumerate(['100','100000001','1','0',None,'02']):
        p=tmp_path/f'{i}.jpg'
        tags={36867:'2026:10:01 09:30:00'}
        if fraction is not None:tags[37521]=fraction
        exif=Image.Exif();exif[34665]=tags
        Image.new('RGB',(64,64),(i*30,10,5)).save(p,exif=exif)
        paths.append(p)
    ordered,report=order_sequence(paths,'exif')
    assert ordered==[paths[i] for i in [3,4,5,0,2,1]]
    assert report['duplicate_capture_times']==2 and report['timestamps'][3].endswith('.100')


def test_slice_orientation_and_exact_old_boundaries():
    frames=[np.full((60,120,3),x,np.uint8) for x in (0,100,200)]
    out,idx,report=slice_sequence(frames)
    assert (out[30,:,0][[10,60,110]] == np.array([0,100,200])).all()
    assert idx.shape==(60,120) and report['boundaries']==[0,40,80,120]
    out,idx,report=slice_sequence(frames,direction='horizontal')
    assert (out[:,55,0][[5,30,55]] == np.array([0,100,200])).all()


def test_slice_feather_softens_both_sides_symmetrically():
    frames=[np.full((64,128,3),v,np.uint8) for v in (0,240)]
    hard,_,_=slice_sequence(frames,feather=0)
    soft,_,meta=slice_sequence(frames,feather=.4)
    assert hard[20,63,0]==0 and hard[20,64,0]==240
    assert 0 < soft[20,63,0] < 240
    assert soft[20,61,0] < soft[20,64,0] < soft[20,69,0]
    assert meta['seam_feather_pixels']>0


def test_slice_reject_too_many_frames_for_width():
    frame=np.full((16,16,3),33,np.uint8)
    with pytest.raises(ValueError,match='切片'):
        slice_sequence([frame]*17)


def test_video_odd_dimensions_even_encoded_and_duration(tmp_path):
    paths=make_set(tmp_path,[23,45,78,91],width=161,height=97)
    report=run_workflow('timelapse',paths,tmp_path/'result',fps=2,parameters={'sequence_order':'import'})
    meta=json.loads((tmp_path/'result'/'timelapse_report.json').read_text(encoding='utf8'))
    assert report['outputs'][0]=='timelapse.mp4'
    assert meta['size']==[160,96] and meta['duration_seconds']==2.0
    cap=cv2.VideoCapture(str(tmp_path/'result'/'timelapse.mp4'))
    assert int(cap.get(cv2.CAP_PROP_FRAME_COUNT))==4
    ok,frame=cap.read();assert ok and frame.shape[:2]==(96,160)
    cap.release()


def test_timelapse_no_batch_loader(tmp_path,monkeypatch):
    import photorecipelab.operations as ops
    monkeypatch.setattr(ops,'_load_all',lambda *a,**k: (_ for _ in ()).throw(AssertionError('full decode not allowed')))
    paths=make_set(tmp_path,list(range(20,28)))
    run_workflow('timelapse',paths,tmp_path/'video')
    assert (tmp_path/'video'/'timelapse.mp4').is_file()


def test_video_invalid_shape_cleans_partial_video(tmp_path):
    paths=[write(tmp_path/'a.png',np.full((48,64,3),55,np.uint8)),
           write(tmp_path/'b.png',np.full((48,120,3),77,np.uint8))]
    with pytest.raises(ValueError,match='长宽比'):
        encode_sequence(paths,tmp_path/'broken.mp4',read_image=lambda p,_:cv2.imread(str(p)),max_edge=400,fps=24)
    assert not (tmp_path/'broken.part.mp4').exists()
    assert not (tmp_path/'broken.mp4').exists()


def test_video_negative_or_unreasonable_fps_rejected(tmp_path):
    paths=make_set(tmp_path,[10,20])
    with pytest.raises(ValueError,match='帧率'):
        encode_sequence(paths,tmp_path/'bad.mp4',read_image=lambda p,_:cv2.imread(str(p)),max_edge=400,fps=0)


def test_deflicker_log_curve_reduces_short_flicker_and_preserves_long_sunset():
    n=41
    # Natural long-term 1.5-stop sunset trend + periodic exposure bounce.
    trend=np.linspace(7.0,5.5,n)
    bounces=np.array([.24 if i%2 else -.24 for i in range(n)])
    measured=trend+bounces
    ev,report=deflicker_curve(measured,strength=1.,window=9,max_ev=.5)
    corrected=measured+ev
    assert abs(np.polyfit(corrected,np.arange(n),1)[0])>0
    assert np.abs(corrected-trend).mean() < .6*np.abs(measured-trend).mean()
    assert corrected[0]>corrected[-1]+1.1  # natural darkening retained
    assert report['after_median_abs_temporal_second_difference'] < report['before_median_abs_temporal_second_difference']


def test_deflicker_zero_strength_no_change_and_ev_clamp():
    values=np.array([6,6,6,4.0,6,6,6,6,6],float)
    zero,report=deflicker_curve(values,strength=0)
    assert np.all(zero==0)
    ev,report=deflicker_curve(values,strength=1.,max_ev=.4)
    assert abs(ev[3]-.4)<1e-6 and np.abs(ev).max()<=.4


def test_deflicker_bad_window_rejected():
    with pytest.raises(ValueError,match='平滑'):
        deflicker_curve([6,7,7,6,6],window=6)


def test_deflicker_end_to_end_and_no_batch_loader(tmp_path,monkeypatch):
    import photorecipelab.operations as ops
    monkeypatch.setattr(ops,'_load_all',lambda *a,**k: (_ for _ in ()).throw(AssertionError('full decode not allowed')))
    vals=[70,78,65,86,67,91,72,84,78]
    paths=make_set(tmp_path,vals)
    result=run_workflow('deflicker',paths,tmp_path/'df',fps=6,parameters={
        'strength':1.,'smoothing_window':5.,'max_correction_ev':.4})
    assert {'deflicker.mp4','deflicker_report.json','luminance_curve.png','sequence_timeline.csv'}<=set(result['outputs'])
    report=json.loads((tmp_path/'df'/'deflicker_report.json').read_text(encoding='utf8'))
    assert len(report['correction_ev'])==len(paths)
    assert report['encoding']['frames']==len(paths)
    assert (tmp_path/'df'/'luminance_curve.png').stat().st_size>4000


def test_parameters_surface_in_contract():
    from photorecipelab.parameters import PARAMETERS,validate_parameters
    keys={x['key'] for x in PARAMETERS['timeslice']}
    assert {'direction','feather','sequence_order'}<=keys
    assert {'smoothing_window','max_correction_ev','strength','sequence_order'} <= {x['key'] for x in PARAMETERS['deflicker']}
    with pytest.raises(WorkflowError):
        validate_parameters('timeslice',{'direction':'diagonal'})
    with pytest.raises(WorkflowError):
        validate_parameters('deflicker',{'max_correction_ev':2.})


def test_workflow_import_order_verified(tmp_path):
    path_a=write(tmp_path/'a.png',np.full((60,120,3),150,np.uint8))
    path_b=write(tmp_path/'b.png',np.full((60,120,3),30,np.uint8))
    # The API receives the explicit order. The workflow must not resort by filename.
    run_workflow('timeslice',[path_b,path_a],tmp_path/'out')
    image=cv2.imread(str(tmp_path/'out'/'timeslice.png'))
    assert image[25,10,0]==30 and image[25,100,0]==150


def test_api_schema_and_temporal_default_alignment():
    from fastapi.testclient import TestClient
    from photorecipelab.app import app
    client=TestClient(app)
    schema=client.get('/api/parameters').json()
    assert 'timeslice' in str(schema) and 'smoothing_window' in str(schema)
    catalogue=client.get('/api/catalog').json()
    tl=next(x for x in catalogue if x['id']=='timelapse')
    assert tl['supports_registration'] and not tl['default_registration']


def test_api_job_timelapse_without_manual_autoalign(tmp_path):
    from fastapi.testclient import TestClient
    from photorecipelab.app import app
    import io,time
    client=TestClient(app)
    pictures=[]
    for i in range(4):
        b=io.BytesIO()
        Image.fromarray(np.full((72,96,3),60+i*10,np.uint8)).save(b,format='PNG')
        pictures.append(('files',(f'{i:03}.png',b.getvalue(),'image/png')))
    response=client.post('/api/jobs',files=pictures,data={'method':'timelapse','fps':'12'})
    assert response.status_code==200,response.text
    key=response.json()['job_id']
    for _ in range(300):
        state=client.get('/api/jobs/'+key).json()
        if state['status'] in ('finished','failed'):
            break
        time.sleep(.03)
    assert state['status']=='finished',state
    assert state['result']['auto_align'] is False
    url=next(o['url'] for o in state['result']['outputs'] if o['name']=='timelapse.mp4')
    assert client.get(url).status_code==200
