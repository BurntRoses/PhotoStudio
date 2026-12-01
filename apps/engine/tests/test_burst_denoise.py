import importlib
import json
import time

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from photorecipelab.denoise_quality import denoise_burst,robust_burst_denoise,nlm_burst
from photorecipelab.denoise_review import export_confirmed
from photorecipelab.operations import run_workflow,WorkflowError
from photorecipelab.task_control import task_context,WorkflowCancelled


def burst(motion=False,colour=False,n=7):
    rng=np.random.default_rng(20261105);y,x=np.mgrid[:256,:384]
    base=np.stack([85+35*np.sin(x*.09)+15*np.cos(y*.04),100+18*np.cos(x*.05)+0*y,
                   130+20*np.sin(y*.08)+0*x],axis=2).astype(np.float32)
    images=[];truth=[];moving=np.zeros(base.shape[:2],bool)
    for i in range(n):
        clean=base.copy()
        if motion:
            region=np.s_[50:90,15+40*i:43+40*i];moving[region]=True
            if colour:clean[region]+=np.float32([80,0,-80*.114/.299])
            else:clean[region]=[215,170,35]
        truth.append(np.uint8(np.clip(clean+.5,0,255)))
        images.append(np.uint8(np.clip(clean+rng.normal(0,14,base.shape)+.5,0,255)))
    return images,truth,moving


@pytest.mark.parametrize('colour',[False,True])
def test_reference_pose_and_static_noise_against_known_truth(colour):
    images,truth,moving=burst(True,colour);before=[im.copy() for im in images]
    output,rejection,support,report=denoise_burst(images)
    reference=3
    error=(output.astype(float)-truth[reference])**2
    single=(images[reference].astype(float)-truth[reference])**2
    assert error[~moving].mean()<single[~moving].mean()*.18
    assert error[moving].mean()<single[moving].mean()*.42
    assert report['reference_index']==3 and not report['excluded_frames']
    assert support.dtype==np.uint16 and support.min()>=256 and support.max()<=7*256
    assert rejection.any()
    for old,new in zip(before,images):np.testing.assert_array_equal(old,new)


def test_two_frames_preserve_reference_object_instead_of_double_pose():
    base=np.full((96,144,3),90,np.uint8);images=[base.copy(),base.copy()]
    images[0][20:40,20:40]=[220,160,40]
    images[1][20:40,70:90]=[220,160,40]
    output,_,report=robust_burst_denoise(images,reference_index=1)
    np.testing.assert_array_equal(output[25:35,25:35],base[25:35,25:35])
    np.testing.assert_array_equal(output[25:35,75:85],images[1][25:35,75:85])
    assert report['reference_selection']=='selected'


def test_identical_clipped_frames_and_effective_count():
    image=np.zeros((80,96,3),np.uint8);image[:,48:]=255
    output,rejection,support,report=denoise_burst([image]*5)
    np.testing.assert_array_equal(output,image)
    assert not rejection.any() and np.all(support==5*256)
    assert not report['excluded_frames']


def test_exposure_mismatch_is_excluded_without_changing_reference_colour():
    image=np.full((80,96,3),90,np.uint8)
    output,_,_,report=denoise_burst([image,image+30,image],reference_index=0)
    assert report['excluded_frames']==[1] and report['warnings']
    np.testing.assert_array_equal(output,image)


def test_high_frequency_detail_is_not_spatially_blurred():
    y,x=np.mgrid[:192,:256];truth=np.repeat((110+25*((x%2)*2-1))[...,None],3,axis=2).astype(np.uint8)
    rng=np.random.default_rng(27)
    images=[np.uint8(np.clip(truth.astype(float)+rng.normal(0,8,truth.shape)+.5,0,255)) for _ in range(7)]
    output,_,_,_=denoise_burst(images)
    amplitude=output[:,1::2].astype(float).mean()-output[:,::2].astype(float).mean()
    assert 48<amplitude<52
    assert np.mean((output.astype(float)-truth)**2)<12


def test_stripe_halo_matches_full_height_and_has_no_seam(monkeypatch):
    module=importlib.import_module('photorecipelab.denoise_quality')
    images,_,_=burst(True)
    tiled=denoise_burst(images)
    monkeypatch.setattr(module,'_STRIPE_ROWS',images[0].shape[0])
    full=denoise_burst(images)
    for a,b in zip(tiled[:3],full[:3]):
        assert np.max(np.abs(a.astype(int)-b.astype(int)))<=1


def masked_burst():
    rng=np.random.default_rng(20261107)
    truth=np.full((149,217,3),16,np.uint8)
    images=[np.uint8(np.clip(truth.astype(float)+rng.normal(0,7,truth.shape)+.5,0,255)) for _ in range(7)]
    masks=[]
    for i in range(7):
        mask=np.full(truth.shape[:2],255,np.uint8)
        if i!=3:
            mask[:,:14]=0;mask[117:135,78:101]=0
            images[i][mask==0]=0
        masks.append(mask)
    return images,masks


def test_dark_padding_never_counts_as_measurement_and_real_black_still_counts():
    images,masks=masked_burst()
    output,_,support,report=denoise_burst(images,valid_masks=masks)
    np.testing.assert_array_equal(output[:,:17],images[3][:,:17])
    assert np.all(support[:,:17]==256)
    np.testing.assert_array_equal(output[114:138,75:104],images[3][114:138,75:104])
    assert report['geometric_valid_fraction'][3]==1 and min(report['geometric_valid_fraction'])<1
    # Unmasked black pixels are actual observations, including clipped blacks.
    black=np.zeros((80,96,3),np.uint8)
    assert np.all(denoise_burst([black]*5)[2]==5*256)
    # Values outside support cannot affect even the fitted noise or weights.
    rng=np.random.default_rng(12)
    changed=[im.copy() for im in images]
    for im,mask in zip(changed,masks):im[mask==0]=rng.integers(0,256,(np.count_nonzero(mask==0),3),dtype=np.uint8)
    again=denoise_burst(changed,valid_masks=masks)
    for old,new in zip((output,support),(again[0],again[2])):np.testing.assert_array_equal(old,new)


def test_masked_stripes_match_whole_image_and_full_masks_preserve_default(monkeypatch):
    module=importlib.import_module('photorecipelab.denoise_quality')
    images,masks=masked_burst()
    tiled=denoise_burst(images,valid_masks=masks)
    monkeypatch.setattr(module,'_STRIPE_ROWS',1000)
    full=denoise_burst(images,valid_masks=masks)
    for a,b in zip(tiled[:3],full[:3]):np.testing.assert_allclose(a,b,atol=1)
    for a,b in zip(denoise_burst(images)[:3],denoise_burst(images,valid_masks=[masks[3]]*7)[:3]):
        np.testing.assert_array_equal(a,b)


@pytest.mark.parametrize('backend',[denoise_burst,nlm_burst])
def test_invalid_mask_contract_and_reference(backend):
    images,masks=masked_burst()
    for bad in [masks[:2],[np.zeros((3,4),np.uint8)]*7,
                [np.full(images[0].shape[:2],1,np.uint8)]*7]:
        with pytest.raises(ValueError,match='掩膜'):backend(images,valid_masks=bad)
    masks[3][:,0]=0
    with pytest.raises(ValueError,match='参考帧含配准无效'):backend(images,valid_masks=masks)


def test_nlm_rejects_padding_before_native_call(monkeypatch):
    images,masks=masked_burst()
    def forbidden(*a,**kw):raise AssertionError('must not call NLM on padding')
    monkeypatch.setattr(cv2,'fastNlMeansDenoisingColoredMulti',forbidden)
    with pytest.raises(ValueError,match='公共有效裁切'):nlm_burst(images,valid_masks=masks)


def test_missing_overlap_is_not_an_identical_frame():
    image=np.zeros((80,96,3),np.uint8)
    output,_,support,report=denoise_burst([image]*3,valid_masks=[np.zeros((80,96),np.uint8),None,None])
    assert report['excluded_frames']==[0]
    np.testing.assert_array_equal(output,image)
    assert np.all(support==2*256)


def test_direct_selected_reference_geometry_and_coverage_receipt(tmp_path,monkeypatch):
    from photorecipelab import operations
    from photorecipelab.decode_cache import cache_context
    rng=np.random.default_rng(20261107);paths=[]
    images=[rng.integers(30,210,(96,160,3),dtype=np.uint8) for _ in range(3)]
    for i,image in enumerate(images):
        path=tmp_path/f'{i}.png';cv2.imwrite(str(path),image);paths.append(path)
    calls=[]
    def align(ref,current,mode):
        calls.append(ref)
        out=current.copy();out[:,:14]=0
        mask=np.full(ref.shape[:2],255,np.uint8);mask[:,:14]=0
        return out,mask,{'method':'test','coverage':.9125}
    monkeypatch.setattr('photorecipelab.advanced._align_pair',align)
    with cache_context(tmp_path/'private/decoded8'):
        for attempt in range(2):
            folder=tmp_path/f'out{attempt}'
            result=run_workflow('denoise',paths,folder,auto_crop=False,max_edge=0,
                parameters={'denoise_reference_frame':0,'denoise_stage':'preview'})
            report=json.loads((folder/'denoise_report.json').read_text())
            assert report['geometry']['reference_index']==0 and report['reference_selection']=='selected'
            assert report['geometry']['geometry_cache_hit']==bool(attempt)
            coverage=cv2.imread(str(folder/'denoise_coverage.tiff'),cv2.IMREAD_UNCHANGED)
            assert np.all(coverage[:,:14]==1) and np.all(coverage[:,14:]==3)
            ref=cv2.imread(str(folder/'denoise_reference.png'))
            np.testing.assert_array_equal(ref,images[0])
            assert 'denoise_coverage.tiff' in result['denoise_preparation']['hashes']
            confirmed=tmp_path/f'confirmed{attempt}'
            export_confirmed(folder,result['denoise_preparation'],confirmed,'source')
            assert (confirmed/'denoised.png').read_bytes()==(folder/'denoise_candidate.png').read_bytes()
            (folder/'denoise_coverage.tiff').write_bytes(b'changed')
            with pytest.raises(ValueError,match='已改变'):
                export_confirmed(folder,result['denoise_preparation'],tmp_path/'bad','source')
    assert len(calls)==2
    for ref in calls:np.testing.assert_array_equal(ref,images[0])
    with pytest.raises(WorkflowError,match='公共有效裁切'):
        run_workflow('denoise',paths,tmp_path/'nlm',auto_crop=False,max_edge=0,parameters={'denoise_backend':'nlm'})


@pytest.mark.parametrize('index',[-2,7,1.5,True,float('nan')])
def test_invalid_reference(index):
    images,_,_=burst()
    with pytest.raises(ValueError):denoise_burst(images,reference_index=index)


@pytest.mark.parametrize('images',[
    [np.zeros((16,16),np.uint8)]*2,[np.zeros((16,16,3),np.uint16)]*2,
    [np.zeros((16,16,3),np.uint8)],
    [np.zeros((16,16,3),np.uint8),np.zeros((17,16,3),np.uint8)]])
def test_invalid_image_contract(images):
    with pytest.raises(ValueError):denoise_burst(images)


def test_cancel_at_cooperative_checkpoint():
    images,_,_=burst()
    def cancel(message):raise WorkflowCancelled()
    with task_context(cancel),pytest.raises(WorkflowCancelled):denoise_burst(images)


@pytest.mark.parametrize('reference',[0,3,6])
def test_nlm_tiling_matches_full_opencv_at_seams_and_edge_references(reference):
    images,_,_=burst(True)
    images=[im[:149,:217].copy() for im in images];before=[im.copy() for im in images]
    output,difference,support,report=nlm_burst(images,reference_index=reference,tile_size=64)
    order=report['selected_frames'];assert order[3]==reference
    direct=cv2.fastNlMeansDenoisingColoredMulti([images[i] for i in order],3,7,None,10,10,7,21)
    np.testing.assert_array_equal(output,direct)
    assert support is None and difference.shape==output.shape[:2]
    for old,new in zip(before,images):np.testing.assert_array_equal(old,new)


def test_nlm_selects_nearest_odd_window_excludes_exposure_and_reduces_noise():
    rng=np.random.default_rng(79);truth=np.full((80,96,3),110,np.uint8)
    images=[np.uint8(np.clip(truth.astype(float)+rng.normal(0,14,truth.shape),0,255)) for _ in range(10)]
    images[2]=np.full_like(truth,170)
    output,_,_,report=nlm_burst(images,reference_index=0)
    assert report['temporal_window']==7 and report['selected_frames']==[1,3,4,0,5,6,7]
    assert report['excluded_frames']==[2] and report['unused_frames']==[2,8,9]
    assert np.mean((output.astype(float)-truth)**2)<np.mean((images[0].astype(float)-truth)**2)*.2
    for count,window in [(3,3),(4,3),(5,5),(6,5)]:
        assert nlm_burst([truth]*count)[-1]['temporal_window']==window
    with pytest.raises(ValueError,match='至少三张'):nlm_burst([truth,truth,truth+40])


@pytest.mark.parametrize('strength',[0,21,float('nan'),float('inf')])
def test_nlm_invalid_strength(strength):
    with pytest.raises(ValueError,match='强度'):nlm_burst([np.full((80,96,3),90,np.uint8)]*3,strength=strength)


def test_nlm_cancel_between_tiles_and_native_failure(tmp_path,monkeypatch):
    image=np.full((80,96,3),90,np.uint8)
    def cancel(message):
        if '分块' in message:raise WorkflowCancelled()
    with task_context(cancel),pytest.raises(WorkflowCancelled):nlm_burst([image]*3)
    def fail(*a,**kw):raise cv2.error('native failure')
    monkeypatch.setattr(cv2,'fastNlMeansDenoisingColoredMulti',fail)
    paths=[]
    for i in range(3):
        path=tmp_path/f'{i}.png';cv2.imwrite(str(path),image);paths.append(path)
    with pytest.raises(WorkflowError,match='NLM 降噪失败'):
        run_workflow('denoise',paths,tmp_path/'out',auto_align=False,parameters={'denoise_backend':'nlm'})


@pytest.fixture(params=['reference','nlm'])
def preview(tmp_path,request):
    images,_,_=burst(True);paths=[]
    for index,image in enumerate(images):
        path=tmp_path/f'{index}.png';cv2.imwrite(str(path),image);paths.append(path)
    folder=tmp_path/'preview'
    result=run_workflow('denoise',paths,folder,auto_align=False,parameters={'denoise_stage':'preview',
        'denoise_reference_frame':3,'denoise_backend':request.param})
    if request.param=='nlm':
        assert 'denoise_support.tiff' not in result['outputs'] and 'rejection_map.png' not in result['outputs']
        assert set(result['denoise_preparation']['hashes'])=={
            'denoise_candidate.png','denoise_reference.png','denoise_preview.jpg','denoise_report.json','denoise_difference.png'}
    return paths,folder,result


def test_preview_confirmation_preserves_exact_file_without_reprocessing(preview,tmp_path,monkeypatch):
    paths,folder,result=preview
    expected=(folder/'denoise_candidate.png').read_bytes()
    assert 'denoised.png' not in result['outputs'] and result['outputs'][0]=='denoise_preview.jpg'
    for path in paths:path.unlink()
    def forbidden(*a,**kw):raise AssertionError('must not recompute')
    monkeypatch.setattr('photorecipelab.denoise_quality.denoise_burst',forbidden)
    monkeypatch.setattr('photorecipelab.denoise_quality.nlm_burst',forbidden)
    data=export_confirmed(folder,result['denoise_preparation'],tmp_path/'confirmed','test')
    assert (tmp_path/'confirmed/denoised.png').read_bytes()==expected
    assert data['denoise_confirmation']['denoise_recomputed'] is False
    diagnostic='denoise_support.tiff' if (folder/'denoise_support.tiff').exists() else 'denoise_difference.png'
    (folder/diagnostic).write_bytes(b'changed')
    with pytest.raises(ValueError,match='已改变'):export_confirmed(folder,result['denoise_preparation'],tmp_path/'bad','test')


def test_invalid_reference_fails_before_decode(tmp_path,monkeypatch):
    def forbidden(*a,**kw):raise AssertionError('must not decode')
    monkeypatch.setattr('photorecipelab.operations._load_all',forbidden)
    for value in [3,1.5]:
        with pytest.raises(WorkflowError,match='参考帧'):
            run_workflow('denoise',[tmp_path/'a',tmp_path/'b',tmp_path/'c'],tmp_path/'out',parameters={'denoise_reference_frame':value})


def wait(client,job):
    for _ in range(200):
        state=client.get('/api/jobs/'+job).json()
        if state['status'] in {'finished','failed','cancelled'}:return state
        time.sleep(.01)
    pytest.fail('denoise confirmation worker did not finish')


def test_api_confirmation_restart_retry_and_origin(preview,tmp_path,monkeypatch):
    _,folder,result=preview;api=importlib.import_module('photorecipelab.app')
    monkeypatch.setattr(api,'OUTPUTS',tmp_path)
    monkeypatch.setattr(api,'JOBS',{});monkeypatch.setattr(api,'FUTURES',{})
    parent='0123456789abcdef';folder.rename(tmp_path/parent)
    (tmp_path/parent/'job.json').write_text(json.dumps({'id':parent,'method':'denoise','status':'finished','result':result}))
    client=TestClient(api.app);url=f'/api/jobs/{parent}/denoise-export'
    assert client.post(url,json={},headers={'Origin':'https://elsewhere.example'}).status_code==403
    response=client.post(url,json={});assert response.status_code==200,response.text
    job=response.json()['job_id'];state=wait(client,job)
    assert state['status']=='finished',state
    assert state['result']['denoise_confirmation']['reference_index']==3
    api.JOBS.clear()
    retry=client.post(f'/api/jobs/{job}/retry');assert retry.status_code==200,retry.text
    assert wait(client,retry.json()['job_id'])['status']=='finished'
    (tmp_path/parent/'denoise_candidate.png').write_bytes(b'changed')
    assert client.post(url,json={}).status_code==409
    for future in list(api.FUTURES.values()):future.result(timeout=10)
