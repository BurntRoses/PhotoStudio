"""Colour/native detail, frozen views, manual order and shared integer crop."""
import importlib,json,time,zipfile
import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient
from photorecipelab.turntable_quality import describe
from photorecipelab.geometry_quality import orbit_sequence_report
from photorecipelab.turntable_review import CORE,export_confirmed
from photorecipelab.operations import run_workflow,WorkflowError
from photorecipelab.parameters import validate_parameters
from photorecipelab.image_io import imwrite,imread
from photorecipelab.task_control import task_context,WorkflowCancelled


def images():
    rng=np.random.default_rng(71);base=rng.integers(30,210,(72,96,3),dtype=np.uint8)
    return [np.roll(base,i*7,axis=1) for i in range(5)]


def test_isoluminant_coloured_views_are_not_duplicates():
    colours=[(80,80,80),(200,50,93),(20,100,63),(0,100,72)]
    assert [int(cv2.cvtColor(np.uint8([[c]]),cv2.COLOR_BGR2GRAY)[0,0]) for c in colours]==[80]*4
    frames=[np.full((72,96,3),c,np.uint8) for c in colours]
    report=orbit_sequence_report(frames,list('abcd'))
    assert report['possible_duplicate_positions']==[] and min(report['adjacent_visual_distance'])>.025
    assert 'not camera exposure EV' in report['brightness_semantics']


def test_native_detail_survives_thumbnail_averaging_and_no_input_mutation():
    gray=np.tile(np.where(np.arange(1024)%4<2,40,220).astype(np.uint8),(768,1));sharp=cv2.merge([gray,gray,gray])
    blurred=cv2.GaussianBlur(sharp,(0,0),2);before=sharp.copy()
    a=describe(sharp)[2];b=describe(blurred)[2]
    assert a['quality']['sharpness']>b['quality']['sharpness']*100
    assert a['quality']['analysis_size']==[1024,768] and len(a['quality']['samples'])<=64
    np.testing.assert_array_equal(sharp,before)


def test_roi_uses_requested_subject_and_aspect_is_preserved():
    image=np.full((120,240,3),100,np.uint8)
    _,mask,record=describe(image,(0,.25,1,.75))
    assert record['assessment_rect']==[0,30,240,90]
    assert np.count_nonzero(mask)==96*24
    with pytest.raises(WorkflowError):validate_parameters('spin360',{'spin_left':.8,'spin_right':.2})
    with pytest.raises(WorkflowError):validate_parameters('spin360',{'spin_speed':12.5})


@pytest.fixture
def preview(tmp_path):
    paths=[];frames=images()
    for i,image in enumerate(frames):
        path=tmp_path/f'视角{i}.png';assert imwrite(path,image);paths.append(path)
    folder=tmp_path/'预览';data=run_workflow('spin360',paths,folder,0,parameters={'spin_stage':'preview','spin_order':'import'})
    assert 'complete_result.zip' not in data['outputs'] and not data['auto_align'] and not data['auto_crop']
    for i,image in enumerate(frames):np.testing.assert_array_equal(imread(folder/f'frames/{i:04d}.png'),image)
    return paths,folder,data


@pytest.mark.parametrize('rect',[None,[2,3,80,60]])
def test_confirm_freezes_pixels_and_accepts_manual_order(preview,tmp_path,monkeypatch,rect):
    paths,folder,data=preview;before=[imread(folder/f'frames/{i:04d}.png') for i in range(5)]
    for path in paths:path.unlink()
    def forbidden(*a,**kw):raise AssertionError('must not decode originals or re-evaluate native detail')
    monkeypatch.setattr('photorecipelab.operations.read_image',forbidden)
    monkeypatch.setattr('photorecipelab.turntable_quality.describe',forbidden)
    monkeypatch.setattr('photorecipelab.frame_quality.evaluate_frame',forbidden)
    keep=[4,1,3,0];dest=tmp_path/'导出';result=export_confirmed(folder,data['turntable_preparation'],dest,'parent',keep,rect)
    for i,index in enumerate(keep):
        if rect is None:assert (dest/f'frames/{i:04d}.png').read_bytes()==(folder/f'frames/{index:04d}.png').read_bytes()
        else:
            x,y,w,h=rect;np.testing.assert_array_equal(imread(dest/f'frames/{i:04d}.png'),before[index][y:y+h,x:x+w])
    assert result['turntable_confirmation']['selected_preview_indices']==keep
    assert result['turntable_confirmation']['originals_decoded_again'] is False
    with zipfile.ZipFile(dest/'complete_result.zip') as archive:
        assert 'frames/0003.png' in archive.namelist()
        assert archive.read('frames/0000.png')==(dest/'frames/0000.png').read_bytes()


def test_jpeg_is_an_explicit_single_export_encoding(preview,tmp_path):
    _,folder,data=preview
    # Build a separate preview with the selected final format, never mutate
    # a bound receipt to simulate a user choice.
    paths=[]
    for i,image in enumerate(images()):
        path=tmp_path/f'{i}.png';imwrite(path,image);paths.append(path)
    target=tmp_path/'jpeg-preview';result=run_workflow('spin360',paths,target,0,parameters={'spin_stage':'preview','spin_format':'jpeg'})
    dest=tmp_path/'jpeg';out=export_confirmed(target,result['turntable_preparation'],dest,'jpeg-parent')
    assert out['frame_files'][0]=='frames/0000.jpg' and out['turntable_confirmation']['pixels_reencoded']
    assert imread(dest/'frames/0000.jpg').shape==images()[0].shape


def test_exact_working_pixel_duplicates_are_distinct_from_appearance(tmp_path):
    values=images();values[2]=values[0].copy();paths=[]
    for i,image in enumerate(values):
        p=tmp_path/f'{i}.png';imwrite(p,image);paths.append(p)
    run_workflow('spin360',paths,tmp_path/'out',0)
    report=json.loads((tmp_path/'out/turntable_report.json').read_text(encoding='utf8'))
    assert report['exact_working_pixel_groups']==[[0,2]]
    assert len(list((tmp_path/'out/frames').glob('*.png')))==5


@pytest.mark.parametrize('keep,rect',[([0,1,2],None),([0,1,2,2],None),([0,1,2,5],None),
    (None,[0,0,500,20]),(None,[0.5,0,20,20])])
def test_invalid_selection_or_crop(preview,tmp_path,keep,rect):
    _,folder,data=preview
    with pytest.raises(ValueError):export_confirmed(folder,data['turntable_preparation'],tmp_path/'bad','parent',keep,rect)


@pytest.mark.parametrize('name',sorted(CORE|{'frames/0000.png'}))
def test_each_bound_artifact_rejects_changes(preview,tmp_path,name):
    _,folder,data=preview;(folder/name).write_bytes(b'changed')
    with pytest.raises(ValueError,match='已改变'):export_confirmed(folder,data['turntable_preparation'],tmp_path/'bad','parent')


def test_cancel_does_not_publish_review_or_package(tmp_path):
    paths=[]
    for i,image in enumerate(images()):
        p=tmp_path/f'{i}.png';imwrite(p,image);paths.append(p)
    def stop(message):
        if message and message.startswith('检查转台工作帧 2/'):raise WorkflowCancelled()
    dest=tmp_path/'out'
    with task_context(stop),pytest.raises(WorkflowCancelled):run_workflow('spin360',paths,dest,0,parameters={'spin_stage':'preview'})
    assert not (dest/'turntable_review.json').exists() and not (dest/'complete_result.zip').exists()


def wait(client,job):
    for _ in range(300):
        state=client.get('/api/jobs/'+job).json()
        if state['status'] in {'finished','failed','cancelled'}:return state
        time.sleep(.01)
    pytest.fail('timed out')


def test_api_restart_retry_origin_and_selection(preview,tmp_path,monkeypatch):
    _,folder,data=preview;api=importlib.import_module('photorecipelab.app')
    monkeypatch.setattr(api,'OUTPUTS',tmp_path);monkeypatch.setattr(api,'JOBS',{});monkeypatch.setattr(api,'FUTURES',{})
    parent='0123456789abcdef';folder.rename(tmp_path/parent)
    (tmp_path/parent/'job.json').write_text(json.dumps({'id':parent,'method':'spin360','status':'finished','result':data}),encoding='utf8')
    client=TestClient(api.app);url=f'/api/jobs/{parent}/turntable-export'
    assert client.post(url,json={},headers={'Origin':'https://elsewhere.example'}).status_code==403
    assert client.post(url,json={'rect':[0.2,0,20,20]}).status_code==422
    assert client.post(url,json={'keep_frames':[0,1,2,2]}).status_code==409
    r=client.post(url,json={'keep_frames':[4,1,3,0],'rect':[2,3,80,60]});assert r.status_code==200,r.text
    child=r.json()['job_id'];assert wait(client,child)['status']=='finished'
    api.JOBS.clear();r=client.post('/api/jobs/'+child+'/retry');assert r.status_code==200,r.text
    assert wait(client,r.json()['job_id'])['status']=='finished'
    (tmp_path/parent/'frames/0001.png').write_bytes(b'changed')
    assert client.post(url,json={}).status_code==409
    for future in list(api.FUTURES.values()):future.result(timeout=10)
