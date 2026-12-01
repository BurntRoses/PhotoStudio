"""Exact dark provenance, isolated rank selection and durable confirmation."""
import importlib,json,time
import cv2
import numpy as np
import pytest
import tifffile
from fastapi.testclient import TestClient
from photorecipelab.tonal_quality import dark_stack,dark_stream_from_paths
from photorecipelab.dark_review import FILES,export_confirmed
from photorecipelab.operations import run_workflow,WorkflowError
from photorecipelab.parameters import validate_parameters
from photorecipelab.image_io import imwrite,imread
from photorecipelab.task_control import task_context,WorkflowCancelled


@pytest.mark.parametrize('mode',['source','channel'])
@pytest.mark.parametrize('robust',['off','second'])
def test_ranks_and_exact_indices_match_independent_stable_sort(mode,robust):
    frames=list(np.random.default_rng(20261107).integers(0,256,(13,37,51,3),dtype=np.uint8))
    stack=np.stack(frames);data=dark_stack(frames,mode=mode,robust=robust,stripe_rows=7,return_details=True)
    rank=1 if robust=='second' else 0
    if mode=='source':
        order=np.argsort(np.stack([cv2.cvtColor(im,cv2.COLOR_BGR2GRAY) for im in frames]),axis=0,kind='stable')
        expected=order[rank];y,x=np.indices(frames[0].shape[:2]);pixels=stack[expected,y,x]
    else:
        order=np.argsort(stack,axis=0,kind='stable');expected=order[rank]
        pixels=np.take_along_axis(stack,expected[None],axis=0)[0]
        if robust=='off':
            oracle=frames[0].copy()
            for image in frames[1:]:oracle=cv2.min(oracle,image)
            np.testing.assert_array_equal(pixels,oracle)
    np.testing.assert_array_equal(data[0],pixels);np.testing.assert_array_equal(data[4],expected)
    assert data[3]['second_rank_allocated']==(robust!='off') and data[4].dtype==np.uint16


@pytest.mark.parametrize('mode',['source','channel'])
@pytest.mark.parametrize('robust',['off','second'])
def test_dark_geometry_ranks_only_real_observations_with_stable_ties(mode,robust):
    rng=np.random.default_rng(118)
    stack=rng.integers(0,12,(5,29,37,3),dtype=np.uint8)
    present=rng.random(stack.shape[:3])>.5
    present[2]=True
    present[:,0,0]=False;present[2,0,0]=True
    stack[2,0,0]=0  # Real photographic black must survive.
    masks=[None if i==2 else np.uint8(mask)*255 for i,mask in enumerate(present)]
    rank=np.minimum(int(robust=='second'),present.sum(axis=0)-1)
    if mode=='source':
        luma=np.stack([cv2.cvtColor(im,cv2.COLOR_BGR2GRAY) for im in stack])
        order=np.argsort(np.where(present,luma.astype(np.uint16),256),axis=0,kind='stable')
        expected=np.take_along_axis(order,rank[None],axis=0)[0]
        y,x=np.indices(present.shape[1:])
        pixels=stack[expected,y,x]
    else:
        order=np.argsort(np.where(present[...,None],stack.astype(np.uint16),256),axis=0,kind='stable')
        expected=np.take_along_axis(order,rank[None,...,None],axis=0)[0]
        pixels=np.take_along_axis(stack,expected[None],axis=0)[0]
    out=dark_stack(list(stack),mode=mode,robust=robust,valid_masks=masks,
        stripe_rows=4,return_details=True)
    np.testing.assert_array_equal(out[0],pixels)
    np.testing.assert_array_equal(out[4],expected)
    assert not out[5][0,0] and not out[2][0,0]
    assert out[3]['geometry_support']['single_observation_pixels']==int((present.sum(axis=0)==1).sum())


def test_masked_isolated_test_needs_a_fully_observed_neighborhood():
    frames=[np.full((48,72,3),120,np.uint8) for _ in range(4)]
    frames[0][20,11]=frames[0][20,21]=0
    masks=[np.full((48,72),255,np.uint8),None,None,None]
    masks[0][:,:10]=0  # Missing geometry one pixel away cannot validate isolation.
    frames[0][:,:10]=30
    out=dark_stack(frames,robust='isolated',valid_masks=masks,return_details=True)
    assert out[0][20,11,0]==0 and out[0][20,21,0]==120
    assert out[4][20,11]==0 and out[4][20,21]==1
    assert out[5][20,11]==0 and out[5][20,21]==255


def test_channel_indices_and_tiff_preserve_all_three_sources(tmp_path):
    frames=[np.full((24,32,3),v,np.uint8) for v in [[30,90,190],[12,190,90],[190,30,12]]]
    paths=[]
    for i,frame in enumerate(frames):
        p=tmp_path/f'{i}.png';assert imwrite(p,frame);paths.append(p)
    data=run_workflow('min',paths,tmp_path/'out',0,parameters={'dark_pixel_mode':'channel'})
    assert 'dark_source_indices.tiff' in data['outputs']
    # TIFF channels are RGB, while the actual working frames are BGR.
    assert tifffile.imread(tmp_path/'out/dark_source_indices.tiff')[0,0].tolist()==[2,2,1]


def test_sources_above_255_and_equal_values_keep_input_order():
    frames=[np.full((16,16,3),255-i//2,np.uint8) for i in range(400)]
    result=dark_stack(iter(frames),frame_count=400,return_details=True)
    assert np.all(result[4]==398)
    second=dark_stack(frames,robust='second',return_details=True)
    assert np.all(second[4]==399)


def isolated_scene():
    images=[np.full((64,80,3),100,np.uint8) for _ in range(5)]
    # Broad moving dark subject and thin line occur in only one frame.
    images[0][25:38,30:48]=20;images[1][45,10:60]=15
    # Single-frame cold point plus a persistent cold point and a border point.
    images[2][12,14]=0
    for im in images:im[8,8]=0
    images[3][0,25]=0
    return images


def test_isolated_mode_preserves_broad_and_thin_subjects():
    images=isolated_scene();strict=dark_stack(images)[0];second=dark_stack(images,robust='second')[0]
    result=dark_stack(images,robust='isolated',return_details=True)
    assert result[0][12,14].tolist()==[100,100,100] and result[5][12,14]==255
    np.testing.assert_array_equal(result[0][25:38,30:48],strict[25:38,30:48])
    np.testing.assert_array_equal(result[0][45,10:60],strict[45,10:60])
    assert second[30,35,0]==100 and result[0][30,35,0]==20
    # Known limits: temporal rank cannot identify a defect repeated in all frames.
    assert result[0][8,8,0]==0 and not result[5][8,8]
    assert result[0][0,25,0]==0 and not result[5][0,25]


def test_single_real_dark_point_is_ambiguous_and_reported():
    images=[np.full((32,40,3),100,np.uint8) for _ in range(3)];images[1][14,15]=0
    result=dark_stack(images,robust='isolated',return_details=True)
    assert result[0][14,15,0]==100
    assert 'true tiny dark object' in result[3]['limitations']


def test_stripes_streaming_and_inputs_unchanged():
    images=isolated_scene();before=[im.copy() for im in images]
    a=dark_stack(images,robust='isolated',stripe_rows=1,return_details=True)
    b=dark_stack(images,robust='isolated',stripe_rows=128,return_details=True)
    c=dark_stream_from_paths(list(range(len(images))),read_image=lambda i,e:images[i],max_edge=0,size_match=False,
        robust='isolated',return_details=True)
    for i in [0,1,2,4,5]:
        np.testing.assert_array_equal(a[i],b[i]);np.testing.assert_array_equal(a[i],c[i])
    for im,expected in zip(images,before):np.testing.assert_array_equal(im,expected)


def test_generator_count_and_parameter_validation():
    image=np.zeros((16,16,3),np.uint8)
    for frames,count in [([image],2),([image]*3,2),([],2)]:
        with pytest.raises(ValueError,match='数量'):dark_stack(iter(frames),frame_count=count)
    with pytest.raises(WorkflowError,match='整像素'):validate_parameters('min',{'dark_pixel_mode':'channel','dark_robust':'isolated'})
    with pytest.raises(WorkflowError,match='整数'):validate_parameters('min',{'dark_threshold':20.5})
    def stop(message):
        if message and message.startswith('暗值条带'):raise WorkflowCancelled()
    with task_context(stop),pytest.raises(WorkflowCancelled):dark_stack([image]*3)


@pytest.fixture
def preview(tmp_path):
    paths=[]
    for i,image in enumerate(isolated_scene()):
        p=tmp_path/f'照片{i}.png';assert imwrite(p,image);paths.append(p)
    folder=tmp_path/'预览';data=run_workflow('min',paths,folder,0,parameters={'dark_stage':'preview','dark_robust':'isolated'})
    assert data['outputs'][0]=='dark_candidate.png' and 'result.png' not in data['outputs']
    assert imread(folder/'dark_preview.jpg').shape[1]<=1280
    return paths,folder,data


def test_confirmation_reuses_inspected_candidate_and_indices(preview,tmp_path,monkeypatch):
    paths,folder,data=preview
    for p in paths:p.unlink()
    def forbidden(*a,**kw):raise AssertionError('must not decode or recompute')
    monkeypatch.setattr('photorecipelab.operations.read_image',forbidden)
    monkeypatch.setattr('photorecipelab.dark_quality.reduce_dark',forbidden)
    out=tmp_path/'confirmed';result=export_confirmed(folder,data['dark_preparation'],out,'parent')
    assert (out/'result.png').read_bytes()==(folder/'dark_candidate.png').read_bytes()
    assert (out/'dark_source_indices.tiff').read_bytes()==(folder/'dark_source_indices.tiff').read_bytes()
    assert result['dark_confirmation']['dark_rank_recomputed'] is False


@pytest.mark.parametrize('name',sorted(FILES))
def test_modified_review_file_rejected(preview,tmp_path,name):
    _,folder,data=preview;(folder/name).write_bytes(b'changed')
    with pytest.raises(ValueError,match='已改变'):export_confirmed(folder,data['dark_preparation'],tmp_path/'bad','parent')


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
    (tmp_path/parent/'job.json').write_text(json.dumps({'id':parent,'method':'min','status':'finished','result':data}),encoding='utf8')
    client=TestClient(api.app);url=f'/api/jobs/{parent}/dark-export'
    assert client.post(url,json={},headers={'Origin':'https://elsewhere.example'}).status_code==403
    r=client.post(url,json={});assert r.status_code==200,r.text
    child=r.json()['job_id'];assert wait(client,child)['status']=='finished'
    api.JOBS.clear();r=client.post('/api/jobs/'+child+'/retry');assert r.status_code==200,r.text
    assert wait(client,r.json()['job_id'])['status']=='finished'
    (tmp_path/parent/'dark_candidate.png').write_bytes(b'changed')
    assert client.post(url,json={}).status_code==409
    for future in list(api.FUTURES.values()):future.result(timeout=10)


def test_preflight_blocks_rank_protection_on_two_frames(preview,monkeypatch):
    paths,_,_=preview;api=importlib.import_module('photorecipelab.app');batch='0123456789abcdef'
    monkeypatch.setattr(api,'SETS',{batch:{'paths':paths[:2],'kind':'upload'}})
    client=TestClient(api.app)
    response=client.get('/api/import/'+batch+'/check',params={'method':'min','parameters':json.dumps({'dark_robust':'isolated'})})
    assert response.status_code==200,response.text
    assert not response.json()['ready'] and '至少需要三张' in str(response.json()['errors'])
