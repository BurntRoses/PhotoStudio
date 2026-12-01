import importlib
import time

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def review_client(tmp_path, monkeypatch):
    api = importlib.import_module('photorecipelab.app')
    for name in ('UPLOADED','OUTPUTS'):
        path=tmp_path/name.lower();path.mkdir()
        monkeypatch.setattr(api,name,path)
    monkeypatch.setattr(api,'SETS',{})
    monkeypatch.setattr(api,'JOBS',{})
    monkeypatch.setattr(api,'FUTURES',{})
    rng=np.random.default_rng(19)
    base=rng.integers(10,235,(128,160,3),dtype=np.uint8)
    folder=api.UPLOADED/'0123456789abcdef';folder.mkdir()
    paths=[]
    for i in range(3):
        p=folder/f'{i:04d}.png';cv2.imwrite(str(p),base);paths.append(p)
    api.SETS[folder.name]={'paths':paths,'kind':'upload'}
    yield TestClient(api.app),api,folder.name
    for future in list(api.FUTURES.values()):
        future.result(timeout=10)


def done(client,job):
    for _ in range(200):
        state=client.get('/api/jobs/'+job).json()
        if state['status'] in {'finished','failed','cancelled'}:
            assert state['status']=='finished',state
            return state
        time.sleep(.01)
    pytest.fail('stage did not finish')


def start(client,batch):
    r=client.post('/api/reviews',json={'batch_id':batch,'max_edge':160})
    assert r.status_code==200,r.text
    job=r.json()['job_id'];done(client,job)
    return job,client.get('/api/reviews/'+job).json()


def confirm(client,job,stage,revision):
    return client.post('/api/reviews/'+job+'/confirm',json={'stage':stage,'revision':revision})


def approve(client,batch):
    job,state=start(client,batch)
    r=confirm(client,job,'registration',state['revision']);assert r.status_code==200,r.text
    r=client.post('/api/reviews/'+job+'/crop',json={'revision':r.json()['revision'],'rect':[8,8,140,110]})
    assert r.status_code==200,r.text
    done(client,job)
    state=client.get('/api/reviews/'+job).json()
    r=confirm(client,job,'crop',state['revision']);assert r.status_code==200,r.text
    return job,r.json()['prepared_batch_id']


def test_registration_and_crop_are_separately_confirmed(review_client):
    client,api,batch=review_client
    job,state=start(client,batch)
    assert state['stage']=='awaiting_registration_confirmation'
    assert 'prepared_batch_id' not in state
    assert confirm(client,job,'crop',1).status_code==409
    assert client.post('/api/reviews/'+job+'/crop',json={'revision':1,'rect':[0,0,160,128]}).status_code==409
    r=confirm(client,job,'registration',1);assert r.status_code==200
    assert confirm(client,job,'registration',1).status_code==409
    assert 'prepared_batch_id' not in r.json()
    r=client.post('/api/reviews/'+job+'/crop',json={'revision':2,'rect':[4,6,140,110]})
    assert r.status_code==200;done(client,job)
    state=client.get('/api/reviews/'+job).json()
    assert state['stage']=='awaiting_crop_confirmation'
    aligned=cv2.imread(str(api.OUTPUTS/job/'aligned/0000.png'))
    cropped=cv2.imread(str(api.OUTPUTS/job/'cropped/0000.png'))
    assert np.array_equal(cropped,aligned[6:116,4:144])


def test_denoise_preparation_defaults_to_selected_target_and_validates_it(review_client):
    client,api,batch=review_client
    req={'batch_id':batch,'method':'denoise','max_edge':160,'algorithm':'none',
         'parameters':{'denoise_reference_frame':0}}
    response=client.post('/api/reviews',json=req);assert response.status_code==200,response.text
    job=response.json()['job_id'];done(client,job)
    assert client.get('/api/reviews/'+job).json()['geometry']['reference_index']==0
    response=client.post('/api/reviews',json={**req,'reference_index':2})
    assert response.status_code==200,response.text
    job=response.json()['job_id'];done(client,job)
    assert client.get('/api/reviews/'+job).json()['geometry']['reference_index']==2
    req['parameters']['denoise_reference_frame']=3
    assert client.post('/api/reviews',json=req).status_code==400


def test_local_denoise_is_explicit_staged_geometry_and_is_not_recomputed(review_client,monkeypatch):
    import json
    client,api,batch=review_client
    for method,algorithm in [('focus','auto'),('denoise','none'),(None,'auto')]:
        r=client.post('/api/reviews',json={'batch_id':batch,'method':method,'algorithm':algorithm,'local_refine':True})
        assert r.status_code==400,r.text
    req={'batch_id':batch,'method':'denoise','max_edge':160,'local_refine':True,
         'parameters':{'denoise_reference_frame':0}}
    r=client.post('/api/reviews',json=req);assert r.status_code==200,r.text
    job=r.json()['job_id'];done(client,job)
    report=json.loads((api.OUTPUTS/job/'registration_report.json').read_text())
    assert report['settings']['local_refine'] and report['geometry']['reference_index']==0
    assert all('local_refinement' in f for f in report['frames'] if f['frame']!=0)
    api.JOBS.clear();r=confirm(client,job,'registration',1);assert r.status_code==200,r.text
    r=client.post('/api/reviews/'+job+'/crop',json={'revision':r.json()['revision'],'rect':[4,4,148,116]})
    assert r.status_code==200,r.text;done(client,job)
    state=client.get('/api/reviews/'+job).json();api.JOBS.clear()
    r=confirm(client,job,'crop',state['revision']);assert r.status_code==200,r.text
    prepared=r.json()['prepared_batch_id']
    assert api._get_batch(prepared)['preparation']['local_refinement'] is True
    def forbidden(*args,**kwargs):raise AssertionError('must use approved geometry')
    monkeypatch.setattr('photorecipelab.burst_registration.refine_pair',forbidden)
    monkeypatch.setattr('photorecipelab.advanced._align_pair',forbidden)
    for backend in ['reference','nlm']:
        r=client.post('/api/run',json={'batch_id':prepared,'method':'denoise','max_edge':160,
            'parameters':{'denoise_stage':'preview','denoise_backend':backend,'denoise_reference_frame':0}})
        assert r.status_code==200,r.text
        child=r.json()['job_id'];state=done(client,child)
        assert state['result']['preparation']['local_refinement'] is True
        api.JOBS.clear();r=client.post('/api/jobs/'+child+'/denoise-export',json={});assert r.status_code==200,r.text
        final=r.json()['job_id'];done(client,final)
        assert (api.OUTPUTS/final/'denoised.png').read_bytes()==(api.OUTPUTS/child/'denoise_candidate.png').read_bytes()
        r=client.post('/api/jobs/'+final+'/retry');assert r.status_code==200,r.text
        done(client,r.json()['job_id'])


def test_local_native_failure_does_not_publish_prepared_batch(review_client,monkeypatch):
    client,api,batch=review_client
    path=api.SETS[batch]['paths'][1];image=cv2.imread(str(path));image[60,70]=0;cv2.imwrite(str(path),image)
    def failed(*args):raise cv2.error('native flow failure')
    monkeypatch.setattr('photorecipelab.burst_registration._flow',failed)
    r=client.post('/api/reviews',json={'batch_id':batch,'method':'denoise','reference_index':0,'max_edge':160,'local_refine':True})
    assert r.status_code==200,r.text
    job=r.json()['job_id']
    for _ in range(200):
        state=client.get('/api/jobs/'+job).json()
        if state['status']=='failed':break
        time.sleep(.01)
    assert state['status']=='failed' and '局部连拍配准失败' in state['error']
    assert len(api.SETS)==1 and confirm(client,job,'registration',1).status_code==409


def test_approved_batch_survives_restart_and_cannot_be_upscaled(review_client):
    client,api,batch=review_client
    job,prepared=approve(client,batch)
    api.SETS.pop(prepared)
    recovered=api._get_batch(prepared)
    assert recovered['kind']=='prepared' and recovered['preparation']['review_id']==job
    r=client.post('/api/run',json={'batch_id':prepared,'method':'focus','max_edge':3200})
    assert r.status_code==409,r.text
    r=client.post('/api/run',json={'batch_id':prepared,'method':'focus','max_edge':160})
    assert r.status_code==200,r.text
    state=done(client,r.json()['job_id'])
    assert state['result']['auto_align'] is False and state['result']['auto_crop'] is False
    assert state['result']['preparation']['crop_rect']==[8,8,140,110]


def test_crop_stage_resumes_after_restart(review_client):
    client,api,batch=review_client
    job,state=start(client,batch)
    api.JOBS.clear();api.SETS.clear()
    response=confirm(client,job,'registration',state['revision'])
    assert response.status_code==200
    api.JOBS.clear();api.SETS.clear()
    response=client.post('/api/reviews/'+job+'/crop',json={'revision':response.json()['revision'],'rect':[8,8,140,110]})
    assert response.status_code==200,response.text
    done(client,job)
    state=client.get('/api/reviews/'+job).json()
    api.JOBS.clear();api.SETS.clear()
    response=confirm(client,job,'crop',state['revision'])
    assert response.status_code==200,response.text
    assert response.json()['prepared_batch_id']


def test_motion_subject_coordinates_use_approved_crop_in_both_stages(review_client):
    import json
    client,api,batch=review_client
    rng=np.random.default_rng(94)
    base=rng.integers(40,145,(128,160,3),dtype=np.uint8)
    subject=rng.integers(170,255,(14,18,3),dtype=np.uint8)
    folder=api.SETS[batch]['paths'][0].parent;paths=[]
    for i in range(7):
        image=base.copy();image[50:64,10+20*i:28+20*i]=subject
        path=folder/f'motion{i}.png';cv2.imwrite(str(path),image);paths.append(path)
    api.SETS[batch]['paths']=paths
    r=client.post('/api/reviews',json={'batch_id':batch,'method':'motion_trail','max_edge':160,'algorithm':'none'})
    assert r.status_code==200,r.text
    job=r.json()['job_id'];done(client,job)
    state=client.get('/api/reviews/'+job).json()
    r=confirm(client,job,'registration',state['revision']);assert r.status_code==200,r.text
    r=client.post('/api/reviews/'+job+'/crop',json={'revision':r.json()['revision'],'rect':[8,8,140,110]})
    assert r.status_code==200,r.text
    done(client,job);state=client.get('/api/reviews/'+job).json()
    r=confirm(client,job,'crop',state['revision']);assert r.status_code==200,r.text
    prepared=r.json()['prepared_batch_id']
    params={'motion_selection':'reference','subject_frame':0,
            'subject_left':2/140,'subject_top':42/110,'subject_right':20/140,'subject_bottom':56/110}
    for stage in ('preview','composite'):
        r=client.post('/api/run',json={'batch_id':prepared,'method':'motion_trail','max_edge':160,
                                     'parameters':{**params,'motion_stage':stage}})
        assert r.status_code==200,r.text
        run=r.json()['job_id'];state=done(client,run)
        assert state['result']['auto_align'] is False and state['result']['auto_crop'] is False
        output=api.OUTPUTS/run
        assert (output/'motion_composite.png').exists()==(stage=='composite')
        report=json.loads((output/'motion_report.json').read_text(encoding='utf8'))
        assert report['selected_frames']==list(range(7))
        assert report['reference']['region']==[2/140,42/110,20/140,56/110]


@pytest.mark.parametrize('change',['original','registered','mask','approved'])
def test_changed_source_or_stage_cannot_be_used(review_client,change):
    client,api,batch=review_client
    job,prepared=approve(client,batch)
    path={'original':api.SETS[batch]['paths'][0],
          'registered':api.OUTPUTS/job/'aligned/0000.png',
          'mask':api.OUTPUTS/job/'common_valid_mask.png',
          'approved':api._get_batch(prepared)['paths'][0]}[change]
    with path.open('ab') as f:f.write(b'changed')
    r=client.post('/api/run',json={'batch_id':prepared,'method':'focus','max_edge':160})
    # Registered frames are checked at crop generation; the immutable approved
    # crop is checked on execution. An unused registered frame cannot alter it.
    if change=='registered':
        assert r.status_code==200,r.text
        done(client,r.json()['job_id'])
    else:
        assert r.status_code==409,r.text


def test_review_rejects_cross_origin_writes_and_unknown_ids(review_client):
    client,_,batch=review_client
    assert client.post('/api/reviews',json={'batch_id':batch},headers={'Origin':'https://other.example'}).status_code==403
    assert client.get('/api/reviews/../../secret').status_code==404
    assert client.get('/api/reviews/ffffffffffffffff').status_code==404


def test_invalid_crop_keeps_confirmation_and_can_be_reselected(review_client):
    client,_,batch=review_client
    job,_=start(client,batch)
    assert confirm(client,job,'registration',1).status_code==200
    for rect in ([-1,0,100,100],[0,0,170,100],[0,0,8,100]):
        r=client.post('/api/reviews/'+job+'/crop',json={'revision':2,'rect':rect})
        assert r.status_code==400,r.text
        state=client.get('/api/reviews/'+job).json()
        assert state['stage']=='awaiting_crop' and state['revision']==2
    r=client.post('/api/reviews/'+job+'/crop',json={'revision':2,'rect':[8,8,140,110]})
    assert r.status_code==200;done(client,job)
    # A second preview invalidates approval against the first preview.
    r=client.post('/api/reviews/'+job+'/crop',json={'revision':3,'rect':[4,4,120,100]})
    assert r.status_code==200;done(client,job)
    assert confirm(client,job,'crop',3).status_code==409
    assert confirm(client,job,'crop',4).status_code==200


def test_cancelled_stage_never_publishes_an_approved_batch(review_client,monkeypatch):
    import threading
    from photorecipelab import review_workflow
    from photorecipelab.task_control import checkpoint
    client,api,batch=review_client
    started=threading.Event();release=threading.Event()
    def slow_register(*args):
        started.set()
        assert release.wait(3)
        checkpoint('取消测试阶段')
        pytest.fail('cancel checkpoint must stop registration')
    monkeypatch.setattr(review_workflow,'register',slow_register)
    response=client.post('/api/reviews',json={'batch_id':batch,'max_edge':160})
    job=response.json()['job_id'];assert started.wait(2)
    future=api.FUTURES[job]
    assert client.post('/api/jobs/'+job+'/cancel').status_code==200
    release.set();future.result(timeout=3)
    assert client.get('/api/jobs/'+job).json()['status']=='cancelled'
    assert client.get('/api/reviews/'+job).status_code==409
    assert not any(b['kind']=='prepared' for b in api.SETS.values())


def test_camera_fixed_full_resolution_and_reference_identity(review_client):
    client,api,batch=review_client
    r=client.post('/api/reviews',json={'batch_id':batch,'method':'average','algorithm':'none',
                                      'max_edge':0,'reference_index':0})
    assert r.status_code==200,r.text
    job=r.json()['job_id'];done(client,job)
    state=client.get('/api/reviews/'+job).json()
    assert state['geometry']['reference_index']==0
    assert state['geometry']['registered_size']==[160,128]
    assert state['geometry']['alignment_enabled'] is False
    original=cv2.imread(str(api.SETS[batch]['paths'][0]))
    aligned=cv2.imread(str(api.OUTPUTS/job/'aligned/0000.png'))
    np.testing.assert_array_equal(original,aligned)
    assert client.post('/api/reviews',json={'batch_id':batch,'method':'precision_average'}).status_code==400
    assert client.post('/api/reviews',json={'batch_id':batch,'max_edge':1}).status_code==400
    assert client.post('/api/reviews',json={'batch_id':batch,'reference_index':3}).status_code==400


@pytest.mark.parametrize('reference',[0,2])
@pytest.mark.parametrize('select',[False,True])
def test_focus_uses_approved_reference_after_reload_and_retry(review_client,reference,select):
    import json
    client,api,batch=review_client
    r=client.post('/api/reviews',json={'batch_id':batch,'method':'focus','algorithm':'none',
                                      'max_edge':160,'reference_index':reference})
    assert r.status_code==200,r.text
    review=r.json()['job_id'];done(client,review)
    state=client.get('/api/reviews/'+review).json()
    kept=[0,2] if reference==0 else [1,2]
    if select:
        r=client.post('/api/reviews/'+review+'/frames',json={'revision':state['revision'],'keep_frames':kept})
        assert r.status_code==200,r.text
        state=r.json()
    r=confirm(client,review,'registration',state['revision']);assert r.status_code==200,r.text
    r=client.post('/api/reviews/'+review+'/crop',json={'revision':r.json()['revision'],'rect':[0,0,160,128]})
    assert r.status_code==200,r.text
    done(client,review);state=client.get('/api/reviews/'+review).json()
    r=confirm(client,review,'crop',state['revision']);assert r.status_code==200,r.text
    prepared=r.json()['prepared_batch_id']
    # Unselected batches also cover old receipts without a reference field.
    if not select:assert 'reference_index' not in api.SETS[prepared]['preparation']
    expected=kept.index(reference) if select else reference
    api.JOBS.clear();api.SETS.clear()
    r=client.post('/api/run',json={'batch_id':prepared,'method':'focus','max_edge':160,
                                  'parameters':{'focus_stage':'preview'}})
    assert r.status_code==200,r.text
    job=r.json()['job_id'];done(client,job)
    for _ in range(2):
        report=json.loads((api.OUTPUTS/job/'focus_report.json').read_text())
        assert report['geometry']['reference_index']==expected
        assert report['photometric_alignment']['reference_index']==expected
        assert not report['geometry']['aligned'] and not report['geometry']['cropped']
        api.JOBS.clear();api.SETS.clear()
        if _==0:
            r=client.post('/api/jobs/'+job+'/retry');assert r.status_code==200,r.text
            job=r.json()['job_id'];done(client,job)


def test_review_binds_algorithm_and_strict_integer_crop(review_client):
    client,api,batch=review_client
    r=client.post('/api/reviews',json={'batch_id':batch,'method':'focus','algorithm':'none','max_edge':160})
    job=r.json()['job_id'];done(client,job)
    assert confirm(client,job,'registration',1).status_code==200
    for rect in ([0.5,0,100,100],[True,0,100,100]):
        assert client.post('/api/reviews/'+job+'/crop',json={'revision':2,'rect':rect}).status_code==422
    assert client.post('/api/reviews/'+job+'/crop',json={'revision':2,'rect':[0,0,160,128]}).status_code==200
    done(client,job)
    approved=confirm(client,job,'crop',3).json()['prepared_batch_id']
    assert client.post('/api/run',json={'batch_id':approved,'method':'hdr_fusion','max_edge':160}).status_code==409
    assert client.post('/api/reviews',json={'batch_id':approved,'method':'focus'}).status_code==400


@pytest.mark.parametrize('order',['natural','exif'])
@pytest.mark.parametrize('select',[False,True])
def test_temporal_review_keeps_original_order_metadata_and_reference(review_client,order,select):
    from PIL import Image
    client,api,batch=review_client
    folder=api.UPLOADED/batch
    paths=[]
    for name,stamp,value in [('frame10.jpg','2026:11:04 12:00:03',170),
                             ('frame2.jpg','2026:11:04 12:00:01',50),
                             ('frame3.jpg','2026:11:04 12:00:02',110)]:
        path=folder/name;exif=Image.Exif();exif[34665]={36867:stamp,37521:'123'}
        Image.fromarray(np.full((128,160,3),value,np.uint8)).save(path,exif=exif)
        paths.append(path)
    api.SETS[batch]['paths']=paths
    r=client.post('/api/reviews',json={'batch_id':batch,'method':'timeslice','algorithm':'none',
                                      'max_edge':0,'reference_index':0,'parameters':{'sequence_order':order}})
    job=r.json()['job_id'];done(client,job)
    state=client.get('/api/reviews/'+job).json()
    assert state['source_order']['source_files']==['frame2.jpg','frame3.jpg','frame10.jpg']
    assert all(t.endswith('.123') for t in state['source_order']['source_timestamps'])
    assert state['geometry']['reference_index']==2  # original selected frame10
    revision=1
    if select:
        r=client.post('/api/reviews/'+job+'/frames',json={'revision':revision,'keep_frames':[1,2]})
        assert r.status_code==200,r.text
        revision=r.json()['revision']
        assert r.json()['selected_source_order']['source_files']==['frame3.jpg','frame10.jpg']
        assert r.json()['selected_source_order']['source_timestamps']==state['source_order']['source_timestamps'][1:]
    assert confirm(client,job,'registration',revision).status_code==200
    assert client.post('/api/reviews/'+job+'/crop',json={'revision':revision+1,'rect':[0,0,160,128]}).status_code==200
    done(client,job)
    approved=confirm(client,job,'crop',revision+2).json()['prepared_batch_id']
    assert client.post('/api/run',json={'batch_id':approved,'method':'timeslice','max_edge':0,
                                      'parameters':{'sequence_order':'import'}}).status_code==409
    r=client.post('/api/run',json={'batch_id':approved,'method':'timeslice','max_edge':0,
                                  'parameters':{'sequence_order':order}})
    assert r.status_code==200,r.text
    result=done(client,r.json()['job_id'])['result']
    assert result['parameters']['sequence_order']=='import'
    expected=state['source_order']['source_files'][1:] if select else state['source_order']['source_files']
    assert result['preparation']['source_files']==expected


def test_resolution_preflight_checks_selected_scale_and_zero_strength(review_client,monkeypatch):
    from photorecipelab import resolution
    client,api,batch=review_client
    api.SETS[batch]['paths']=api.SETS[batch]['paths'][:1]
    monkeypatch.setattr(resolution,'model_status',lambda:{'runtime_installed':False,'items':[]})
    r=client.get('/api/import/'+batch+'/check',params={'method':'super_resolution','parameters':'{"sr_strength":0}'})
    assert r.status_code==200 and r.json()['ready'],r.text
    monkeypatch.setattr(resolution,'model_status',lambda:{'runtime_installed':True,'items':[{'scale':2,'installed':True}]})
    r=client.get('/api/import/'+batch+'/check',params={'method':'super_resolution','parameters':'{"sr_scale":"4"}'})
    assert r.status_code==200 and not r.json()['ready']
    assert any('4×' in e for e in r.json()['errors'])


def test_excluding_bad_registration_recovers_crop_without_resampling(review_client,monkeypatch):
    import json
    client,api,batch=review_client
    calls=[]
    def aligned(ref,image,algorithm):
        shift=4 if not calls else 30;calls.append(shift)
        matrix=np.float32([[1,0,shift],[0,1,0]])
        mask=cv2.warpAffine(np.full(ref.shape[:2],255,np.uint8),matrix,ref.shape[1::-1])
        return cv2.warpAffine(image,matrix,ref.shape[1::-1]),mask,{
            'needs_review':shift==30,'transform':matrix.tolist(),'transform_inverse':False}
    monkeypatch.setattr('photorecipelab.advanced._align_pair',aligned)
    job,state=start(client,batch)
    root=api.OUTPUTS/job;original=state['geometry']['proposed_crop_rect']
    hashes={p.name:p.read_bytes() for p in (root/'aligned').glob('*.png')}
    assert state['needs_review'] and calls==[4,30]
    def forbidden(*a,**kw):pytest.fail('selection/crop must not decode originals or estimate geometry')
    monkeypatch.setattr('photorecipelab.operations.read_image',forbidden)
    monkeypatch.setattr('photorecipelab.advanced._align_pair',forbidden)
    api.JOBS.clear()
    r=client.post('/api/reviews/'+job+'/frames',json={'revision':1,'keep_frames':[0,1]})
    assert r.status_code==200,r.text
    state=r.json();assert state['revision']==2 and not state['needs_review']
    assert state['geometry']['proposed_crop_rect'][2]>original[2]
    mask=cv2.imread(str(root/'common_valid_mask.png'),0)
    expected=np.full_like(mask,255);expected[:,:4]=0
    np.testing.assert_array_equal(mask,expected)
    assert state['selected_source_order']['source_files']==['0000.png','0001.png']
    # Restore the complete set while still reviewing, then exclude again.
    r=client.post('/api/reviews/'+job+'/frames',json={'revision':2,'keep_frames':[0,1,2]})
    assert r.status_code==200 and r.json()['needs_review']
    r=client.post('/api/reviews/'+job+'/frames',json={'revision':3,'keep_frames':[0,1]})
    assert r.status_code==200
    assert confirm(client,job,'registration',4).status_code==200
    rect=[4,0,156,128]
    assert client.post('/api/reviews/'+job+'/crop',json={'revision':5,'rect':rect}).status_code==200
    done(client,job);api.JOBS.clear()
    r=confirm(client,job,'crop',6);assert r.status_code==200,r.text
    prepared=api._get_batch(r.json()['prepared_batch_id'])
    assert [p.name for p in prepared['paths']]==['0000.png','0001.png']
    assert prepared['preparation']['reference_index']==1
    assert prepared['preparation']['registration_reference_index']==1
    for path in prepared['paths']:
        np.testing.assert_array_equal(cv2.imread(str(path)),cv2.imread(str(root/'aligned'/path.name))[:,4:])
    assert all((root/'aligned'/name).read_bytes()==value for name,value in hashes.items())
    report=json.loads((root/'frame_selection.json').read_text())
    assert report['excluded_frames']==[2]
    assert client.post('/api/reviews/'+job+'/frames',json={'revision':7,'keep_frames':[0,1,2]}).status_code==409


@pytest.mark.parametrize('keep,status',[
    ([0,0],409),([1,0],409),([0,2],409),([1,3],409),([-1,1],409),
    ([True,1],422),([0.0,1],422),(['0',1],422),([1],422),([],422)])
def test_review_frame_selection_rejects_invalid_or_missing_reference(review_client,keep,status):
    client,api,batch=review_client;job,state=start(client,batch)
    before=(api.OUTPUTS/job/'common_valid_mask.png').read_bytes()
    r=client.post('/api/reviews/'+job+'/frames',json={'revision':1,'keep_frames':keep})
    assert r.status_code==status,r.text
    assert client.get('/api/reviews/'+job).json()==state
    assert (api.OUTPUTS/job/'common_valid_mask.png').read_bytes()==before
    assert client.post('/api/reviews/'+job+'/frames',json={'revision':2,'keep_frames':[0,1]}).status_code==409


@pytest.mark.parametrize('change',['mask','registered','source','legacy'])
def test_frame_selection_rejects_changed_frozen_inputs(review_client,change):
    import json
    client,api,batch=review_client;job,_=start(client,batch);root=api.OUTPUTS/job
    if change=='legacy':
        path=root/'review_state.json';state=json.loads(path.read_text());state.pop('frame_mask_hashes')
        path.write_text(json.dumps(state))
    else:
        path={'mask':root/'valid_masks/0000.png','registered':root/'aligned/0000.png',
              'source':api.SETS[batch]['paths'][0]}[change]
        path.write_bytes(path.read_bytes()+b'changed')
    assert client.post('/api/reviews/'+job+'/frames',json={'revision':1,'keep_frames':[0,1]}).status_code==409
    assert client.get('/api/reviews/'+job).json()['revision']==1


@pytest.mark.parametrize('method',sorted(__import__('photorecipelab.processing_policy',fromlist=['REVIEW_METHODS']).REVIEW_METHODS))
def test_selection_respects_each_method_minimum_and_fixed_geometry(review_client,method):
    from photorecipelab.operations import WORKFLOWS
    client,api,batch=review_client
    # Six frames allow a real exclusion for every supported preparation mode.
    original=api.SETS[batch]['paths'][0];paths=list(api.SETS[batch]['paths'])
    for i in range(3,6):
        path=original.parent/f'{i:04d}.png';path.write_bytes(original.read_bytes());paths.append(path)
    api.SETS[batch]['paths']=paths
    r=client.post('/api/reviews',json={'batch_id':batch,'method':method,'algorithm':'none','max_edge':160,'reference_index':0})
    assert r.status_code==200,r.text
    job=r.json()['job_id'];done(client,job)
    n=WORKFLOWS[method]['min']
    if n>2:
        assert client.post('/api/reviews/'+job+'/frames',json={'revision':1,'keep_frames':list(range(n-1))}).status_code==409
    r=client.post('/api/reviews/'+job+'/frames',json={'revision':1,'keep_frames':list(range(n))})
    assert r.status_code==200,r.text
    assert r.json()['geometry']['proposed_crop_rect']==[0,0,160,128]
    assert r.json()['selected_frames']==list(range(n))
    assert not (api.OUTPUTS/job/'valid_masks').exists()  # No redundant all-valid masks.


def test_denoise_keeps_original_reference_after_exclusion_and_restart(review_client,monkeypatch):
    client,api,batch=review_client
    paths=list(api.SETS[batch]['paths'])
    for i in range(3,5):
        path=paths[0].parent/f'{i:04d}.png';path.write_bytes(paths[0].read_bytes());paths.append(path)
    api.SETS[batch]['paths']=paths
    r=client.post('/api/reviews',json={'batch_id':batch,'method':'denoise','algorithm':'none','max_edge':160,'reference_index':4})
    job=r.json()['job_id'];done(client,job)
    r=client.post('/api/reviews/'+job+'/frames',json={'revision':1,'keep_frames':[1,3,4]})
    assert r.status_code==200,r.text
    assert confirm(client,job,'registration',2).status_code==200
    assert client.post('/api/reviews/'+job+'/crop',json={'revision':3,'rect':[0,0,160,128]}).status_code==200
    done(client,job);prepared=confirm(client,job,'crop',4).json()['prepared_batch_id']
    api.JOBS.clear();api.SETS.pop(prepared)
    recovered=api._get_batch(prepared)
    assert recovered['preparation']['selected_frames']==[1,3,4]
    assert recovered['preparation']['source_files']==['0001.png','0003.png','0004.png']
    def forbidden(*a,**kw):pytest.fail('approved geometry must not be repeated')
    monkeypatch.setattr('photorecipelab.advanced._align_pair',forbidden)
    for requested,expected in [({},2),({'denoise_reference_frame':0},0)]:
        r=client.post('/api/run',json={'batch_id':prepared,'method':'denoise','max_edge':160,'parameters':requested})
        assert r.status_code==200,r.text
        result=done(client,r.json()['job_id'])
        assert result['settings']['parameters']['denoise_reference_frame']==expected
        assert not result['settings']['auto_align'] and not result['settings']['auto_crop']


def test_selection_intersects_support_after_local_refinement(review_client,monkeypatch):
    client,api,batch=review_client
    path=api.SETS[batch]['paths'][0].parent/'0003.png'
    path.write_bytes(api.SETS[batch]['paths'][0].read_bytes());api.SETS[batch]['paths'].append(path)
    masks=[]
    def refined(reference,source,aligned,mask,geometry):
        mask=mask.copy()
        if len(masks)==0:mask[:,:20]=0
        elif len(masks)==1:mask[:,-3:]=0
        else:mask[-2:]=0
        masks.append(mask)
        return aligned,mask,{'corrected_native_fraction':.1}
    monkeypatch.setattr('photorecipelab.burst_registration.refine_pair',refined)
    r=client.post('/api/reviews',json={'batch_id':batch,'method':'denoise','max_edge':160,'local_refine':True})
    job=r.json()['job_id'];done(client,job)
    r=client.post('/api/reviews/'+job+'/frames',json={'revision':1,'keep_frames':[1,2,3]})
    assert r.status_code==200 and r.json()['needs_review']
    actual=cv2.imread(str(api.OUTPUTS/job/'common_valid_mask.png'),0)
    np.testing.assert_array_equal(actual,masks[1]&masks[2])
    assert confirm(client,job,'registration',2).status_code==409  # Retained local edits still need inspection.
