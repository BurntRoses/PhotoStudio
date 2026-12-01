"""SfM camera invariants and staged input integrity; external solving is separate."""
import importlib
import json
import time
from pathlib import Path

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image,ImageOps

from photorecipelab.geometry_quality import infer_shared_intrinsics
from photorecipelab.image_io import imread
from photorecipelab.operations import run_workflow,WorkflowError
from photorecipelab.reconstruction_preparation import CORE,camera_metadata,reviewed,reconstruct_confirmed
from photorecipelab.task_control import task_context,WorkflowCancelled


def photo(path,size=(128,96),orientation=1,*,make='Test',focal=35.,lens='Prime',zoom=1.,metadata=True):
    pixels=np.random.default_rng(11).integers(25,220,(size[1],size[0],3),dtype=np.uint8)
    exif=Image.Exif()
    if metadata:
        exif[271]=make;exif[272]='Same Camera';exif[274]=orientation;exif[306]='2020:01:01 00:00:00'
        exif[34853]={1:'N',2:(10.,20.,30.)}
        exif[0x8769]={37386:focal,41989:50,42036:lens,41988:zoom,42033:'private-serial',41486:1000.,41488:4}
    Image.fromarray(pixels).save(path,exif=exif)
    return path


@pytest.mark.parametrize('changes',[{'size':(96,128)},{'size':(256,192)},{'orientation':3},
    {'make':'Other'},{'focal':35.001},{'lens':'Zoom'},{'zoom':2.}])
def test_auto_requires_same_source_geometry_and_optics(tmp_path,changes):
    a=photo(tmp_path/'a.jpg');b=photo(tmp_path/'b.jpg',**changes)
    assert not infer_shared_intrinsics([a,b])[0]


def test_explicit_shared_rejects_mixed_working_sizes_but_independent_remains_valid(tmp_path):
    a=photo(tmp_path/'a.jpg');b=photo(tmp_path/'b.jpg',orientation=6)
    with pytest.raises(ValueError,match='尺寸相同'):infer_shared_intrinsics([a,b],'shared')
    assert infer_shared_intrinsics([a,b],'independent')[0] is False
    assert infer_shared_intrinsics([a,a])[0] is True


@pytest.fixture
def preview(tmp_path,monkeypatch):
    monkeypatch.setattr('photorecipelab.operations.colmap_binary',lambda:None)
    paths=[photo(tmp_path/f'视角{i}.jpg',orientation=6) for i in range(14)]
    before=[p.read_bytes() for p in paths];folder=tmp_path/'预览'
    data=run_workflow('colmap3d',paths,folder,max_edge=80,parameters={'colmap_stage':'preview'})
    assert not (folder/'complete_result.zip').exists() and not (folder/'colmap/database.db').exists()
    assert not data['auto_align'] and not data['auto_crop']
    for path,encoded in zip(paths,before):assert path.read_bytes()==encoded
    return paths,folder,data


def test_png_is_oriented_resized_exactly_and_exif_is_minimal(preview):
    from photorecipelab.operations import read_image
    paths,folder,result=preview;report=json.loads((folder/'reconstruction_preparation.json').read_text(encoding='utf8'))
    assert report['intrinsics']['shared'] and report['frames'][0]['size']==[60,80]
    working=folder/'colmap/images/image_0000.png'
    np.testing.assert_array_equal(imread(working),read_image(paths[0],80))
    with Image.open(working) as image:
        exif=image.getexif();assert set(exif)=={271,272,34665}
        block=exif.get_ifd(34665);assert set(block)=={37386,41989}
        assert float(block[37386])==35 and block[41989]==50
    assert report['frames'][0]['quality']['analysis_size']==[60,80]


def test_zero_edge_still_obeys_colmap_feature_edge(tmp_path):
    paths=[photo(tmp_path/f'{i}.png',size=(1000,100)) for i in range(12)]
    result=run_workflow('colmap3d',paths,tmp_path/'preview',max_edge=0,
        parameters={'colmap_stage':'preview','colmap_image_edge':800})
    with Image.open(tmp_path/'preview/colmap/images/image_0000.png') as image:assert image.size==(800,80)


def test_jpeg_has_no_second_lossy_encoding(tmp_path):
    from photorecipelab.operations import read_image,_write
    paths=[photo(tmp_path/f'{i}.jpg') for i in range(12)]
    folder=tmp_path/'jpeg';run_workflow('colmap3d',paths,folder,80,
        parameters={'colmap_stage':'preview','colmap_input_format':'jpeg'})
    baseline=tmp_path/'old.jpg';_write(baseline,read_image(paths[0],80))
    encoded=(folder/'colmap/images/image_0000.jpg').read_bytes()
    assert encoded[2:4]==b'\xff\xe1'
    length=int.from_bytes(encoded[4:6],'big')
    assert encoded[:2]+encoded[4+length:]==baseline.read_bytes()
    np.testing.assert_array_equal(imread(folder/'colmap/images/image_0000.jpg'),imread(baseline))


def test_default_reuses_unmodified_jpeg_bytes_and_original_local_metadata(tmp_path):
    paths=[photo(tmp_path/f'{i}.jpg') for i in range(12)]
    dest=tmp_path/'source';run_workflow('colmap3d',paths,dest,1600,parameters={'colmap_stage':'preview'})
    for i,path in enumerate(paths):assert (dest/f'colmap/images/image_{i:04d}.jpg').read_bytes()==path.read_bytes()
    report=json.loads((dest/'reconstruction_preparation.json').read_text(encoding='utf8'))
    assert report['frames'][0]['encoding']=='original-JPEG-bytes'
    with Image.open(dest/'colmap/images/image_0000.jpg') as image:assert image.getexif().get_ifd(34665)[42033]=='private-serial'


def test_resize_uses_lossless_working_fallback_in_source_mode(tmp_path):
    paths=[photo(tmp_path/f'{i}.jpg') for i in range(12)]
    dest=tmp_path/'resized';run_workflow('colmap3d',paths,dest,80,parameters={'colmap_stage':'preview'})
    assert len(list((dest/'colmap/images').glob('*.png')))==12


def test_unknown_cli_options_do_not_silently_run_an_unverified_backend(preview,tmp_path,monkeypatch):
    from types import SimpleNamespace
    from photorecipelab.operations import _run_colmap_prepared
    _,folder,_=preview
    data=json.loads((folder/'reconstruction_preparation.json').read_text(encoding='utf8'))
    monkeypatch.setattr('photorecipelab.operations.colmap_binary',lambda:'/unknown/colmap')
    monkeypatch.setattr('photorecipelab.operations.subprocess.run',lambda *a,**kw:SimpleNamespace(stdout='',stderr='unrecognised command'))
    def forbidden(*a,**kw):raise AssertionError('must not start unknown backend')
    monkeypatch.setattr('photorecipelab.operations.run_process',forbidden)
    with pytest.raises(WorkflowError,match='CPU 参数'):_run_colmap_prepared(data,tmp_path/'unknown',lambda message:None)


def fake_solve(prepared,dest,log):
    # This stub proves frozen-input orchestration only, not SfM correctness.
    (dest/'result.json').write_text(json.dumps(prepared),encoding='utf8')
    return {'outputs':['result.json'],'warnings':[]}


def test_confirm_selection_reuses_same_bytes_without_originals(preview,tmp_path,monkeypatch):
    paths,folder,result=preview
    for p in paths:p.unlink()
    def forbidden(*a,**kw):raise AssertionError('do not re-read or re-score originals')
    monkeypatch.setattr('photorecipelab.operations.read_image',forbidden)
    monkeypatch.setattr('photorecipelab.frame_quality.evaluate_frame',forbidden)
    monkeypatch.setattr('photorecipelab.operations._run_colmap_prepared',fake_solve)
    keep=[13,11,9,7,5,3,1,0,2,4,6,8];dest=tmp_path/'确认'
    data=reconstruct_confirmed(folder,result['reconstruction_preparation'],dest,'parent',keep)
    records=json.loads((dest/'reconstruction_preparation.json').read_text(encoding='utf8'))
    assert records['selected_preview_indices']==keep and records['intrinsics']['shared']
    for i,j in enumerate(keep):assert (dest/f'colmap/images/image_{i:04d}.png').read_bytes()==(folder/f'colmap/images/image_{j:04d}.png').read_bytes()
    assert data['reconstruction_confirmation']['originals_decoded_again'] is False
    assert (dest/'complete_result.zip').is_file()


@pytest.mark.parametrize('name',sorted(CORE|{'colmap/images/image_0000.png','colmap/images/image_0013.png'}))
def test_bound_file_changes_are_rejected(preview,name):
    _,folder,data=preview;(folder/name).write_bytes(b'changed')
    with pytest.raises(ValueError,match='已改变'):reviewed(folder,data['reconstruction_preparation'])


@pytest.mark.parametrize('keep',[list(range(11)),[0]*12,list(range(11))+[14],list(range(11))+[True]])
def test_invalid_selections(preview,keep):
    _,folder,data=preview
    with pytest.raises(ValueError):reviewed(folder,data['reconstruction_preparation'],keep)


def test_cancel_before_preparation_is_published(tmp_path):
    paths=[photo(tmp_path/f'{i}.jpg') for i in range(12)]
    def stop(message):
        if message and message.startswith('准备三维视角 2/'):raise WorkflowCancelled()
    dest=tmp_path/'out'
    with task_context(stop),pytest.raises(WorkflowCancelled):run_workflow('colmap3d',paths,dest,80,parameters={'colmap_stage':'preview'})
    assert not (dest/'reconstruction_preparation.json').exists() and not (dest/'manifest.json').exists()


def wait(client,job):
    for _ in range(300):
        state=client.get('/api/jobs/'+job).json()
        if state['status'] in {'finished','failed','cancelled'}:return state
        time.sleep(.01)
    raise AssertionError('job did not finish')


def test_api_restart_retry_and_origin(preview,tmp_path,monkeypatch):
    api=importlib.import_module('photorecipelab.app');_,folder,data=preview
    monkeypatch.setattr(api,'OUTPUTS',tmp_path);monkeypatch.setattr(api,'JOBS',{});monkeypatch.setattr(api,'FUTURES',{})
    monkeypatch.setattr('photorecipelab.operations._run_colmap_prepared',fake_solve)
    parent='c'*16;folder.rename(tmp_path/parent)
    (tmp_path/parent/'job.json').write_text(json.dumps({'id':parent,'method':'colmap3d','status':'finished','result':data}),encoding='utf8')
    client=TestClient(api.app);url=f'/api/jobs/{parent}/reconstruction-start'
    assert client.post(url,json={},headers={'Origin':'https://elsewhere.example'}).status_code==403
    assert client.post(url,json={'keep_frames':[0.5]*12}).status_code==422
    monkeypatch.setattr(api,'colmap_binary',lambda:None)
    unavailable=client.post(url,json={'keep_frames':list(range(12))})
    assert unavailable.status_code==409 and 'COLMAP' in unavailable.json()['detail'] and not api.JOBS
    monkeypatch.setattr(api,'colmap_binary',lambda:'colmap')
    assert client.post(url,json={'keep_frames':[0]*12}).status_code==409
    response=client.post(url,json={'keep_frames':list(range(12))});assert response.status_code==200,response.text
    job=response.json()['job_id'];assert wait(client,job)['status']=='finished'
    api.JOBS.clear();response=client.post('/api/jobs/'+job+'/retry');assert response.status_code==200,response.text
    assert wait(client,response.json()['job_id'])['status']=='finished'
    for future in list(api.FUTURES.values()):future.result(timeout=10)
