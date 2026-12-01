"""Missing warp observations must not become black background evidence."""
import importlib
import json

import numpy as np
import pytest
import tifffile
from fastapi.testclient import TestClient

from photorecipelab.background_quality import estimate_background, _temporal_noise, DiskFrame
from photorecipelab.background_review import export_confirmed, reviewed_candidate
from photorecipelab.image_io import imread, imwrite
from photorecipelab.operations import run_workflow, _warp_with_mask
from photorecipelab.task_control import task_context, WorkflowCancelled


def observations():
    rng=np.random.default_rng(20261108)
    frames=[rng.integers(0,256,(19,31,3),dtype=np.uint8) for _ in range(6)]
    masks=[]
    for i in range(6):
        mask=np.uint8(rng.random((19,31))>.3)*255
        mask[:,0]=0;mask[:,1]=255 if i==3 else 0
        masks.append(mask)
    return frames,masks


@pytest.mark.parametrize('mode',['robust','medoid','median'])
def test_valid_only_reduction_matches_independent_pixel_oracle(mode):
    frames,masks=observations()
    result,occupancy,agreement,report,support=estimate_background(frames,valid_masks=masks,
        mode=mode,noise_model='fixed',return_support=True,stripe=4)
    for y in range(19):
        for x in range(31):
            samples=np.array([f[y,x] for f,m in zip(frames,masks) if m[y,x]],np.float64)
            count=len(samples)
            if not count:
                assert not result[y,x].any() and support[y,x]==0
                assert occupancy[y,x]==agreement[y,x]==0
                continue
            centre=np.median(samples,axis=0)
            distance=np.max(np.abs(samples-centre),axis=1)
            near=np.count_nonzero(distance<=24)
            assert agreement[y,x]==int(near/count*255+.5)
            assert occupancy[y,x]==int((1-near/count)*255+.5)
            if mode=='median':candidate=centre;effective=np.nan
            elif mode=='medoid':
                candidate=samples[np.argmin(np.sum(np.abs(samples-centre),axis=1))];effective=1
            else:
                cutoff=np.clip(3.5*np.median(np.abs(samples-centre))/.67448975,2.5,24)
                weights=np.maximum(0,1-(distance/cutoff)**2)**2
                if weights.sum()<1e-6:
                    candidate=samples[np.argmin(np.sum(np.abs(samples-centre),axis=1))];effective=1
                else:
                    candidate=np.sum(samples*weights[:,None],axis=0)/weights.sum()
                    effective=weights.sum()**2/np.sum(weights**2)
            np.testing.assert_array_equal(result[y,x],np.uint8(candidate+.5))
            np.testing.assert_allclose(support[y,x],effective,atol=1e-5)
    assert report['geometric_coverage_range']==[0,6]
    assert report['unobserved_area_fraction']>0


@pytest.mark.parametrize('mode',['robust','medoid','median'])
@pytest.mark.parametrize('noise_model',['adaptive','fixed'])
def test_invalid_rgb_values_cannot_change_any_result_or_noise(mode,noise_model):
    frames,masks=observations();before=[im.copy() for im in frames]
    a=estimate_background(frames,valid_masks=masks,mode=mode,noise_model=noise_model,return_support=True)
    altered=[f.copy() for f in frames];rng=np.random.default_rng(14)
    for frame,mask in zip(altered,masks):frame[mask==0]=rng.integers(0,256,(np.count_nonzero(mask==0),3),dtype=np.uint8)
    b=estimate_background(altered,valid_masks=masks,mode=mode,noise_model=noise_model,return_support=True)
    for i in [0,1,2,4]:np.testing.assert_array_equal(a[i],b[i])
    assert a[3]==b[3]
    for old,frame in zip(before,frames):np.testing.assert_array_equal(old,frame)


@pytest.mark.parametrize('mode',['robust','medoid','median'])
def test_white_masks_preserve_unmasked_results_and_report(mode):
    frames,_=observations();white=np.full(frames[0].shape[:2],255,np.uint8)
    a=estimate_background(frames,mode=mode,return_support=True)
    b=estimate_background(frames,valid_masks=[white,None]*3,mode=mode,return_support=True)
    for i in [0,1,2,4]:np.testing.assert_array_equal(a[i],b[i])
    assert a[3]==b[3]


@pytest.mark.parametrize('mode',['robust','medoid','median'])
def test_black_content_and_single_real_observation_are_preserved(mode):
    frames=[np.full((20,30,3),(40,120,200),np.uint8) for _ in range(5)]
    for frame in frames:frame[4:10,12:20]=0
    masks=[np.full((20,30),255,np.uint8) for _ in frames]
    for i in [0,1,3,4]:masks[i][:,:8]=0;frames[i][:,:8]=255
    out,occ,agreement,_,support=estimate_background(frames,valid_masks=masks,mode=mode,return_support=True)
    np.testing.assert_array_equal(out,frames[2])
    assert not occ.any() and np.all(agreement==255)
    if mode=='robust':assert np.all(support[:,:8]==1) and np.all(support[:,8:]==5)
    elif mode=='medoid':assert np.all(support==1)
    else:assert np.isnan(support).all()


def test_noise_requires_both_complete_native_footprints_and_skips_missing_pairs():
    rng=np.random.default_rng(35)
    frames=[rng.integers(0,256,(31,53,3),dtype=np.uint8) for _ in range(5)]
    masks=[np.full((31,53),255,np.uint8) for _ in frames]
    masks[0][:,:11]=0;masks[1][8:16,21:29]=0;masks[2][:]=0
    sigma,pairs=_temporal_noise(frames,masks)
    ys=np.unique(np.linspace(2,28,12).astype(int));samples=[]
    for y in ys:
        for x in range(2,51):
            if not all(np.all(mask[y-1:y+2,x-1:x+2]) for mask in masks[:2]):continue
            delta=frames[0][y-1:y+2,x-1:x+2].astype(float)-frames[1][y-1:y+2,x-1:x+2]
            samples.extend(np.sum(delta*np.outer([1,-2,1],[1,-2,1])[:,:,None],axis=(0,1)))
    samples=np.array(samples);samples-=np.median(samples)
    expected=np.median(np.abs(samples))/(6*np.sqrt(2)*.67448975)
    assert pairs[1] is None
    np.testing.assert_allclose([sigma,pairs[0]],[expected,expected],rtol=1e-7)


def test_no_overlapping_noise_samples_are_reported_unavailable():
    frames=[np.full((20,30,3),100,np.uint8) for _ in range(3)]
    masks=[np.zeros((20,30),np.uint8),None,None]
    out=estimate_background(frames,valid_masks=masks)
    assert out[3]['pair_temporal_noise_sigma_codes']==[None]
    assert out[3]['temporal_noise_sigma_codes'] is None
    assert out[3]['robust_cutoff_cap_codes']==24


@pytest.mark.parametrize('mode',['robust','medoid','median'])
def test_disk_and_one_row_scratch_match_arrays_with_holes(tmp_path,monkeypatch,mode):
    from photorecipelab import background_quality as module
    frames,masks=observations();path=tmp_path/'frames.dat'
    with path.open('wb') as stream:
        for frame in frames:frame.tofile(stream)
    disk=[DiskFrame(path,i,frames[0].shape) for i in range(6)]
    a=estimate_background(frames,valid_masks=masks,mode=mode,return_support=True)
    monkeypatch.setattr(module,'SCRATCH_BYTES',1)
    b=estimate_background(disk,valid_masks=masks,mode=mode,return_support=True)
    for i in [0,1,2,4]:np.testing.assert_array_equal(a[i],b[i])
    assert b[3]['row_stripe']==1


@pytest.mark.parametrize('bad',[[],[None],[np.zeros((19,30),np.uint8)]*6,
    [np.ones((19,31),np.uint8)]*6,[np.zeros((19,31),np.float32)]*6,[1]*6])
def test_invalid_geometry_masks_fail(bad):
    with pytest.raises(ValueError,match='掩膜'):estimate_background(observations()[0],valid_masks=bad)


def test_masked_reducer_can_cancel():
    def stop(message):
        if message and '背景条带' in message:raise WorkflowCancelled()
    frames,masks=observations()
    with task_context(stop),pytest.raises(WorkflowCancelled):estimate_background(frames,valid_masks=masks)


@pytest.fixture
def masked_preview(tmp_path,monkeypatch):
    from photorecipelab import operations
    source=np.full((50,70,3),(20,120,200),np.uint8);source[15:30,20:35]=0
    frames=[];masks=[];paths=[]
    for i,dx in enumerate([-8,-6,0,5,8]):
        image,mask=_warp_with_mask(source,np.float32([[1,0,dx],[0,1,0]]),(70,50),inverse=False)
        frames.append(image);masks.append(mask)
        path=tmp_path/f'{i}.png';assert imwrite(path,source);paths.append(path)
    def loader(*args,**kwargs):
        assert kwargs['with_masks'] is True
        return frames,{'aligned':True,'reference_index':2,'cropped':False},masks
    monkeypatch.setattr(operations,'_load_all',loader)
    folder=tmp_path/'preview'
    data=run_workflow('median',paths,folder,0,auto_align=True,auto_crop=False,parameters={'background_stage':'preview'})
    expected=estimate_background(frames,valid_masks=masks,return_support=True)
    np.testing.assert_array_equal(imread(folder/'background_candidate.png'),expected[0])
    coverage=np.sum(np.stack(masks)>0,axis=0,dtype=np.uint16)
    np.testing.assert_array_equal(tifffile.imread(folder/'background_coverage.tiff'),coverage)
    assert data['background_preparation']['version']==2
    assert 'background_coverage.tiff' in data['outputs']
    return folder,data


def test_v2_confirmation_copies_coverage_and_rejects_changed_evidence(masked_preview,tmp_path,monkeypatch):
    folder,data=masked_preview
    def forbidden(*a,**kw):raise AssertionError('no decoding or reduction during confirmation')
    monkeypatch.setattr('photorecipelab.operations.read_image',forbidden)
    monkeypatch.setattr('photorecipelab.background_quality.estimate_background',forbidden)
    out=export_confirmed(folder,data['background_preparation'],tmp_path/'confirmed','parent')
    for a,b in [('background_candidate.png','result.png'),('background_coverage.tiff','background_coverage.tiff')]:
        assert (folder/a).read_bytes()==(tmp_path/'confirmed'/b).read_bytes()
    assert out['background_confirmation']['background_recomputed'] is False
    bad={**data['background_preparation'],'version':1}
    with pytest.raises(ValueError,match='无效'):reviewed_candidate(folder,bad)
    (folder/'background_coverage.tiff').write_bytes(b'changed')
    with pytest.raises(ValueError,match='已改变'):reviewed_candidate(folder,data['background_preparation'])


def test_v2_api_reload_retry_download_and_coverage_tampering(masked_preview,tmp_path,monkeypatch):
    from test_background_quality import wait
    api=importlib.import_module('photorecipelab.app');folder,data=masked_preview
    monkeypatch.setattr(api,'OUTPUTS',tmp_path);monkeypatch.setattr(api,'JOBS',{});monkeypatch.setattr(api,'FUTURES',{})
    output_mount=next(route.app for route in api.app.routes if getattr(route,'path',None)=='/outputs')
    monkeypatch.setattr(output_mount,'all_directories',[str(tmp_path)])
    parent='0123456789abcdef';folder.rename(tmp_path/parent)
    (tmp_path/parent/'job.json').write_text(json.dumps({'id':parent,'method':'median','status':'finished','result':data}))
    with TestClient(api.app) as client:
        url=f'/api/jobs/{parent}/background-export'
        assert client.post(url,json={},headers={'Origin':'https://elsewhere.example'}).status_code==403
        response=client.post(url,json={});assert response.status_code==200,response.text
        job=response.json()['job_id'];assert wait(client,job)['status']=='finished'
        expected=(tmp_path/parent/'background_candidate.png').read_bytes()
        assert client.get(f'/outputs/{job}/result.png').content==expected
        api.JOBS.clear()
        response=client.post(f'/api/jobs/{job}/retry');assert response.status_code==200,response.text
        retry=response.json()['job_id'];assert wait(client,retry)['status']=='finished'
        assert (tmp_path/retry/'background_coverage.tiff').read_bytes()==(tmp_path/parent/'background_coverage.tiff').read_bytes()
        (tmp_path/parent/'background_coverage.tiff').write_bytes(b'changed')
        assert client.post(url,json={}).status_code==409
    for future in list(api.FUTURES.values()):future.result(timeout=10)
