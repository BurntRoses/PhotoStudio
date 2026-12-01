"""Pinned Siril selection records and no-recalibration stack confirmation."""
import importlib
import json
import time
from pathlib import Path

import numpy as np
import pytest
from astropy.io import fits
from fastapi.testclient import TestClient

from photorecipelab.deep_sky_review import (registration_report,save_preview,reviewed,stack_confirmed,sequence,
    common_support,inside_support,confirmed_parameters,CORE,SUPPORT_GUARD)
from photorecipelab.image_io import imread
import cv2
from photorecipelab.astronomy import finish_deep_sky,calibration_script,deep_sky,calibration_disk_required,stack_command
from photorecipelab.task_control import WorkflowCancelled,task_context


def write_sequence(path,indices,selection,*,transforms=False,reference=2):
    text=f"S 'pp_light_' 1 {len(indices)} {sum(selection)} 5 {reference} 6 0 0 0\nL 3\n"
    text+=''.join(f'I {number} {int(selected)}\n' for number,selected in zip(indices,selection))
    if transforms:
        text+=''.join('R1 3 3 0.7 0 0.001 35 H '+('1 0 0 0 1 0 0 0 1' if selected else '0 0 0 0 0 0 0 0 0')+'\n' for selected in selection)
    path.write_text(text,encoding='utf8')


@pytest.fixture
def preview(tmp_path):
    folder=tmp_path/'预览';work=folder/'siril-work/work';work.mkdir(parents=True)
    indices=list(range(1,6));chosen=[True,False,True,True,True]
    write_sequence(work/'pp_light_.seq',indices,chosen,transforms=True)
    write_sequence(work/'r_pp_light_.seq',[1,3,4,5],[True]*4)
    originals=[Path(f'原亮场{i}.fits') for i in range(5)]
    for index in [0,2,3,4]:
        data=np.random.default_rng(index).uniform(.001,.03,(3,64,96)).astype(np.float32)
        fits.writeto(work/f'r_pp_light_{index+1:05d}.fit',data,fits.Header({'CRPIX1':48.,'CRPIX2':32.}))
    registration=registration_report(work,originals)
    assert registration['accepted_indices']==[0,2,3,4] and registration['rejected_indices']==[1]
    report={'registration':registration,'source':{},'pipeline':'test','script':'siril-work/calibration.ssf'}
    parameters={'background_mode':'off','astro_denoise_strength':0.}
    result=save_preview(folder,report,parameters)
    return folder,result


def test_script_resets_detection_and_separates_registration_from_stacking():
    groups={'light':[Path('a')],'dark':[Path('b')],'flat':[Path('c')],'bias':[Path('d')]}
    script=calibration_script(groups,{'siril_star_roundness':.4},stack=False)
    assert 'setfindstar reset -roundness=0.4 -sigma=1 -relax=off' in script
    assert '-2pass -transf=similarity -minpairs=12' in script
    assert script.index('-debayer')<script.index('register pp_light')<script.index('seqapplyreg')
    assert 'stack r_pp_light' not in script
    assert 'stack r_pp_light' in calibration_script(groups)
    assert '-norm=add ' in calibration_script(groups)


def test_normalization_options_are_shared_by_direct_and_confirmation():
    assert '-norm=add ' in stack_command({},'confirmed','out')
    assert '-norm=addscale ' in stack_command({'siril_normalization':'addscale'},'confirmed','out')
    assert '-nonorm ' in stack_command({'siril_normalization':'none'},'confirmed','out')
    with pytest.raises(RuntimeError,match='归一化模式'):stack_command({'siril_normalization':'bad'},'confirmed','out')


def test_confirm_selected_frames_and_crop_only_stored_float_pixels(preview,tmp_path,monkeypatch):
    folder,result=preview;dest=tmp_path/'确认';captures=[]
    def forbidden(*a,**k):pytest.fail('must not calibrate, detect or register again')
    monkeypatch.setattr('photorecipelab.astronomy.calibration_groups',forbidden)
    monkeypatch.setattr('photorecipelab.astronomy.calibration_script',forbidden)
    monkeypatch.setattr('photorecipelab.astronomy.check_siril',lambda:'test-siril')
    def simulate_stack(binary,work,script,log):
        text=script.read_text();assert 'register' not in text and 'calibrate' not in text
        assert sequence(work/'work/confirmed_.seq')['reference_index']==1
        frames=sorted((work/'work').glob('confirmed_*.fit'))
        for i,(path,index) in enumerate(zip(frames,[4,2,0])):
            with fits.open(path) as hdus:
                captures.append(hdus[0].data.copy())
                assert hdus[0].header['CRPIX1']==43 and hdus[0].header['CRPIX2']==25
                np.testing.assert_array_equal(hdus[0].data,fits.getdata(folder/f'siril-work/work/r_pp_light_{index+1:05d}.fit')[:,7:55,5:85])
        fits.writeto(work.parent/'deep_sky_linear.fit',np.mean(captures,axis=0,dtype=np.float32),fits.Header({'STACKCNT':len(frames)}))
        log.write_text('test-double stack')
    monkeypatch.setattr('photorecipelab.astronomy.run_siril',simulate_stack)
    data=stack_confirmed(folder,result['deep_sky_preparation'],dest,'parent',[4,2,0],[5,7,80,48])
    report=json.loads((dest/'deep_sky_report.json').read_text(encoding='utf8'))
    assert not report['calibration_recomputed'] and not report['registration_recomputed']
    assert report['actual_stacked_frames']==3 and report['confirmed_light_indices']==[4,2,0]
    assert report['stack_normalization_reference_light_index']==2 and not report['normalization_reference_replaced']
    assert all((dest/name).is_file() for name in data['outputs'])


@pytest.mark.parametrize('options',[{'keep_frames':[0,1,2]},{'keep_frames':[0,2,2]}, {'keep_frames':[True,2,3]},
    {'rect':[0,0,500,40]}, {'rect':[0.,0,40,40]}, {'rect':[0,0,15,15]}])
def test_invalid_selection_and_crop(preview,options):
    folder,result=preview
    with pytest.raises(ValueError):reviewed(folder,result['deep_sky_preparation'],**options)


@pytest.mark.parametrize('name',sorted(CORE|{'siril-work/work/r_pp_light_00003.fit'}))
def test_changed_checks_or_registered_fits_are_rejected(preview,name):
    folder,result=preview;(folder/name).write_bytes(b'changed')
    with pytest.raises(ValueError,match='已改变'):reviewed(folder,result['deep_sky_preparation'])


def test_sequence_corruption_and_count_disagreement_rejected(preview):
    folder,_=preview;work=folder/'siril-work/work'
    path=work/'pp_light_.seq';path.write_text(path.read_text().replace('5 4 5','5 5 5'))
    with pytest.raises(ValueError,match='数量'):sequence(path)


def test_actual_fits_stackcnt_must_match_accepted_frames(tmp_path):
    fits.writeto(tmp_path/'deep_sky_linear.fit',np.ones((3,64,96),np.float32),fits.Header({'STACKCNT':2}))
    with pytest.raises(RuntimeError,match='实际堆叠数量'):
        finish_deep_sky(tmp_path,{'registration':{'stack_input_count':3}}, {})
    assert not (tmp_path/'deep_sky.png').exists()


def wait(client,job):
    for _ in range(300):
        data=client.get('/api/jobs/'+job).json()
        if data['status'] in {'finished','failed','cancelled'}:return data
        time.sleep(.01)
    pytest.fail('queue timed out')


def test_api_origin_restart_retry_and_queue_recheck(preview,tmp_path,monkeypatch):
    folder,result=preview;api=importlib.import_module('photorecipelab.app');parent='a'*16;folder.rename(tmp_path/parent)
    monkeypatch.setattr(api,'OUTPUTS',tmp_path);monkeypatch.setattr(api,'JOBS',{});monkeypatch.setattr(api,'FUTURES',{})
    (tmp_path/parent/'job.json').write_text(json.dumps({'id':parent,'status':'finished','method':'astro_stack','result':result}),encoding='utf8')
    def confirmed(folder,receipt,dest,source_job,keep,rect):
        report,indices,crop=reviewed(folder,receipt,keep,rect);(dest/'accepted.json').write_text(json.dumps(indices))
        return {'outputs':['accepted.json']}
    monkeypatch.setattr('photorecipelab.deep_sky_review.stack_confirmed',confirmed)
    client=TestClient(api.app);url=f'/api/jobs/{parent}/deep-sky-stack'
    assert client.post(url,json={},headers={'Origin':'https://elsewhere.example'}).status_code==403
    assert client.post(url,json={'keep_frames':[True,2,3]}).status_code==422
    assert client.post(url,json={'keep_frames':[0,1,2]}).status_code==409
    response=client.post(url,json={'keep_frames':[4,2,0],'rect':[5,6,80,48]});assert response.status_code==200,response.text
    child=response.json()['job_id'];assert wait(client,child)['status']=='finished'
    api.JOBS.clear();response=client.post('/api/jobs/'+child+'/retry');assert response.status_code==200,response.text
    assert wait(client,response.json()['job_id'])['status']=='finished'
    (tmp_path/parent/'siril-work/work/r_pp_light_00005.fit').write_bytes(b'changed')
    response=client.post(url,json={});assert response.status_code==200
    assert wait(client,response.json()['job_id'])['status']=='failed'


def test_frozen_frame_hashing_and_copying_are_cancellable(preview,tmp_path):
    folder,result=preview
    def stop(message):
        if message=='核对冻结已配准亮场':raise WorkflowCancelled()
    with task_context(stop),pytest.raises(WorkflowCancelled):
        stack_confirmed(folder,result['deep_sky_preparation'],tmp_path/'bad','parent')
    assert not (tmp_path/'bad/deep_sky.png').exists()


def test_crop_mask_uses_geometry_even_when_all_pixels_are_black(preview):
    folder,result=preview;report,_,_=reviewed(folder,result['deep_sky_preparation'])
    mask=imread(folder/'deep_sky_valid_mask.png',cv2.IMREAD_GRAYSCALE)
    expected=np.zeros((64,96),np.uint8);expected[5:-5,5:-5]=255
    np.testing.assert_array_equal(mask,expected)
    assert report['registration']['crop']['suggested_rect']==[5,5,86,54]
    assert report['registration']['crop']['brightness_used'] is False
    for row in report['registration']['frames']:
        if row['accepted']:fits.writeto(folder/row['working_file'],np.zeros((3,64,96),np.float32),overwrite=True)
    save_preview(folder,report,{})
    np.testing.assert_array_equal(imread(folder/'deep_sky_valid_mask.png',cv2.IMREAD_GRAYSCALE),expected)


def test_crop_rejects_internal_registration_edges_and_respects_selected_subset(preview):
    folder,result=preview;report,_,_=reviewed(folder,result['deep_sky_preparation'])
    # H is bottom-up: +15 in Siril y moves stored array pixels UP 15.
    report['registration']['frames'][0]['transform']=[[1,0,12],[0,1,15],[0,0,1]]
    result=save_preview(folder,report,{})
    mask=imread(folder/'deep_sky_valid_mask.png',cv2.IMREAD_GRAYSCALE)
    expected=np.zeros((64,96),np.uint8);expected[5:44,17:91]=255
    np.testing.assert_array_equal(mask,expected)
    assert report['registration']['crop']['suggested_rect']==[17,5,74,39]
    with pytest.raises(ValueError,match='空边'):reviewed(folder,result['deep_sky_preparation'],rect=[17,30,60,24])
    reviewed(folder,result['deep_sky_preparation'],rect=[17,5,74,39])
    # Excluding the shifted frame genuinely restores this otherwise invalid area.
    reviewed(folder,result['deep_sky_preparation'],keep_frames=[2,3,4],rect=[5,30,60,24])
    # Full framing is an explicit supported alternative to a safe crop.
    assert reviewed(folder,result['deep_sky_preparation'])[2]==[0,0,96,64]


def test_rotated_support_matches_independent_bottom_up_point_mapping():
    w,h=140,90;rng=np.random.default_rng(20261107);yy,xx=np.mgrid[:h,:w]
    for _ in range(12):
        theta=rng.uniform(-.12,.12);scale=rng.uniform(.96,1.04);a,b=scale*np.cos(theta),scale*np.sin(theta)
        tx,ty=rng.uniform(-8,8,2);H=np.float64([[a,-b,tx],[b,a,ty],[0,0,1]])
        # Independent closed-form inversion in Siril's y-up coordinates.
        dx=xx-tx;dy=h-1-yy-ty;sx=(a*dx+b*dy)/(a*a+b*b);sy=(-b*dx+a*dy)/(a*a+b*b)
        g=SUPPORT_GUARD;expected=(sx>=g)&(sx<=w-1-g)&(sy>=g)&(sy<=h-1-g)
        row={'accepted':True,'transform':H.tolist()}
        np.testing.assert_array_equal(common_support({'registered_size':[w,h],'frames':[row]}),expected.astype(np.uint8)*255)
        for x,y,cw,ch in [[20,20,40,30],[5,5,16,16],[80,50,40,30]]:
            corners=inside_support(row,[w,h],np.float64([x,x+cw-1,x,x+cw-1]),np.float64([y,y,y+ch-1,y+ch-1]))
            assert bool(corners.all())==bool(expected[y:y+ch,x:x+cw].all())


def test_low_disk_fails_before_copy_or_siril(tmp_path,monkeypatch):
    from collections import namedtuple
    source=tmp_path/'original.fit';source.write_bytes(b'original stays unchanged')
    groups={'light':[source]*3,'flat':[source]};meta={source.name:{'width':3008,'height':3008}}
    monkeypatch.setattr('photorecipelab.astronomy.calibration_groups',lambda *a:(groups,meta))
    monkeypatch.setattr('photorecipelab.astronomy.check_siril',lambda:pytest.fail('must check disk first'))
    usage=namedtuple('usage','total used free')(100,99,1)
    monkeypatch.setattr('photorecipelab.astronomy.shutil.disk_usage',lambda *a:usage)
    with pytest.raises(RuntimeError,match='尚未复制原片'):
        deep_sky([source],tmp_path/'output',{'roles':['light']},{'deep_sky_stage':'preview'})
    assert not (tmp_path/'output/siril-work').exists()
    assert source.read_bytes()==b'original stays unchanged'
    assert calibration_disk_required([source],groups,meta,'render')>calibration_disk_required([source],groups,meta,'preview')


def test_low_disk_confirmation_does_not_copy_frozen_frames(preview,tmp_path,monkeypatch):
    from collections import namedtuple
    folder,result=preview
    monkeypatch.setattr('photorecipelab.astronomy.check_siril',lambda:'test-siril')
    usage=namedtuple('usage','total used free')(100,99,1)
    monkeypatch.setattr('photorecipelab.deep_sky_review.shutil.disk_usage',lambda *a:usage)
    with pytest.raises(ValueError,match='磁盘空间不足'):
        stack_confirmed(folder,result['deep_sky_preparation'],tmp_path/'确认','parent')
    assert not list((tmp_path/'确认').rglob('confirmed_*.fit'))


def test_background_selection_preserves_same_physical_pixels_after_crop(preview):
    from photorecipelab.astro_background import neutralize_background
    folder,result=preview;report,_,_=reviewed(folder,result['deep_sky_preparation'])
    report['postprocess_parameters']={'background_mode':'region','background_left':.25,
        'background_top':.25,'background_right':.5,'background_bottom':.5}
    params=confirmed_parameters(report,[5,7,80,48])
    rgb=np.random.default_rng(141).uniform(.001,.01,(64,96,3)).astype(np.float32)
    original,_=neutralize_background(rgb,mode='region',region=[.25,.25,.5,.5])
    cropped,_=neutralize_background(rgb[7:55,5:85],mode='region',
        region=[params['background_'+k] for k in ['left','top','right','bottom']])
    np.testing.assert_array_equal(cropped,original[7:55,5:85])
    result=save_preview(folder,report,report['postprocess_parameters'])
    with pytest.raises(ValueError,match='背景采样区域未完整保留'):
        reviewed(folder,result['deep_sky_preparation'],rect=[40,5,40,48])


def test_excluding_geometric_reference_records_first_selected_normalization_reference(preview,tmp_path,monkeypatch):
    folder,result=preview;dest=tmp_path/'without-reference'
    monkeypatch.setattr('photorecipelab.astronomy.check_siril',lambda:'test-siril')
    def simulate(binary,work,script,log):
        assert sequence(work/'work/confirmed_.seq')['reference_index']==0
    monkeypatch.setattr('photorecipelab.astronomy.run_siril',simulate)
    monkeypatch.setattr('photorecipelab.astronomy.finish_deep_sky',lambda d,report,p:report)
    report=stack_confirmed(folder,result['deep_sky_preparation'],dest,'parent',[4,0,3])
    assert report['registration']['reference_index']==2  # Geometry remains frozen.
    assert report['stack_normalization_reference_light_index']==4 and report['normalization_reference_replaced']
