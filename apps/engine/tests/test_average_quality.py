"""Independent averaging, linear exposure, bounded passes and durable review."""
import importlib,json,time
import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient
from photorecipelab.average_quality import accumulate
from photorecipelab.average_review import FILES,export_confirmed
from photorecipelab.sequence_quality import temporal_average,sequence_stream_from_paths
from photorecipelab.operations import run_workflow
from photorecipelab.parameters import validate_parameters
from photorecipelab.image_io import imwrite,imread
from photorecipelab.task_control import task_context,WorkflowCancelled


def encode(linear):
    return np.uint8(np.clip(np.where(linear<=.0031308,linear*12.92,1.055*linear**(1/2.4)-.055)*255+.5,0,255))


@pytest.mark.parametrize('colour',['linear','srgb'])
@pytest.mark.parametrize('count',[2,17,200])
def test_average_and_sample_activity_match_independent_opencv_accumulators(colour,count):
    images=list(np.random.default_rng(20261107).integers(0,256,(count,33,49,3),dtype=np.uint8))
    total=np.zeros(images[0].shape,np.float64);squared=np.zeros_like(total)
    for image in images:
        v=image.astype(np.float64)/255 if colour=='linear' else image.astype(np.float64)
        if colour=='linear':v=np.where(v<=.04045,v/12.92,((v+.055)/1.055)**2.4)
        cv2.accumulate(v,total);cv2.accumulateSquare(v,squared)
    mean=total/count
    expected=encode(mean) if colour=='linear' else np.uint8(mean+.5)
    variance=(squared-total*mean)/(count-1)
    std=np.sqrt(np.maximum(variance.mean(axis=2),0))*(255 if colour=='linear' else 1)
    expected_activity=np.uint8(np.clip(std*2.4,0,255))
    actual,activity,report=temporal_average(images,colour_space=colour,stripe_rows=7)
    assert np.max(abs(actual.astype(int)-expected.astype(int)))<=1
    assert np.max(abs(activity.astype(int)-expected_activity.astype(int)))<=1
    assert abs(report['mean_temporal_std']-std.mean())<.001


def exposure_images():
    y,x=np.indices((97,153));base=(.045+.18*x/152+.02*np.sin(y/8))[:,:,None]*np.array([.3,.65,1.])
    return [encode(base*f) for f in [.7,1.,1.3]],encode(base)


def test_linear_exposure_is_applied_after_decode():
    images,truth=exposure_images()
    matched,_,report=temporal_average(images,exposure_match='relative')
    rmse=lambda a:np.mean((a.astype(float)-truth)**2)**.5
    assert rmse(matched)<.6
    np.testing.assert_allclose(report['exposure_factors'],[1/.7,1,1/1.3],atol=.02)
    assert report['exposure_factors'][0]>1.4 and report['exposure_factors'][2]<.8
    assert 'linear' in report['metering_unit']


@pytest.mark.parametrize('colour',['linear','srgb'])
def test_masked_average_matches_measured_samples_and_excludes_unsupported_values(colour):
    rng=np.random.default_rng(20261118)
    images=rng.integers(22,230,(5,41,56,3),dtype=np.uint8)
    valid=rng.random(images.shape[:3])>.4
    valid[0]=True
    count=valid.sum(axis=0)
    values=images.astype(np.float64)
    if colour=='linear':
        values/=255;values=np.where(values<=.04045,values/12.92,((values+.055)/1.055)**2.4)
    expected=(values*valid[...,None]).sum(axis=0)/count[...,None]
    squared=((values-expected)**2*valid[...,None]).sum(axis=0)
    std=np.sqrt(squared.mean(axis=2)/np.maximum(count-1,1))*(255 if colour=='linear' else 1)
    expected=encode(expected) if colour=='linear' else np.uint8(expected+.5)
    expected_activity=np.uint8(np.clip(std*2.4,0,255))
    masks=[None,*np.uint8(valid[1:])*255]
    out,activity,report=temporal_average(list(images),colour_space=colour,valid_masks=masks,stripe_rows=7)
    assert np.max(np.abs(out.astype(int)-expected))<=1
    assert np.max(np.abs(activity.astype(int)-expected_activity))<=1
    assert np.all(activity[count==1]==0)
    assert report['coverage']['pixel_counts_by_frame_support']==np.bincount(count.ravel()).tolist()
    modified=images.copy();modified[~valid]=255-modified[~valid]
    old,old_activity,old_report=temporal_average(list(modified),colour_space=colour,valid_masks=masks)
    np.testing.assert_array_equal(old,out);np.testing.assert_array_equal(old_activity,activity)
    assert old_report['metering']==report['metering']


def test_aligned_uncropped_average_keeps_full_reference_edges_and_exports_exact_preview(tmp_path):
    rng=np.random.default_rng(20261118)
    reference=cv2.GaussianBlur(rng.integers(45,210,(144,214,3),dtype=np.uint8),(5,5),.8)
    cv2.rectangle(reference,(53,44),(127,79),(20,230,50),2)
    frames=[cv2.warpAffine(reference,np.float32([[1,0,-12],[0,1,0]]),(214,144),borderMode=cv2.BORDER_REFLECT),reference]
    paths=[]
    for i,frame in enumerate(frames):
        path=tmp_path/f'{i}.png';assert imwrite(path,frame);paths.append(path)
    folder=tmp_path/'preview'
    result=run_workflow('average',paths,folder,0,auto_align=True,auto_crop=False,
        parameters={'average_stage':'preview'})
    report=json.loads((folder/'average_report.json').read_text(encoding='utf8'))
    out=imread(folder/'average_candidate.png');activity=imread(folder/'temporal_activity.png',cv2.IMREAD_GRAYSCALE)
    assert report['coverage']['min_frames']==1
    assert out.shape==reference.shape and report['registration']['cropped'] is False
    np.testing.assert_array_equal(out[:,:9],reference[:,:9])
    assert np.all(activity[:,:9]==0)
    np.testing.assert_array_equal(imread(folder/'average_reference.png'),reference)
    export_confirmed(folder,result['average_preparation'],tmp_path/'confirmed','parent')
    assert (tmp_path/'confirmed'/'result.png').read_bytes()==(folder/'average_candidate.png').read_bytes()


def test_common_linear_gain_caps_all_channels_together():
    image=np.broadcast_to(encode(np.array([.2,.4,.8])),(33,49,3)).copy()
    result,_,_,limited=accumulate(iter([image,image]),image.shape,[1.5,1.5])
    v=image[0,0].astype(float)/255;v=np.where(v<=.04045,v/12.92,((v+.055)/1.055)**2.4)
    expected=encode(v/v.max())
    assert np.max(abs(result.astype(int)-expected.astype(int)))<=1 and limited==[1.,1.]


def test_unreliable_meter_is_not_amplified_and_roi_can_exclude_motion():
    dark=np.zeros((80,96,3),np.uint8);white=np.full_like(dark,255)
    _,_,report=temporal_average([dark,white],exposure_match='relative')
    assert report['exposure_factors']==[1.,1.] and not any(m['reliable'] for m in report['metering'])
    a=np.full_like(dark,80);b=np.full_like(dark,150);b[:,:24]=80
    _,_,report=temporal_average([a,b],exposure_match='relative',meter_region=(0,0,.25,1))
    assert report['exposure_factors']==[1.,1.] and report['metering'][1]['rect']==[0,0,24,80]


def test_stripes_and_cancellation():
    images,_=exposure_images()
    a=temporal_average(images,exposure_match='relative',stripe_rows=1)
    b=temporal_average(images,exposure_match='relative',stripe_rows=128)
    np.testing.assert_array_equal(a[0],b[0]);np.testing.assert_array_equal(a[1],b[1])
    assert a[2]['mean_temporal_std']==b[2]['mean_temporal_std']
    def cancel(message):
        if message and message.startswith('时间平均 1/'):raise WorkflowCancelled()
    with task_context(cancel),pytest.raises(WorkflowCancelled):temporal_average(images)
    with pytest.raises(ValueError,match='8-bit'):temporal_average([images[0],images[1].astype(np.uint16)])


@pytest.mark.parametrize('mode',['average','max'])
def test_same_size_stream_reads_only_twice(mode):
    images,_=exposure_images();reads=[]
    def read(index,edge):reads.append(index);return images[index]
    actual=sequence_stream_from_paths(list(range(3)),read_image=read,max_edge=0,size_match=False,mode=mode)
    assert reads==[0,1,2]*2
    if mode=='average':np.testing.assert_array_equal(actual[0],temporal_average(images)[0])


def test_mismatched_stream_meters_final_geometry():
    images=[np.full((80,96,3),80,np.uint8),np.full((100,120,3),90,np.uint8)]
    out,_,report=sequence_stream_from_paths([0,1],read_image=lambda i,e:images[i],max_edge=0,
        size_match=True,mode='average',meter_region=(0,0,.5,1))
    assert out.shape==(80,96,3)
    assert [m['rect'] for m in report['metering']]==[[0,0,48,80]]*2


def test_bad_meter_bounds_fail_before_decoding(tmp_path,monkeypatch):
    def forbidden(*a,**kw):raise AssertionError('invalid parameters must fail before reads')
    monkeypatch.setattr('photorecipelab.operations.read_image',forbidden)
    from photorecipelab.operations import WorkflowError
    with pytest.raises(WorkflowError,match='测光区域'):
        run_workflow('average',[tmp_path/'a.png',tmp_path/'b.png'],tmp_path/'out',
            parameters={'meter_left':.8,'meter_right':.2})
    assert validate_parameters('average',{'average_stage':'preview'})['average_stage']=='preview'


@pytest.fixture
def preview(tmp_path):
    images,_=exposure_images();paths=[]
    for i,image in enumerate(images):
        path=tmp_path/f'照片{i}.png';assert imwrite(path,image);paths.append(path)
    folder=tmp_path/'预览';data=run_workflow('average',paths,folder,0,auto_align=False,
        parameters={'average_stage':'preview','exposure_match':'relative'})
    assert data['outputs'][0]=='average_candidate.png' and 'result.png' not in data['outputs']
    assert imread(folder/'average_preview.jpg').shape[1]<=1280
    return paths,folder,data


def test_confirmation_reuses_exact_bytes_without_decode(preview,tmp_path,monkeypatch):
    paths,folder,data=preview;expected=(folder/'average_candidate.png').read_bytes()
    for p in paths:p.unlink()
    def forbidden(*a,**kw):raise AssertionError('must reuse inspected candidate')
    monkeypatch.setattr('photorecipelab.operations.read_image',forbidden)
    monkeypatch.setattr('photorecipelab.average_quality.accumulate',forbidden)
    result=export_confirmed(folder,data['average_preparation'],tmp_path/'confirmed','parent')
    assert (tmp_path/'confirmed/result.png').read_bytes()==expected
    assert result['average_confirmation']['average_recomputed'] is False


@pytest.mark.parametrize('name',sorted(FILES))
def test_each_review_file_is_bound_to_confirmation(preview,tmp_path,name):
    _,folder,data=preview;(folder/name).write_bytes(b'changed')
    with pytest.raises(ValueError,match='已改变'):export_confirmed(folder,data['average_preparation'],tmp_path/'bad','parent')


def wait(client,job):
    for _ in range(300):
        state=client.get('/api/jobs/'+job).json()
        if state['status'] in {'finished','failed','cancelled'}:return state
        time.sleep(.01)
    pytest.fail('timed out')


def test_api_restart_retry_origin_and_changed_candidate(preview,tmp_path,monkeypatch):
    _,folder,data=preview;api=importlib.import_module('photorecipelab.app')
    monkeypatch.setattr(api,'OUTPUTS',tmp_path);monkeypatch.setattr(api,'JOBS',{});monkeypatch.setattr(api,'FUTURES',{})
    parent='0123456789abcdef';folder.rename(tmp_path/parent)
    (tmp_path/parent/'job.json').write_text(json.dumps({'id':parent,'method':'average','status':'finished','result':data}),encoding='utf8')
    client=TestClient(api.app);url=f'/api/jobs/{parent}/average-export'
    assert client.post(url,json={},headers={'Origin':'https://elsewhere.example'}).status_code==403
    r=client.post(url,json={});assert r.status_code==200,r.text
    child=r.json()['job_id'];assert wait(client,child)['status']=='finished'
    api.JOBS.clear();r=client.post('/api/jobs/'+child+'/retry');assert r.status_code==200,r.text
    assert wait(client,r.json()['job_id'])['status']=='finished'
    (tmp_path/parent/'average_candidate.png').write_bytes(b'changed')
    assert client.post(url,json={}).status_code==409
    for future in list(api.FUTURES.values()):future.result(timeout=10)
