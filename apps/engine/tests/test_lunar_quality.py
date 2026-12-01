import importlib
import json
import time
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from photorecipelab.lunar_quality import lunar_quality,lucky_lunar_stack,_context_patch
from photorecipelab.lunar_review import export_confirmed
from photorecipelab.operations import run_workflow,WorkflowError
from photorecipelab.task_control import task_context,WorkflowCancelled


def scene():
    rng=np.random.default_rng(20261105);y,x=np.mgrid[:192,:256]
    gray=150+12*np.sin(x*.16)*np.cos(y*.12)
    image=np.uint8(np.repeat(gray[...,None],3,axis=2))
    for _ in range(50):
        cx=int(rng.integers(12,244));cy=int(rng.integers(12,180));r=int(rng.integers(2,8))
        cv2.circle(image,(cx,cy),r,(110,110,110),-1)
        cv2.circle(image,(cx-1,cy-1),r,(185,185,185),1)
    return image


def noisy_series():
    rng=np.random.default_rng(43);base=scene();images=[]
    for i in range(6):
        clean=base if i<3 else cv2.GaussianBlur(base,(0,0),2)
        sigma=3 if i<3 else 30+(i-3)*5
        images.append(np.uint8(np.clip(clean.astype(float)+rng.normal(0,sigma,base.shape)+.5,0,255)))
    return images,base


def test_noise_cannot_win_frame_ranking_and_inputs_remain_read_only():
    images,truth=noisy_series();copies=[im.copy() for im in images]
    scores=[lunar_quality(im) for im in images]
    assert min(scores[:3])>max(scores[3:])*10
    output,r=lucky_lunar_stack(images,auto_align=False)
    assert set(r['selected_frames'])=={0,1,2} and r['reference_index'] in {0,1,2}
    assert np.mean((output.astype(float)-truth)**2)<np.mean((images[0].astype(float)-truth)**2)*.5
    for a,b in zip(copies,images):np.testing.assert_array_equal(a,b)


def test_complementary_half_detail_survives_global_pool_and_blur_floor():
    base=scene();blur=cv2.GaussianBlur(base,(0,0),2);images=[]
    for i in range(8):
        im=base.copy()
        if i%2:im[:96]=blur[:96]
        else:im[96:]=blur[96:]
        images.append(im)
    output,report=lucky_lunar_stack(images,auto_align=False,local_align=False,tile_size=48)
    selected=report['selected_frames']
    assert any(i%2 for i in selected) and any(i%2==0 for i in selected)
    for roi in [np.s_[16:72,16:-16],np.s_[120:-16,16:-16]]:
        assert np.mean((output[roi].astype(float)-base[roi])**2)<2
    assert any(len(r['selected_frames'])<3 for r in report['regions'])


@pytest.mark.parametrize('sigma',[5,14,40])
def test_textureless_noise_does_not_claim_reliable_lunar_structure(sigma):
    rng=np.random.default_rng(53)
    images=[np.uint8(np.clip(100+rng.normal(0,sigma,(192,256,3)),0,255)) for _ in range(4)]
    with pytest.raises(ValueError,match='可靠月面纹理'):lucky_lunar_stack(images)


def test_context_uses_real_neighbours_and_marks_fractional_image_boundary_invalid():
    y,x=np.mgrid[:96,:112];image=np.uint8(np.stack([x+0*y,2*y+0*x,x+y],axis=2))
    mask=np.full(image.shape[:2],255,np.uint8)
    patch,valid=_context_patch(image,mask,20,20,48,3,-2)
    np.testing.assert_array_equal(patch,image[18:66,23:71]);assert valid.all()
    patch,valid=_context_patch(image,mask,0,0,48,-.5,1)
    assert not valid[:,0].any() and valid[:,1:].all()
    expected=cv2.addWeighted(image[1:49,:47],.5,image[1:49,1:48],.5,0)
    assert np.max(np.abs(patch[:,1:].astype(int)-expected.astype(int)))<=1
    mask[20:24,22:25]=0
    assert not _context_patch(image,mask,20,20,48,3,-2)[1].all()


def test_global_invalid_border_never_darkens_reference_without_crop(monkeypatch):
    base=scene();moving=cv2.warpAffine(base,np.float32([[1,0,-3.5],[0,1,0]]),(256,192))
    images=[base,moving,moving,moving]
    monkeypatch.setattr('photorecipelab.operations._estimate_phase_motion',lambda *a:np.float32([[1,0,3.5],[0,1,0]]))
    output,r,_,count,valid=lucky_lunar_stack(images,fraction=1,local_keep=1,reference_index=0,
        auto_crop=False,local_align=False,return_diagnostics=True)
    np.testing.assert_array_equal(output[:,:3],base[:,:3])
    assert np.all(count[:,:3]==256) and np.all(valid==255)
    assert count[:,20:230].mean()>3*256 and r['crop_rect'] is None


def test_local_refinement_improves_translated_detail_and_can_be_disabled():
    base=scene();images=[base]
    for dx,dy in [(2,1),(-2,-1),(1,-2)]:
        images.append(cv2.warpAffine(base,np.float32([[1,0,dx],[0,1,dy]]),(256,192)))
    refined,r=lucky_lunar_stack(images,fraction=1,local_keep=1,reference_index=0,auto_align=False)
    global_only,off=lucky_lunar_stack(images,fraction=1,local_keep=1,reference_index=0,auto_align=False,local_align=False)
    roi=np.s_[16:-16,16:-16]
    assert np.mean((refined[roi].astype(float)-base[roi])**2)<np.mean((global_only[roi].astype(float)-base[roi])**2)*.6
    assert r['refined_local_shifts']>0 and off['local_alignment_attempts']==0
    for region in r['regions']:
        for shift in region['local_shifts']:assert shift['correlation_after']>shift['correlation_before']


def test_failed_global_candidate_is_reported_not_blended(monkeypatch):
    base=scene();images=[base]*4
    monkeypatch.setattr('photorecipelab.operations._estimate_phase_motion',lambda *a:np.float32([[1,0,250],[0,1,0]]))
    output,r=lucky_lunar_stack(images,fraction=1,reference_index=0,local_align=False)
    np.testing.assert_array_equal(output,base)
    assert r['selected_frames']==[0] and len(r['rejected_alignment'])==3 and r['warnings']


def test_rejected_sharp_lunar_candidates_do_not_use_the_fusion_quota():
    base=scene();rng=np.random.default_rng(22)
    def noisy():return np.uint8(np.clip(base+rng.normal(0,5,base.shape),0,255))
    frames=[noisy(),cv2.flip(base,1),cv2.flip(base,-1),noisy(),noisy(),noisy()]
    out,r=lucky_lunar_stack(frames,fraction=.5,local_keep=1,reference_index=0,local_align=False)
    assert {1,2}<={x['index'] for x in r['rejected_alignment']}
    assert len(r['selected_frames'])==r['requested_pool_size']==3
    assert set(r['selected_frames'])<={0,3,4,5}
    assert np.mean((out.astype(float)-base)**2)<np.mean((frames[0].astype(float)-base)**2)*.5


@pytest.mark.parametrize('index',[-2,4,1.5,True,float('nan')])
def test_invalid_reference(index):
    with pytest.raises(ValueError,match='参考帧'):lucky_lunar_stack([scene()]*4,reference_index=index)


@pytest.mark.parametrize('images',[[np.zeros((48,48),np.uint8)]*4,
    [np.zeros((48,48,3),np.uint16)]*4,[np.zeros((24,48,3),np.uint8)]*4,[scene()]*3])
def test_invalid_inputs(images):
    with pytest.raises(ValueError):lucky_lunar_stack(images)


def test_cancel_at_checkpoint_and_reference_fails_before_decode(tmp_path,monkeypatch):
    def cancel(message):raise WorkflowCancelled()
    with task_context(cancel),pytest.raises(WorkflowCancelled):lucky_lunar_stack([scene()]*4)
    def forbidden(*a,**kw):raise AssertionError('must not decode')
    monkeypatch.setattr('photorecipelab.operations._load_all',forbidden)
    for ref in [4,1.5]:
        with pytest.raises(WorkflowError,match='参考帧'):
            run_workflow('moon',[tmp_path/str(i) for i in range(4)],tmp_path/'out',parameters={'moon_reference_frame':ref})


@pytest.fixture
def preview(tmp_path):
    images,_=noisy_series();paths=[]
    for index,image in enumerate(images):
        path=tmp_path/f'{index}.png';cv2.imwrite(str(path),image);paths.append(path)
    folder=tmp_path/'preview'
    result=run_workflow('moon',paths,folder,auto_align=False,parameters={'moon_stage':'preview','moon_reference_frame':0})
    return paths,folder,result


def test_candidate_confirmed_as_identical_file_without_sources(preview,tmp_path,monkeypatch):
    paths,folder,result=preview;expected=(folder/'moon_candidate.png').read_bytes()
    assert 'moon_stack.png' not in result['outputs'] and result['outputs'][0]=='moon_preview.jpg'
    for path in paths:path.unlink()
    def forbidden(*a,**kw):raise AssertionError('must not recompute')
    monkeypatch.setattr('photorecipelab.lunar_quality.lucky_lunar_stack',forbidden)
    data=export_confirmed(folder,result['moon_preparation'],tmp_path/'confirmed','test')
    assert (tmp_path/'confirmed/moon_stack.png').read_bytes()==expected
    assert data['moon_confirmation']['stack_recomputed'] is False
    (folder/'moon_contributions.tiff').write_bytes(b'changed')
    with pytest.raises(ValueError,match='已改变'):export_confirmed(folder,result['moon_preparation'],tmp_path/'bad','test')


def test_api_confirmation_origin_restart_retry_and_changed_candidate(preview,tmp_path,monkeypatch):
    _,folder,result=preview;api=importlib.import_module('photorecipelab.app')
    monkeypatch.setattr(api,'OUTPUTS',tmp_path);monkeypatch.setattr(api,'JOBS',{});monkeypatch.setattr(api,'FUTURES',{})
    parent='0123456789abcdef';folder.rename(tmp_path/parent)
    (tmp_path/parent/'job.json').write_text(json.dumps({'id':parent,'method':'moon','status':'finished','result':result}))
    client=TestClient(api.app);url=f'/api/jobs/{parent}/moon-export'
    assert client.post(url,json={},headers={'Origin':'https://elsewhere.example'}).status_code==403
    def done(job):
        for _ in range(500):
            state=client.get('/api/jobs/'+job).json()
            if state['status'] in {'finished','failed','cancelled'}:
                assert state['status']=='finished',state
                return state
            time.sleep(.01)
        pytest.fail('confirmation did not finish')
    response=client.post(url,json={});assert response.status_code==200,response.text
    job=response.json()['job_id'];state=done(job)
    assert state['result']['moon_confirmation']['reference_index']==0
    api.JOBS.clear();retry=client.post(f'/api/jobs/{job}/retry');assert retry.status_code==200,retry.text
    done(retry.json()['job_id'])
    (tmp_path/parent/'moon_candidate.png').write_bytes(b'changed')
    assert client.post(url,json={}).status_code==409
    for future in list(api.FUTURES.values()):future.result(timeout=10)


@pytest.fixture
def pss_mock(monkeypatch):
    from photorecipelab import lunar_pss
    monkeypatch.setenv('PRL_PSS',sys.executable)
    calls=[]
    def run(argv,**kwargs):
        inputs=Path(argv[1]);calls.append((argv,kwargs,[cv2.imread(str(p)) for p in sorted(inputs.glob('*.png'))]))
        cv2.imwrite(str(inputs.parent/'inputs_pss.tiff'),np.uint16(calls[-1][2][0])*257)
        kwargs['stdout'].write('PlanetarySystemStacker 0.9.9\n')
        return subprocess.CompletedProcess(argv,0)
    monkeypatch.setattr(lunar_pss,'run_process',run)
    return lunar_pss,calls


def test_pss_real_cli_contract_prescreen_and_16bit_confirmation(pss_mock,tmp_path):
    pss,calls=pss_mock;images,_=noisy_series();paths=[]
    for i,image in enumerate(images):
        p=tmp_path/f'{i}.png';cv2.imwrite(str(p),image);paths.append(p)
    folder=tmp_path/'out'
    result=run_workflow('moon',paths,folder,parameters={'moon_backend':'pss','moon_stage':'preview',
        'moon_reference_frame':199,'moon_local_align':'off','pss_noise':7,'pss_ap_box':96})
    argv,kwargs,decoded=calls[0]
    assert len(decoded)==3 and argv[argv.index('--stack_percent')+1]=='50'
    assert kwargs['env']['QT_QPA_PLATFORM']=='offscreen' and kwargs['timeout']==600
    for a,b in zip(decoded,images[:3]):np.testing.assert_array_equal(a,b)
    assert not list(folder.glob('.pss-*'))
    assert len(result['moon_preparation']['hashes'])==6
    assert not (folder/'moon_contributions.tiff').exists()
    assert cv2.imread(str(folder/'moon_candidate.png'),cv2.IMREAD_UNCHANGED).dtype==np.uint16
    report=json.loads((folder/'moon_quality_report.json').read_text(encoding='utf8'))
    assert report['selected_frames']==[0,1,2] and report['diagnostic_support_available'] is False
    assert report['pss']['version_line']=='PlanetarySystemStacker 0.9.9'
    assert 'unavailable' in (folder/'moon_frames.csv').read_text(encoding='utf-8-sig')
    for p in paths:p.unlink()
    export_confirmed(folder,result['moon_preparation'],tmp_path/'confirmed','pss')
    assert (folder/'moon_candidate.png').read_bytes()==(tmp_path/'confirmed/moon_stack.png').read_bytes()


@pytest.mark.parametrize('failure',['returncode','missing','timeout','cancel','bad_dtype'])
def test_pss_failure_and_cancel_clean_temporary_inputs(pss_mock,tmp_path,monkeypatch,failure):
    pss,_=pss_mock
    def run(argv,**kwargs):
        if failure=='timeout':raise subprocess.TimeoutExpired(argv,600)
        if failure=='cancel':raise WorkflowCancelled()
        if failure=='bad_dtype':cv2.imwrite(str(Path(argv[1]).parent/'inputs_pss.tiff'),scene())
        return subprocess.CompletedProcess(argv,1 if failure=='returncode' else 0)
    monkeypatch.setattr(pss,'run_process',run)
    with pytest.raises(WorkflowCancelled if failure=='cancel' else ValueError):pss.pss_stack([scene()]*4,tmp_path)
    assert not list(tmp_path.glob('.pss-*')) and (tmp_path/'pss_run.log').exists()


def test_pss_dependency_and_parameter_preflight(tmp_path,monkeypatch):
    from photorecipelab import lunar_pss,sample_packs
    from photorecipelab.parameters import validate_parameters
    from photorecipelab.processing_policy import processing_plan
    monkeypatch.setenv('PRL_PSS',str(tmp_path/'missing'))
    def forbidden(*a,**kw):raise AssertionError('must not decode')
    monkeypatch.setattr('photorecipelab.operations._load_all',forbidden)
    with pytest.raises(WorkflowError,match='PRL_PSS'):
        run_workflow('moon',[tmp_path/str(i) for i in range(4)],tmp_path/'out',parameters={'moon_backend':'pss'})
    assert sample_packs.requirements({'method':'moon'},parameters={'moon_backend':'pss'})[0]['available'] is False
    for key in ['pss_noise','pss_ap_box']:
        with pytest.raises(WorkflowError,match='整数'):validate_parameters('moon',{'moon_backend':'pss',key:7.5 if key=='pss_noise' else 96.5})
    assert 'PSS' in processing_plan('moon',{'moon_backend':'pss'})['inspection']
    api=importlib.import_module('photorecipelab.app')
    monkeypatch.setattr(api,'_get_batch',lambda _: {'paths':[tmp_path/'image.png']*4,'kind':'import'})
    monkeypatch.setattr(api,'_inspect_one',lambda _: {'width':256,'height':192})
    check=TestClient(api.app).get('/api/import/0123456789abcdef/check',params={'method':'moon','parameters':'{"moon_backend":"pss"}'})
    assert check.status_code==200 and not check.json()['ready']
    assert any('PRL_PSS' in error for error in check.json()['errors'])
