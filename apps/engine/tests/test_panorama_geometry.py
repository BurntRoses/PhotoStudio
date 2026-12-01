"""Projection truth, dark-image safety and full-panorama crop API regressions."""
import importlib
import itertools
import json
import time

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from photorecipelab.panorama_geometry import compose_panorama,estimate_cameras,projection_layout
from photorecipelab.panorama_quality import largest_valid_rectangle,trim_stitcher_border
from photorecipelab.panorama_review import preparation_receipt,crop_confirmed
from photorecipelab.operations import run_workflow


def test_largest_rectangle_matches_exhaustive_truth_including_holes():
    for bits in itertools.product([0,255],repeat=9):
        mask=np.uint8(bits).reshape(3,3)
        rect=largest_valid_rectangle(mask)
        expected=0
        for y in range(3):
            for x in range(3):
                for h in range(1,4-y):
                    for w in range(1,4-x):
                        if (mask[y:y+h,x:x+w]>0).all():expected=max(expected,w*h)
        if rect:
            x,y,w,h=rect
            assert (mask[y:y+h,x:x+w]>0).all()
            assert w*h==expected
        else:assert expected==0


def test_black_content_is_kept_and_bright_invalid_pixels_are_excluded():
    image=np.zeros((100,160,3),np.uint8)
    mask=np.zeros(image.shape[:2],np.uint8);mask[5:95,5:155]=255
    image[mask==0]=255  # Bright invalid padding must not influence the result.
    trimmed,report=trim_stitcher_border(image,mask)
    assert report['rect']==[5,5,150,90]
    assert not trimmed.any()
    assert report['retained_area']==150*90/(160*100)
    unchanged,report=trim_stitcher_border(image)
    np.testing.assert_array_equal(unchanged,image)
    assert not report['cropped']


def test_concave_mask_crop_is_completely_valid():
    mask=np.ones((120,200),np.uint8)*255
    mask[30:90,80:120]=0
    _,report=trim_stitcher_border(np.zeros((120,200,3),np.uint8),mask,minimum_retained=0)
    x,y,w,h=report['proposed_rect']
    assert np.all(mask[y:y+h,x:x+w])
    assert w*h==80*120


def known_cameras():
    cameras=[]
    for yaw in [-.27,0,.27]:
        c=cv2.detail.CameraParams();c.focal=280.;c.ppx=160.;c.ppy=120.;c.aspect=1.
        c.R=cv2.Rodrigues(np.float64([0,yaw,.055]))[0].astype(np.float32)
        cameras.append(c)
    return cameras


def test_blender_validity_is_inside_independent_inverse_projection_truth():
    cameras=known_cameras()
    images=[np.zeros((240,320,3),np.uint8) for _ in cameras]
    # All-black inputs prove geometry is independent of colour and texture.
    image,mask,report=compose_panorama(images,cameras,1.)
    x0,y0,w,h=report['canvas_rect'];yy,xx=np.mgrid[y0:y0+h,x0:x0+w].astype(np.float64)
    theta=xx/280.;phi=yy/280.-np.pi/2
    rays=np.stack([np.sin(theta)*np.cos(phi),np.sin(phi),np.cos(theta)*np.cos(phi)],axis=-1)
    expected=np.zeros(mask.shape,bool)
    for camera in cameras:
        camera_rays=rays@camera.R.astype(np.float64)
        projected=camera_rays@camera.K().T
        u=projected[...,0]/projected[...,2];v=projected[...,1]/projected[...,2]
        expected|=(camera_rays[...,2]>0)&(u>=-.5)&(u<319.5)&(v>=-.5)&(v<239.5)
    assert mask.any() and not image.any()
    assert np.count_nonzero((mask>0)&~expected)==0
    assert np.count_nonzero(mask)>.99*np.count_nonzero(expected)
    rect=largest_valid_rectangle(mask);x,y,cw,ch=rect
    assert expected[y:y+ch,x:x+cw].all()


def test_canvas_budget_rejects_before_warping_large_projection(monkeypatch):
    import psutil
    from types import SimpleNamespace
    monkeypatch.setattr(psutil,'virtual_memory',lambda:SimpleNamespace(available=1024))
    with pytest.raises(ValueError,match='内存过大'):
        projection_layout([np.zeros((240,320,3),np.uint8)]*3,known_cameras(),1.)


def test_camera_estimator_does_not_silently_discard_sources(monkeypatch):
    class Stitcher:
        def setPanoConfidenceThresh(self,value):pass
        def estimateTransform(self,images):return cv2.Stitcher_OK
        def cameras(self):return known_cameras()[:2]
        def component(self):return np.array([0,2])
    monkeypatch.setattr(cv2,'Stitcher_create',lambda *args:Stitcher())
    with pytest.raises(ValueError,match='遗漏序号：2'):
        estimate_cameras([np.zeros((240,320,3),np.uint8)]*3)


@pytest.mark.parametrize('status,component',[(cv2.Stitcher_ERR_NEED_MORE_IMGS,[]),(cv2.Stitcher_OK,[0,2])])
def test_camera_estimator_recovers_all_sources_when_orb_fails(monkeypatch,status,component):
    import photorecipelab.panorama_geometry as geometry
    class Stitcher:
        def setPanoConfidenceThresh(self,value):pass
        def estimateTransform(self,images):return status
        def component(self):return component
    monkeypatch.setattr(cv2,'Stitcher_create',lambda *args:Stitcher())
    recovered=known_cameras()
    monkeypatch.setattr(geometry,'_sift_cameras',lambda images,confidence:(recovered,.75))
    stitcher,cameras,indices,scale=estimate_cameras([np.zeros((240,320,3),np.uint8)]*3)
    assert stitcher is None and cameras is recovered
    assert indices==[0,1,2] and scale==.75


def test_camera_estimator_preserves_successful_orb_path(monkeypatch):
    import photorecipelab.panorama_geometry as geometry
    class Stitcher:
        def setPanoConfidenceThresh(self,value):pass
        def estimateTransform(self,images):return cv2.Stitcher_OK
        def component(self):return [0,1,2]
        def cameras(self):return known_cameras()
        def workScale(self):return .8
    monkeypatch.setattr(cv2,'Stitcher_create',lambda *args:Stitcher())
    monkeypatch.setattr(geometry,'_sift_cameras',lambda *args:pytest.fail('successful ORB must not repeat feature extraction'))
    stitcher,cameras,indices,scale=estimate_cameras([np.zeros((240,320,3),np.uint8)]*3)
    assert stitcher is not None and len(cameras)==3 and indices==[0,1,2] and scale==.8


def test_sift_rejects_unrelated_textured_photographs():
    from photorecipelab.panorama_geometry import _sift_cameras
    rng=np.random.default_rng(38)
    unrelated=[rng.integers(0,255,(240,320,3),dtype=np.uint8) for _ in range(3)]
    with pytest.raises(ValueError,match='未连接全部照片'):
        _sift_cameras(unrelated,.5)


def test_crop_stage_is_exact_and_checks_saved_hashes(tmp_path):
    image=np.random.default_rng(2).integers(0,255,(80,160,3),dtype=np.uint8)
    mask=np.full((80,160),255,np.uint8)
    cv2.imwrite(str(tmp_path/'panorama_full.png'),image);cv2.imwrite(str(tmp_path/'panorama_valid_mask.png'),mask)
    receipt=preparation_receipt(tmp_path,'panorama_full.png',mask.shape)
    result=crop_confirmed(tmp_path,receipt,[8,10,120,60],tmp_path/'out','0123456789abcdef')
    np.testing.assert_array_equal(cv2.imread(str(tmp_path/'out/panorama.png')),image[10:70,8:128])
    assert result['panorama_crop']['geometry_recomputed'] is False
    cv2.imwrite(str(tmp_path/'panorama_full.png'),np.zeros_like(image))
    with pytest.raises(ValueError,match='已改变'):
        crop_confirmed(tmp_path,receipt,[8,10,120,60],tmp_path/'bad','0123456789abcdef')


@pytest.fixture
def pano_client(tmp_path,monkeypatch):
    api=importlib.import_module('photorecipelab.app')
    folder=tmp_path/'outputs';folder.mkdir()
    monkeypatch.setattr(api,'OUTPUTS',folder)
    monkeypatch.setattr(api,'JOBS',{});monkeypatch.setattr(api,'FUTURES',{})
    parent='0123456789abcdef';dest=folder/parent;dest.mkdir()
    image=np.random.default_rng(75).integers(0,255,(100,180,3),dtype=np.uint8)
    mask=np.full((100,180),255,np.uint8);mask[:8]=0;mask[:,:6]=0
    cv2.imwrite(str(dest/'panorama.png'),image);cv2.imwrite(str(dest/'panorama_valid_mask.png'),mask)
    receipt=preparation_receipt(dest,'panorama.png',mask.shape)
    state={'id':parent,'method':'panorama','name':'全景拼接','status':'finished',
        'result':{'panorama_preparation':receipt,'outputs':[]}}
    (dest/'job.json').write_text(json.dumps(state))
    yield TestClient(api.app),api,parent,image
    for future in list(api.FUTURES.values()):future.result(timeout=10)


def wait_job(client,job):
    for _ in range(100):
        state=client.get('/api/jobs/'+job).json()
        if state['status'] in {'finished','failed','cancelled'}:return state
        time.sleep(.01)
    pytest.fail('crop worker did not finish')


def test_crop_api_survives_restart_and_does_not_recompute_geometry(pano_client,monkeypatch):
    client,api,parent,image=pano_client
    import photorecipelab.panorama_geometry as geometry
    monkeypatch.setattr(geometry,'estimate_cameras',lambda *args:pytest.fail('must not repeat geometry'))
    response=client.post(f'/api/jobs/{parent}/panorama-crop',json={'rect':[9,12,150,75]})
    assert response.status_code==200,response.text
    job=response.json()['job_id'];state=wait_job(client,job)
    assert state['status']=='finished',state
    np.testing.assert_array_equal(cv2.imread(str(api.OUTPUTS/job/'panorama.png')),image[12:87,9:159])
    np.testing.assert_array_equal(cv2.imread(str(api.OUTPUTS/parent/'panorama.png')),image)
    # Retry uses the durable full panorama and identical confirmed coordinates.
    api.JOBS.clear()
    response=client.post(f'/api/jobs/{job}/retry')
    assert response.status_code==200,response.text
    assert wait_job(client,response.json()['job_id'])['status']=='finished'


@pytest.mark.parametrize('rect',[[0,0,30,30],[170,10,30,30],[6,8,10,20],[-1,8,30,30]])
def test_crop_api_rejects_invalid_geometry(pano_client,rect):
    client,_,parent,_=pano_client
    response=client.post(f'/api/jobs/{parent}/panorama-crop',json={'rect':rect})
    assert response.status_code==409,response.text


@pytest.mark.parametrize('rect',[[7.5,9,30,30],[True,9,30,30],[7,9,30]])
def test_crop_api_requires_integer_rectangle(pano_client,rect):
    client,_,parent,_=pano_client
    assert client.post(f'/api/jobs/{parent}/panorama-crop',json={'rect':rect}).status_code==422


def test_crop_api_rejects_modified_stage(pano_client):
    client,api,parent,_=pano_client
    (api.OUTPUTS/parent/'panorama_valid_mask.png').write_bytes(b'changed')
    response=client.post(f'/api/jobs/{parent}/panorama-crop',json={'rect':[9,12,150,75]})
    assert response.status_code==409 and '已改变' in response.json()['detail']


def test_crop_worker_checks_inputs_after_queueing(pano_client,monkeypatch):
    from concurrent.futures import Future
    client,api,parent,image=pano_client
    work=[]
    class Delayed:
        def submit(self,*args):work.append(args);return Future()
    monkeypatch.setattr(api,'EXECUTOR',Delayed())
    response=client.post(f'/api/jobs/{parent}/panorama-crop',json={'rect':[9,12,150,75]})
    job=response.json()['job_id']
    cv2.imwrite(str(api.OUTPUTS/parent/'panorama.png'),np.zeros_like(image))
    function,*args=work[0];function(*args)
    state=client.get('/api/jobs/'+job).json()
    assert state['status']=='failed' and '已改变' in state['error']
    assert not (api.OUTPUTS/job/'panorama.png').exists()


def test_crop_cancel_cleans_unpublished_outputs(pano_client,monkeypatch):
    client,api,parent,_=pano_client
    import photorecipelab.panorama_review as review
    original=review.crop_confirmed
    def cancelled(*args):
        output=original(*args)
        child=args[3].name
        api.JOBS[child]['cancel_requested']=True
        return output
    monkeypatch.setattr(review,'crop_confirmed',cancelled)
    response=client.post(f'/api/jobs/{parent}/panorama-crop',json={'rect':[9,12,150,75]})
    job=response.json()['job_id'];state=wait_job(client,job)
    assert state['status']=='cancelled'
    assert not (api.OUTPUTS/job/'panorama.png').exists()
    assert not (api.OUTPUTS/job/'manifest.json').exists()


def test_panorama_export_keeps_full_result_for_confirmed_crop(tmp_path):
    rng=np.random.default_rng(772);mosaic=rng.integers(10,240,(360,1000,3),dtype=np.uint8)
    paths=[]
    for i,x in enumerate((0,240,480)):
        path=tmp_path/f'{i}.png';cv2.imwrite(str(path),mosaic[:,x:x+520]);paths.append(path)
    result=run_workflow('panorama',paths,tmp_path/'out',max_edge=0,
                        parameters={'pano_confidence':.5,'pano_trim':'on'})
    assert {'panorama_full.png','panorama_valid_mask.png','panorama_crop_preview.jpg'}<=set(result['outputs'])
    report=json.loads((tmp_path/'out/panorama_report.json').read_text(encoding='utf8'))
    assert len(report['geometry']['cameras'])==3
    assert result['panorama_preparation']['full_image']=='panorama_full.png'
