import importlib
import json
from pathlib import Path
import time
import zipfile

import cv2
import numpy as np
import pytest
from PIL import Image
from fastapi.testclient import TestClient

from photorecipelab.frame_quality import evaluate_frame,rank_frames
from photorecipelab.culling_quality import suggest_photo_cull,_features
from photorecipelab.operations import run_workflow,WorkflowError
from photorecipelab.selection_review import export_confirmed,reviewed_selection,source_record,complete_selection
from photorecipelab.task_control import task_context,WorkflowCancelled


def pattern(h=192,w=256,contrast=3):
    y,x=np.mgrid[:h,:w]
    gray=np.uint8(128+contrast*np.sin(x*1.2)*np.cos(y*.8))
    return np.repeat(gray[...,None],3,axis=2)


@pytest.mark.parametrize('size',[(192,256),(1200,1600)])
@pytest.mark.parametrize('contrast',[1,3,6])
def test_noise_cannot_beat_low_contrast_native_detail(size,contrast):
    image=pattern(*size,contrast);before=image.copy();rng=np.random.default_rng(20261105)
    noisy=np.uint8(np.clip(cv2.GaussianBlur(image,(0,0),2).astype(float)+rng.normal(0,25,image.shape),0,255))
    scores=[evaluate_frame(im)[0]['score'] for im in [image,noisy]]
    assert scores[0]>scores[1]*1.5
    assert _features(image)['score']>_features(noisy)['score']
    np.testing.assert_array_equal(image,before)


def test_native_rgb_detail_and_bounded_sampling_without_resize():
    image=np.empty((2000,3000,3),np.uint8);image[:]=(100,120,100)
    # Two colors with almost identical 8-bit OpenCV luma.
    image[:,::2]=(200,120,62)
    record,heat=evaluate_frame(image,region='full',heatmap_edge=640)
    assert record['sharpness']>1 and len(record['samples'])==64
    assert sum(s['rect'][2]*s['rect'][3] for s in record['samples'])<=128*128*64
    assert heat.shape==(427,640) and record['analysis_size']==[3000,2000]
    assert record['sampled_fraction_of_region']<.2


def test_custom_subject_can_override_sharper_background():
    base=pattern(256,384,20);blur=cv2.GaussianBlur(base,(0,0),2)
    a=base.copy();a[64:192,96:288]=blur[64:192,96:288]
    b=blur.copy();b[64:192,96:288]=base[64:192,96:288]
    assert rank_frames([a,b],region='custom',bounds=(.3,.3,.7,.7))[0]==[1,0]
    r,_=evaluate_frame(a,region='custom',bounds=(.3,.3,.7,.7))
    assert r['assessment_rect']==[115,77,269,179]
    with pytest.raises(ValueError,match='16像素'):evaluate_frame(base,region='custom',bounds=(0,0,.01,.5))


@pytest.mark.parametrize('sigma',[5,20,40])
def test_pure_noise_does_not_claim_reliable_detail(sigma):
    rng=np.random.default_rng(20261105)
    im=np.uint8(np.clip(128+rng.normal(0,sigma,(240,320,3)),0,255))
    record,_=evaluate_frame(im)
    assert record['sharpness']<.02 and '所选区域缺少可靠细节' in record['flags']


def test_duplicate_groups_do_not_chain_across_incompatible_endpoints(tmp_path,monkeypatch):
    import photorecipelab.culling_quality as module
    paths=[]
    for i in range(3):
        im=pattern();im[0,0]=i
        p=tmp_path/f'{i}.png';cv2.imwrite(str(p),im);paths.append(p)
    calls=[]
    def compatible(a,b,sensitivity):
        calls.append((a['index'],b['index']))
        return abs(a['index']-b['index'])<=1
    monkeypatch.setattr(module,'_near_duplicate',compatible)
    suggest_photo_cull(paths,tmp_path/'out',retain=1)
    report=json.loads((tmp_path/'out/culling_report.json').read_text(encoding='utf8'))
    assert [g['members'] for g in report['groups']]==[[0,1],[2]]
    assert len(calls)==3


def test_duplicate_aspect_gate_is_symmetric():
    from photorecipelab.culling_quality import _near_duplicate
    a=_features(pattern());b=dict(a,aspect_ratio=a['aspect_ratio']*1.031)
    assert not _near_duplicate(a,b,16) and not _near_duplicate(b,a,16)


def test_exact_files_group_even_when_visual_description_has_no_texture(tmp_path):
    paths=[tmp_path/name for name in ('plain.png','copy.png','different.png')]
    assert cv2.imwrite(str(paths[0]),np.full((64,96,3),77,np.uint8))
    paths[1].write_bytes(paths[0].read_bytes())
    assert cv2.imwrite(str(paths[2]),np.full((64,96,3),78,np.uint8))
    out=tmp_path/'review'
    suggest_photo_cull(paths,out,retain=.5,stage='preview')
    report=json.loads((out/'culling_report.json').read_text(encoding='utf8'))
    assert report['exact_duplicate_pairs']==1
    assert [g['members'] for g in report['groups']]==[[0,1],[2]]
    assert report['suggested_indices']==[0,2]


def test_nested_exif_time_gates_every_group_member(tmp_path):
    from photorecipelab.culling_quality import _time_taken
    paths=[]
    for i,minute in enumerate([0,2,4]):
        exif=Image.Exif();exif[34665]={36867:f'2026:11:05 12:0{minute}:00'}
        path=tmp_path/f'{i}.jpg';Image.fromarray(pattern()).save(path,exif=exif);paths.append(path)
    assert _time_taken(paths[0]).minute==0
    suggest_photo_cull(paths,tmp_path/'out',retain=1)
    report=json.loads((tmp_path/'out/culling_report.json').read_text(encoding='utf8'))
    assert report['unique_groups']==2


@pytest.mark.parametrize('method',['frame_select','photo_cull'])
def test_workflow_honors_zero_decode_size_and_uses_native_pixels(tmp_path,method):
    paths=[]
    for i in range(2):
        p=tmp_path/f'{i}.png';cv2.imwrite(str(p),pattern(1200,2000,20));paths.append(p)
    result=run_workflow(method,paths,tmp_path/'out',max_edge=0)
    name='quality_report.json' if method=='frame_select' else 'culling_report.json'
    report=json.loads((tmp_path/'out'/name).read_text(encoding='utf8'))
    assert report['ranking'][0]['analysis_size']==[2000,1200]
    assert len(report['ranking'][0]['samples'])<=64


@pytest.fixture(params=['frame_select','photo_cull'])
def preview(tmp_path,request):
    method=request.param;paths=[]
    for i in range(4):
        p=tmp_path/f'源-{i}.png'
        ok,encoded=cv2.imencode('.png',cv2.GaussianBlur(pattern(128,160,20),(0,0),.2+i*.5));assert ok
        p.write_bytes(encoded.tobytes());paths.append(p)
    original=[p.read_bytes() for p in paths];folder=tmp_path/'preview'
    result=run_workflow(method,paths,folder,parameters={'selection_stage':'preview'})
    return method,paths,original,folder,result


def test_selection_confirmation_can_override_and_never_redecode(preview,tmp_path,monkeypatch):
    method,paths,original,folder,result=preview
    assert not any((folder/n).exists() for n in ['selected_frames.zip','selected_photos.zip'])
    assert result['outputs'][0].endswith('contact_sheet.png')
    for p in paths:p.unlink()
    def forbidden(*a,**kw):raise AssertionError('must not decode or rank')
    monkeypatch.setattr('photorecipelab.operations.read_image',forbidden)
    dest=tmp_path/'confirmed';data=export_confirmed(folder,result['selection_preparation'],[3,1],dest,'test')
    with zipfile.ZipFile(dest/data['outputs'][0]) as archive:
        assert [archive.read(n) for n in archive.namelist()]==[original[3],original[1]]
    report=data['selection_confirmation']
    assert report['manual_override'] and report['kept_frames']==[3,1]
    assert report['ranking_recomputed'] is False and report['sources_decoded_again'] is False
    with pytest.raises(ValueError,match='序号'):reviewed_selection(folder,result['selection_preparation'],[0,0])
    with pytest.raises(ValueError,match='序号'):reviewed_selection(folder,result['selection_preparation'],[False])
    (folder/'selection_inputs.zip').write_bytes(b'changed')
    with pytest.raises(ValueError,match='已改变'):reviewed_selection(folder,result['selection_preparation'],None)


def test_changed_original_is_not_exported_as_reviewed(tmp_path):
    path=tmp_path/'input.bin';path.write_bytes(b'original');record=source_record(path,0);path.write_bytes(b'changed')
    with pytest.raises(ValueError,match='原文件已改变'):
        complete_selection(tmp_path,[path],{'suggested_indices':[0]},[record],method='frame_select',stage='export')


def test_cancel_at_analysis_and_hash_checkpoints(preview,tmp_path):
    _,_,_,folder,result=preview
    def stop(_):raise WorkflowCancelled()
    with task_context(stop),pytest.raises(WorkflowCancelled):evaluate_frame(pattern())
    with task_context(stop),pytest.raises(WorkflowCancelled):reviewed_selection(folder,result['selection_preparation'],None)


def test_api_confirm_origin_restart_retry_and_bad_indices(preview,tmp_path,monkeypatch):
    method,_,original,folder,result=preview;api=importlib.import_module('photorecipelab.app')
    monkeypatch.setattr(api,'OUTPUTS',tmp_path);monkeypatch.setattr(api,'JOBS',{});monkeypatch.setattr(api,'FUTURES',{})
    parent='0123456789abcdef';folder.rename(tmp_path/parent)
    (tmp_path/parent/'job.json').write_text(json.dumps({'id':parent,'method':method,'status':'finished','result':result}),encoding='utf8')
    client=TestClient(api.app);url=f'/api/jobs/{parent}/selection-export'
    assert client.post(url,json={},headers={'Origin':'https://elsewhere.invalid'}).status_code==403
    for value in [[],[True],[-1],[500],[1.2]]:assert client.post(url,json={'keep_frames':value}).status_code==422
    for value in [[4],[1,1]]:assert client.post(url,json={'keep_frames':value}).status_code==409
    def done(job):
        for _ in range(500):
            state=client.get('/api/jobs/'+job).json()
            if state['status'] in {'finished','failed','cancelled'}:
                assert state['status']=='finished',state
                return state
            time.sleep(.01)
        pytest.fail('confirmation did not finish')
    response=client.post(url,json={'keep_frames':[2,0]});assert response.status_code==200,response.text
    job=response.json()['job_id'];state=done(job)
    assert state['result']['selection_confirmation']['kept_frames']==[2,0]
    api.JOBS.clear();retry=client.post(f'/api/jobs/{job}/retry');assert retry.status_code==200,retry.text
    done(retry.json()['job_id'])
    with zipfile.ZipFile(tmp_path/job/state['result']['outputs'][0]['name']) as archive:
        assert [archive.read(n) for n in archive.namelist()]==[original[2],original[0]]
    (tmp_path/parent/'selection_review.json').write_bytes(b'changed')
    assert client.post(url,json={}).status_code==409
    for future in list(api.FUTURES.values()):future.result(timeout=10)
