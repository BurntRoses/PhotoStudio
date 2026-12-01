"""Actual YUV encoding and frozen timeline/crop confirmation regressions."""
import importlib
import json
import subprocess
import time
import weakref
from types import SimpleNamespace

import cv2
import imageio_ffmpeg
import numpy as np
import pytest
from fastapi.testclient import TestClient

from photorecipelab.image_io import imread,imwrite
from photorecipelab.operations import run_workflow,WorkflowError
from photorecipelab.task_control import task_context,WorkflowCancelled
from photorecipelab.temporal_exposure import correct_exposure
from photorecipelab.temporal_quality import encode_sequence
from photorecipelab.video_colour import inspect_first_frame
from photorecipelab.video_review import CORE,diagnostic_files,export_confirmed


def test_encoded_yuv_pixels_match_independent_601_matrix_and_limited_range(tmp_path):
    colours=np.uint8([[0,0,0],[255,255,255],[255,0,0],[0,255,0],[0,0,255],[30,90,180],[180,60,20],[128,128,128]])
    rgb=np.zeros((128,256,3),np.uint8)
    for i,c in enumerate(colours):rgb[(i//4)*64:(i//4+1)*64,(i%4)*64:(i%4+1)*64]=c
    path=tmp_path/'色块.png';imwrite(path,rgb[...,::-1]);dest=tmp_path/'颜色.mp4'
    meta=encode_sequence([path,path],dest,read_image=lambda p,_:imread(p),max_edge=0,fps=12)
    assert meta['verified_first_frame_colour']=={'range':'tv','matrix':'smpte170m','primaries':'bt709','transfer':'iec61966-2-1'}
    raw=subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(),'-v','error','-i',str(dest),'-frames:v','1',
        '-pix_fmt','yuv420p','-f','rawvideo','-'],capture_output=True,check=True).stdout
    data=np.frombuffer(raw,np.uint8);y=data[:32768].reshape(128,256);u=data[32768:40960].reshape(64,128);v=data[40960:].reshape(64,128)
    for i,c in enumerate(colours.astype(float)/255):
        yy=float(np.dot(c,[.299,.587,.114]));expected=[16+219*yy,128+224*(c[2]-yy)/(2*(1-.114)),128+224*(c[0]-yy)/(2*(1-.299))]
        row,col=(i//4)*64+32,(i%4)*64+32
        np.testing.assert_allclose([y[row,col],u[row//2,col//2],v[row//2,col//2]],expected,atol=2)


@pytest.fixture(params=['timelapse','deflicker'])
def preview(tmp_path,request):
    paths=[];rng=np.random.default_rng(11)
    texture=rng.integers(20,150,(67,99,3),dtype=np.uint8)
    for i in range(6):
        path=tmp_path/f'帧{i}.png';imwrite(path,np.uint8(np.clip(texture.astype(int)+i*4+(12 if i%2 else 0),0,255)));paths.append(path)
    method=request.param;folder=tmp_path/'预览'
    data=run_workflow(method,paths,folder,0,auto_align=False,parameters={method+'_stage':'preview'})
    assert data['video_preparation']['frame_count']==6
    assert not (folder/f'{method}.mp4').exists()
    records=json.loads((folder/'video_review.json').read_text(encoding='utf8'))['frames']
    correction=[r['correction_ev'] or 0. for r in records]
    for i,path in enumerate(paths):
        expected=correct_exposure(imread(path),correction[i],colour_space='linear')[:66,:98]
        np.testing.assert_array_equal(imread(folder/f'video_frames/{i:04d}.png'),expected)
    return method,paths,folder,data


def test_confirm_uses_only_frozen_corrected_pixels_in_selected_order(preview,tmp_path,monkeypatch):
    method,paths,folder,data=preview
    for path in paths:path.unlink()
    def forbidden(*a,**k):pytest.fail('must not read originals, repeat geometry, measurement or compensation')
    for module,name in [('operations','read_image'),('operations','_load_all'),('temporal_exposure','correct_exposure'),('temporal_exposure','measure_luminance')]:
        monkeypatch.setattr('photorecipelab.'+module+'.'+name,forbidden)
    import imageio.v2 as imageio
    original=imageio.get_writer;captured=[]
    def writer(*args,**kwargs):
        actual=original(*args,**kwargs);append=actual.append_data
        def record(image):captured.append(image.copy());return append(image)
        actual.append_data=record;return actual
    monkeypatch.setattr(imageio,'get_writer',writer)
    out=export_confirmed(folder,data['video_preparation'],tmp_path/'确认','parent',fps=3,keep_frames=[5,2,0],rect=[3,5,64,48])
    for image,index in zip(captured,[5,2,0]):np.testing.assert_array_equal(image,imread(folder/f'video_frames/{index:04d}.png')[5:53,3:67,::-1])
    report=out['video_confirmation'];assert report['encoding']['size']==[64,48] and report['encoding']['duration_seconds']==1.
    assert report['selected_preview_indices']==[5,2,0] and not report['correction_recomputed']
    assert report['frames'][5]['filename']==paths[5].name


@pytest.mark.parametrize('options',[{'keep_frames':[0,0]},{'keep_frames':[0,6]},{'keep_frames':[True,2]},
    {'fps':1.5},{'rect':[0,0,31,32]},{'rect':[0,0,100,32]},{'rect':[0.,0,32,32]}])
def test_invalid_frame_timing_and_crop_rejected(preview,tmp_path,options):
    _,_,folder,data=preview
    with pytest.raises(ValueError):export_confirmed(folder,data['video_preparation'],tmp_path/'bad','parent',**options)
    assert not (tmp_path/'bad').exists()


@pytest.mark.parametrize('name',['video_frames/0000.png','video_contact_sheet.jpg','video_review.json','sequence_timeline.csv'])
def test_changed_working_pixels_or_diagnostics_rejected(preview,tmp_path,name):
    _,_,folder,data=preview;(folder/name).write_bytes(b'changed')
    with pytest.raises(ValueError,match='已改变'):export_confirmed(folder,data['video_preparation'],tmp_path/'bad','parent')


def wait(client,job):
    for _ in range(500):
        data=client.get('/api/jobs/'+job).json()
        if data['status'] in {'finished','failed','cancelled'}:return data
        time.sleep(.01)
    pytest.fail('video queue timed out')


def test_api_restart_retry_origin_and_strict_options(preview,tmp_path,monkeypatch):
    method,_,folder,data=preview;api=importlib.import_module('photorecipelab.app')
    monkeypatch.setattr(api,'OUTPUTS',tmp_path);monkeypatch.setattr(api,'JOBS',{});monkeypatch.setattr(api,'FUTURES',{})
    parent='e'*16;folder.rename(tmp_path/parent);data['preparation']={'crop_rect':[2,2,99,67],'source_files':['a.jpg','b.jpg']}
    (tmp_path/parent/'job.json').write_text(json.dumps({'id':parent,'method':method,'status':'finished','result':data}),encoding='utf8')
    client=TestClient(api.app);url=f'/api/jobs/{parent}/video-export'
    assert client.post(url,json={},headers={'Origin':'https://elsewhere.example'}).status_code==403
    assert client.post(url,json={'fps':True}).status_code==422
    assert client.post(url,json={'rect':[0,0,31,32]}).status_code==409
    response=client.post(url,json={'fps':2,'keep_frames':[4,1],'rect':[0,0,64,48]});assert response.status_code==200,response.text
    child=response.json()['job_id'];done=wait(client,child);assert done['status']=='finished',done
    assert done['result']['video_confirmation']['preparation']==data['preparation']
    api.JOBS.clear();response=client.post('/api/jobs/'+child+'/retry');assert response.status_code==200,response.text
    assert wait(client,response.json()['job_id'])['status']=='finished'
    # Empty confirmation uses all frozen frames and the original fps after restart.
    response=client.post(url,json={});assert response.status_code==200,response.text
    assert wait(client,response.json()['job_id'])['result']['video_confirmation']['selected_preview_indices']==list(range(6))
    for future in list(api.FUTURES.values()):future.result(timeout=10)


def test_queue_worker_rechecks_pixels_before_publishing(preview,tmp_path,monkeypatch):
    method,_,folder,data=preview;api=importlib.import_module('photorecipelab.app')
    monkeypatch.setattr(api,'OUTPUTS',tmp_path);monkeypatch.setattr(api,'JOBS',{});monkeypatch.setattr(api,'FUTURES',{})
    parent='e'*16;folder.rename(tmp_path/parent)
    (tmp_path/parent/'job.json').write_text(json.dumps({'id':parent,'method':method,'status':'finished','result':data}),encoding='utf8')
    (tmp_path/parent/'video_frames/0005.png').write_bytes(b'changed')
    client=TestClient(api.app);response=client.post(f'/api/jobs/{parent}/video-export',json={'keep_frames':[0,1]})
    assert response.status_code==200;child=response.json()['job_id'];done=wait(client,child)
    assert done['status']=='failed' and '已改变' in done['error']
    assert not (tmp_path/child/f'{method}.mp4').exists()


def test_low_disk_space_rejects_before_freezing(tmp_path,monkeypatch):
    monkeypatch.setattr('photorecipelab.video_review.shutil.disk_usage',lambda p:SimpleNamespace(free=1))
    path=tmp_path/'source.png';imwrite(path,np.full((64,96,3),80,np.uint8))
    with pytest.raises(WorkflowError,match='磁盘空间不足'):
        run_workflow('timelapse',[path,path],tmp_path/'out',0,parameters={'timelapse_stage':'preview'})
    assert not (tmp_path/'out/video_frames').exists()


def test_freezing_cancellation_does_not_publish_receipt(tmp_path):
    path=tmp_path/'source.png';imwrite(path,np.full((64,96,3),80,np.uint8))
    def stop(message):
        if message and message.startswith('冻结视频工作帧 2/'):raise WorkflowCancelled()
    with task_context(stop),pytest.raises(WorkflowCancelled):
        run_workflow('timelapse',[path,path,path],tmp_path/'out',0,parameters={'timelapse_stage':'preview'})
    assert not (tmp_path/'out/manifest.json').exists()


def test_colour_verification_failure_removes_partial_and_final_video(tmp_path,monkeypatch):
    path=tmp_path/'source.png';imwrite(path,np.full((64,96,3),80,np.uint8))
    def reject(path):raise ValueError('unexpected actual colour')
    monkeypatch.setattr('photorecipelab.video_colour.inspect_first_frame',reject)
    with pytest.raises(ValueError,match='actual colour'):
        encode_sequence([path,path],tmp_path/'bad.mp4',read_image=lambda p,_:imread(p),max_edge=0,fps=12)
    assert not (tmp_path/'bad.mp4').exists() and not (tmp_path/'bad.part.mp4').exists()


def test_fixed_camera_preparation_streams_past_old_120_frame_limit(tmp_path,monkeypatch):
    api=importlib.import_module('photorecipelab.app');ops=importlib.import_module('photorecipelab.operations')
    monkeypatch.setattr(api,'OUTPUTS',tmp_path);monkeypatch.setattr(api,'JOBS',{});monkeypatch.setattr(api,'FUTURES',{})
    monkeypatch.setattr(api,'SETS',{})
    path=tmp_path/'原片.png';imwrite(path,np.full((64,96,3),80,np.uint8));batch='b'*16
    api.SETS[batch]={'paths':[path]*121,'kind':'upload'}
    original=ops.read_image;alive=[]
    def read(*args,**kwargs):
        assert not any(ref() is not None for ref in alive),'retained a previously decoded sequence frame'
        image=original(*args,**kwargs);alive.append(weakref.ref(image));return image
    monkeypatch.setattr(ops,'read_image',read)
    monkeypatch.setattr(ops,'_enforce_burst_memory_budget',lambda paths,*a,**kw:len(paths)==1 or pytest.fail('must budget individual frames'))
    client=TestClient(api.app)
    assert client.post('/api/reviews',json={'batch_id':batch,'method':'timelapse','algorithm':'auto'}).status_code==400
    response=client.post('/api/reviews',json={'batch_id':batch,'method':'timelapse','algorithm':'none','max_edge':0})
    assert response.status_code==200,response.text
    job=response.json()['job_id'];state=wait(client,job);assert state['status']=='finished',state
    geometry=state['result']['geometry'];assert geometry['frame_loading']=='disk-sequential'
    assert geometry['proposed_crop_rect']==[0,0,96,64]
    np.testing.assert_array_equal(imread(tmp_path/job/'aligned/0120.png'),imread(path))


def test_video_worker_cancellation_cleans_encoded_products(preview,tmp_path,monkeypatch):
    method,_,folder,data=preview;api=importlib.import_module('photorecipelab.app')
    parent='d'*16;child='c'*16;folder.rename(tmp_path/parent);(tmp_path/child).mkdir()
    monkeypatch.setattr(api,'OUTPUTS',tmp_path);monkeypatch.setattr(api,'FUTURES',{})
    monkeypatch.setattr(api,'JOBS',{parent:{'id':parent,'method':method,'status':'finished','result':data},
        child:{'id':child,'method':'video_confirm','status':'queued'}})
    original=api._job_checkpoint
    def stop(job,message=None):
        if message and message.startswith('编码序列 2/'):api.JOBS[job]['cancel_requested']=True
        return original(job,message)
    monkeypatch.setattr(api,'_job_checkpoint',stop)
    api._execute_video_export(child,parent,data['video_preparation'],{'fps':None,'keep_frames':None,'rect':None})
    assert api.JOBS[child]['status']=='cancelled'
    assert not any(p.suffix=='.mp4' or p.name=='manifest.json' for p in (tmp_path/child).iterdir())
