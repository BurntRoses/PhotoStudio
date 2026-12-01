"""Registration support is independent of black photographic content."""
import importlib
import json
import time
import zipfile

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from photorecipelab import hdr_quality as hdr
from photorecipelab.hdr_review import fuse_confirmed
from photorecipelab.operations import WorkflowError,run_workflow
from photorecipelab.task_control import WorkflowCancelled,task_context


def scene(kind='border'):
    y,x=np.mgrid[:129,:193]
    base=np.stack([45+x*.6+7*np.sin(y/5),55+x*.6+11*np.cos(x/9),70+x*.6+y*.2],axis=2)
    images=[np.uint8(np.clip(base*factor,0,255)) for factor in [.7,1.,1.4]]
    for i,image in enumerate(images):image[35:65,15+55*i:40+55*i]=[190,65,120]
    masks=[np.full((129,193),255,np.uint8),None,np.full((129,193),255,np.uint8)]
    if kind=='border':masks[0][:,:23]=0;masks[2][:,-27:]=0
    elif kind=='hole':masks[0][30:75,40:90]=0;masks[2][60:90,110:160]=0
    else:masks[0][:]=0;masks[2][:]=0
    return images,masks


@pytest.mark.parametrize('kind',['border','hole','empty'])
@pytest.mark.parametrize('threshold',[0.,.1,.5])
def test_unknown_values_do_not_change_motion_valid_preparation_or_result(kind,threshold):
    images,masks=scene(kind);rng=np.random.default_rng(23)
    a=[im.copy() for im in images];b=[im.copy() for im in images]
    for im,changed,mask in zip(a,b,masks):
        if mask is not None:im[mask==0]=0;changed[mask==0]=rng.integers(0,256,(np.sum(mask==0),3),dtype=np.uint8)
    pa,ma,ra=hdr.prepare_exposure(a,valid_masks=masks,ghost_threshold=threshold)
    pb,mb,rb=hdr.prepare_exposure(b,valid_masks=masks,ghost_threshold=threshold)
    np.testing.assert_array_equal(ma,mb);assert ra==rb
    assert ra['reference_index']==1 and ra['automatic_reference_candidates']==[1]
    for im,changed,mask in zip(pa,pb,masks):
        if mask is None:np.testing.assert_array_equal(im,changed)
        else:np.testing.assert_array_equal(im[mask>0],changed[mask>0])
    np.testing.assert_array_equal(hdr.render_exposure(pa,valid_masks=masks),hdr.render_exposure(pb,valid_masks=masks))


@pytest.mark.parametrize('code',[0,17,150,255])
@pytest.mark.parametrize('kind',['border','hole'])
def test_constant_scene_has_no_false_motion_or_dark_halo(code,kind):
    masks=scene(kind)[1];images=[np.full((129,193,3),code,np.uint8) for _ in masks]
    for image,mask in zip(images,masks):
        if mask is not None:image[mask==0]=255-code
    result,motion,_=hdr.exposure_fusion(images,valid_masks=masks)
    np.testing.assert_array_equal(result,np.full_like(result,code));assert not motion.any()


def test_motion_at_first_observed_column_is_not_eroded_away():
    from test_hdr_quality import bracket
    images,_,_=bracket('clipped')
    mask=np.full(images[0].shape[:2],255,np.uint8);mask[:,:32]=0;images[0][mask==0]=0
    _,motion,_=hdr.prepare_exposure(images,reference_index=1,valid_masks=[mask,None,None])
    assert np.all(motion[94:126,32:36]==255)


@pytest.mark.parametrize('shape',[(1,7),(3,2),(31,17),(129,193)])
def test_supported_mertens_equations_match_native_on_full_observations(shape):
    rng=np.random.default_rng(94)
    images=[rng.integers(0,256,(*shape,3),dtype=np.uint8) for _ in range(3)]
    expected=hdr.render_exposure(images)
    actual=hdr._render_supported(images,[None]*len(images))
    difference=np.abs(actual.astype(int)-expected.astype(int))
    assert difference.max()<=1 and difference.mean()<.002


def test_full_masks_use_existing_native_path_and_keep_diagnostics(monkeypatch):
    images,_=scene();full=np.full(images[0].shape[:2],255,np.uint8)
    expected,mask,report=hdr.exposure_fusion(images)
    def forbidden(*args):raise AssertionError('complete inputs must use native Mertens')
    monkeypatch.setattr(hdr,'_render_supported',forbidden)
    actual,other,info=hdr.exposure_fusion(images,valid_masks=[full]*3)
    assert np.abs(actual.astype(int)-expected.astype(int)).max()<=1
    np.testing.assert_array_equal(mask,other);assert report==info


@pytest.mark.parametrize('kind',['count','dtype','shape','codes','no_complete','partial_reference'])
def test_invalid_support_is_rejected(kind):
    images,masks=scene();reference=-1
    if kind=='count':masks=masks[:1]
    elif kind=='dtype':masks[0]=masks[0].astype(bool)
    elif kind=='shape':masks[0]=masks[0][:-1]
    elif kind=='codes':masks[0][0,0]=1
    elif kind=='no_complete':masks[1]=masks[0]
    else:reference=0
    with pytest.raises(ValueError):hdr.prepare_exposure(images,valid_masks=masks,reference_index=reference)


@pytest.mark.parametrize('phase',['测量有效曝光权重','融合有效曝光 2/3','融合曝光颜色通道 2/3'])
def test_masked_fusion_can_be_cancelled(phase):
    images,masks=scene()
    def cancel(message):
        if message==phase:raise WorkflowCancelled()
    with task_context(cancel),pytest.raises(WorkflowCancelled):hdr.render_exposure(images,valid_masks=masks)


@pytest.fixture
def preview(tmp_path,monkeypatch):
    from photorecipelab import operations as ops
    images,masks=scene();paths=[];seen=[]
    for i,image in enumerate(images):
        path=tmp_path/f'{i}.png';assert cv2.imwrite(str(path),image);paths.append(path)
    def load(*args,**kwargs):
        assert kwargs['with_masks'] is True
        seen.append(kwargs)
        return images,{'aligned':True,'cropped':False,'reference_index':1},masks
    monkeypatch.setattr(ops,'_load_all',load)
    folder=tmp_path/'preview'
    data=run_workflow('hdr_fusion',paths,folder,max_edge=0,auto_crop=False,parameters={'hdr_stage':'preview'})
    assert seen and data['hdr_preparation']['version']==2
    coverage=cv2.imread(str(folder/'hdr_coverage.tiff'),cv2.IMREAD_UNCHANGED)
    expected=np.full(images[0].shape[:2],3,np.uint16)
    for mask in masks:
        if mask is not None:expected-=np.uint16(mask==0)
    np.testing.assert_array_equal(coverage,expected)
    return paths,folder,data,images,masks


def test_confirmation_uses_frozen_pixels_masks_and_coverage(preview,tmp_path,monkeypatch):
    paths,folder,data,images,masks=preview
    prepared,_,_=hdr.prepare_exposure(images,valid_masks=masks)
    expected=hdr.render_exposure(prepared,valid_masks=masks)
    with zipfile.ZipFile(folder/'hdr_masks.zip') as archive:
        for index in [0,2]:np.testing.assert_array_equal(masks[index],cv2.imdecode(np.frombuffer(archive.read(f'{index:04d}.png'),np.uint8),cv2.IMREAD_UNCHANGED))
    for path in paths:path.unlink()
    def forbidden(*args,**kwargs):raise AssertionError('confirmation must not prepare original sources')
    monkeypatch.setattr(hdr,'prepare_exposure',forbidden)
    monkeypatch.setattr('photorecipelab.operations.read_image',forbidden)
    result=fuse_confirmed(folder,data['hdr_preparation'],tmp_path/'confirmed','source')
    np.testing.assert_array_equal(cv2.imread(str(tmp_path/'confirmed/fusion.png')),expected)
    assert (folder/'hdr_coverage.tiff').read_bytes()==(tmp_path/'confirmed/hdr_coverage.tiff').read_bytes()
    assert 'hdr_coverage.tiff' in result['outputs']


@pytest.mark.parametrize('name',['hdr_masks.zip','hdr_coverage.tiff'])
def test_confirmation_rejects_changed_geometry(preview,tmp_path,name):
    _,folder,data,_,_=preview;(folder/name).write_bytes(b'changed')
    with pytest.raises(ValueError,match='已改变'):fuse_confirmed(folder,data['hdr_preparation'],tmp_path/'bad','source')


def test_masked_native_failure_keeps_workflow_error_contract(preview,tmp_path,monkeypatch):
    paths,_,_,_,_=preview
    def broken(*args,**kwargs):raise cv2.error('native pyramid failure')
    monkeypatch.setattr(cv2,'pyrDown',broken)
    with pytest.raises(WorkflowError,match='Mertens'):
        run_workflow('hdr_fusion',paths,tmp_path/'failed',auto_crop=False)


def test_explicit_exposure_reference_controls_registration(tmp_path,monkeypatch):
    from photorecipelab import operations as ops
    images,_=scene();seen=[]
    def load(*args,**kwargs):
        seen.append(kwargs)
        return images,{'aligned':True,'cropped':False,'reference_index':0},[None]*3
    monkeypatch.setattr(ops,'_load_all',load)
    run_workflow('hdr_fusion',[tmp_path/str(i) for i in range(3)],tmp_path/'out',max_edge=1600,
        parameters={'hdr_stage':'preview','hdr_reference_frame':0})
    assert seen[0]['reference_index']==0 and seen[0]['with_masks']


def test_api_v2_restart_retry_origin_and_mask_tamper(preview,tmp_path,monkeypatch):
    _,folder,data,_,_=preview;api=importlib.import_module('photorecipelab.app')
    monkeypatch.setattr(api,'OUTPUTS',tmp_path)
    monkeypatch.setattr(api,'JOBS',{});monkeypatch.setattr(api,'FUTURES',{})
    parent='0123456789abcdef';folder.rename(tmp_path/parent)
    (tmp_path/parent/'job.json').write_text(json.dumps({'id':parent,'method':'hdr_fusion','status':'finished','result':data}))
    client=TestClient(api.app);url=f'/api/jobs/{parent}/hdr-fusion'
    assert client.post(url,json={},headers={'Origin':'https://elsewhere.example'}).status_code==403
    def wait(job):
        for _ in range(300):
            state=client.get('/api/jobs/'+job).json()
            if state['status'] in {'finished','failed','cancelled'}:return state
            time.sleep(.01)
        pytest.fail('HDR confirmation did not finish')
    response=client.post(url,json={});assert response.status_code==200,response.text
    child=response.json()['job_id'];state=wait(child);assert state['status']=='finished',state
    api.JOBS.clear()
    retry=client.post(f'/api/jobs/{child}/retry');assert retry.status_code==200,retry.text
    retried=retry.json()['job_id'];assert wait(retried)['status']=='finished'
    assert (tmp_path/child/'fusion.png').read_bytes()==(tmp_path/retried/'fusion.png').read_bytes()
    (tmp_path/parent/'hdr_masks.zip').write_bytes(b'changed')
    assert client.post(url,json={}).status_code==409
    for future in list(api.FUTURES.values()):future.result(timeout=10)
