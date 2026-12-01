"""Cycle 02: reproducible photometric / grouping tests, no real-photo claims."""
from __future__ import annotations

import csv
import json
import zipfile
import cv2
import numpy as np
import pytest
from photorecipelab.burst_quality import lucky_lunar_stack, lunar_quality, robust_burst_denoise
from photorecipelab.culling_quality import suggest_photo_cull
from photorecipelab.operations import run_workflow, WorkflowError


def moon_image(seed=2, size=224):
    rng = np.random.default_rng(seed)
    y,x=np.mgrid[:size,:size];r=np.hypot(x-size/2,y-size/2)
    moon=np.clip(174+19*np.sin(x*.2)*np.cos(y*.25)+rng.normal(0,9,(size,size)),50,243)
    image=np.zeros((size,size,3),np.uint8)
    mask=(r<size*.405)
    for c in range(3):image[:,:,c]=np.where(mask, moon-(c*8), 4).clip(0,255).astype(np.uint8)
    for _ in range(38):
        cx=int(rng.integers(35,size-35));cy=int(rng.integers(35,size-35))
        if np.hypot(cx-size/2,cy-size/2)<size*.33:
            cv2.circle(image,(cx,cy),int(rng.integers(2,7)),(115,123,131),-1)
    return image


def save(folder, imgs):
    folder.mkdir(parents=True,exist_ok=True)
    paths=[]
    for i,im in enumerate(imgs):
        path=folder/f'{i:03}.png'
        assert cv2.imwrite(str(path),im)
        paths.append(path)
    return paths


def test_lunar_local_stack_and_diagnostics(tmp_path):
    rng=np.random.default_rng(4)
    base=moon_image()
    series=[]
    for i in range(8):
        img=base.copy()
        if i%2:
            img[:112]=cv2.GaussianBlur(img[:112],(0,0),1.5)
        else:
            img[112:]=cv2.GaussianBlur(img[112:],(0,0),1.5)
        img=np.clip(img.astype(np.float32)+rng.normal(0,7,img.shape),0,255).astype(np.uint8)
        img=cv2.warpAffine(img,np.float32([[1,0,(i%3)-1],[0,1,(i%2)-1]]),(224,224),borderMode=cv2.BORDER_REFLECT_101)
        series.append(img)
    output,report=lucky_lunar_stack(series,fraction=.75,tile_size=80,local_keep=.5,auto_crop=False)
    assert output.shape==base.shape
    assert len(report['selected_frames'])==6
    assert report['patches']>8
    assert sum(report['contributions_by_frame'].values()) >= report['patches']
    assert report['reference_index'] in report['selected_frames']
    roi=np.hypot(*np.mgrid[-112:112,-112:112])<75
    mae=np.abs(output[roi].astype(np.float32)-base[roi]).mean()
    input_mae=np.mean([np.abs(im[roi].astype(np.float32)-base[roi]).mean() for im in series])
    assert mae < input_mae * 1.08, (mae,input_mae)
    paths=save(tmp_path/'moon',series)
    result=run_workflow('moon',paths,tmp_path/'out',parameters={'moon_fraction':.75,'moon_tile':80,'moon_local_keep':.5})
    assert 'moon_quality_report.json' in result['outputs']
    payload=json.loads((tmp_path/'out'/'moon_quality_report.json').read_text(encoding='utf8'))
    assert payload['patches']>8


def test_lunar_no_texture_fails():
    with pytest.raises(ValueError):
        lucky_lunar_stack([np.zeros((160,160,3),np.uint8)]*4)


def test_denoise_clean_static_and_moving_outlier(tmp_path):
    rng=np.random.default_rng(123)
    y,x=np.mgrid[:156,:196]
    truth=np.zeros((156,196,3),np.uint8)
    for c in range(3):truth[:,:,c]=(70+35*np.sin(x*.08)+20*np.cos(y*.05)+c*13).clip(0,255).astype(np.uint8)
    frames=[]
    for i in range(12):
        im=np.clip(truth.astype(np.float32)+rng.normal(0,14,truth.shape),0,255).astype(np.uint8)
        if i in (2,7): im[45:80,60+i*3:95+i*3]=240
        frames.append(im)
    fused,rejected,report=robust_burst_denoise(frames,trim=.15,clip_sigma=2.6)
    roi=np.s_[20:130,20:170]
    mse_single=np.mean((frames[0][roi].astype(float)-truth[roi].astype(float))**2)
    mse_fused=np.mean((fused[roi].astype(float)-truth[roi].astype(float))**2)
    assert mse_fused < mse_single*.28,(mse_fused,mse_single)
    assert np.mean(rejected[48:78,82:100]) > 1
    assert report['frames']==12
    paths=save(tmp_path/'noise',frames)
    r=run_workflow('denoise',paths,tmp_path/'out',auto_align=False,parameters={'trim_fraction':.15,'clip_sigma':2.6})
    assert {'rejection_map.png','denoise_report.json'} <= set(r['outputs'])


def test_cull_prefers_subject_detail_and_prevents_false_duplicate(tmp_path):
    rng=np.random.default_rng(18)
    a=np.full((192,256,3),(85,90,96),np.uint8)
    for _ in range(70):
        xx=int(rng.integers(93,165));yy=int(rng.integers(52,144))
        cv2.circle(a,(xx,yy),2,tuple(int(v) for v in rng.integers(40,240,3)),-1)
    clear=a.copy();blur=cv2.GaussianBlur(a,(0,0),3.5)
    shifted_bright=np.uint8(np.clip(clear.astype(float)*1.08,0,255))
    other=np.full_like(a,(33,159,56))
    for y in range(0,192,12):cv2.line(other,(0,y),(255,191-y), (18,95,210), 3)
    imgs=[clear,blur,shifted_bright,other,cv2.GaussianBlur(other,(0,0),3)]
    paths=save(tmp_path/'images',imgs)
    out=tmp_path/'cull'
    result=suggest_photo_cull(paths,out,retain=.6,sensitivity=9)
    assert 'culling_report.json' in result['outputs']
    rows=list(csv.DictReader((out/'selection_report.csv').open(encoding='utf-8-sig')))
    selected=[r for r in rows if r['selected']=='1']
    assert len(selected)==3
    assert any(r['filename']=='000.png' and r['selected']=='1' for r in rows)
    report=json.loads((out/'culling_report.json').read_text(encoding='utf8'))
    assert report['unique_groups']>=2
    with zipfile.ZipFile(out/'selected_photos.zip') as z:
        assert len(z.namelist())==3


def test_cull_does_not_claim_eye_detection(tmp_path):
    imgs=[moon_image(seed=i,size=160) for i in (1,2,3,4)]
    result=suggest_photo_cull(save(tmp_path/'src',imgs),tmp_path/'result',retain=.5)
    assert '不判断审美或闭眼' in result['detail']
    payload=json.loads((tmp_path/'result'/'culling_report.json').read_text(encoding='utf8'))
    assert any('No face' in s for s in payload['limits'])


def test_cycle02_validation_and_param_contract():
    from photorecipelab.parameters import validate_parameters
    assert validate_parameters('moon',{'moon_tile':96,'moon_local_keep':.7})['moon_tile']==96
    with pytest.raises(WorkflowError):validate_parameters('denoise',{'clip_sigma':1.1})
    with pytest.raises(WorkflowError):validate_parameters('photo_cull',{'similarity_sensitivity':40})


def test_cycle02_api_end_to_end(tmp_path):
    from fastapi.testclient import TestClient
    from photorecipelab.app import app
    import time
    rng = np.random.default_rng(93)
    base = moon_image(seed=20, size=176)
    sequence=[]
    for i in range(6):
        image = np.uint8(np.clip(base.astype(np.float32)+rng.normal(0,5,base.shape),0,255))
        buffer = cv2.imencode('.png',image)[1].tobytes()
        sequence.append(('files', (f'{i:03}.png', buffer, 'image/png')))
    client = TestClient(app)
    batch=client.post('/api/import',files=sequence)
    assert batch.status_code == 200, batch.text
    token=batch.json()['batch_id']
    cases = [
        ('moon', {'moon_fraction':.75,'moon_tile':80,'moon_local_keep':.5},'moon_quality_report.json'),
        ('denoise', {'clip_sigma':2.6},'rejection_map.png'),
        ('photo_cull', {'retain':.5,'similarity_sensitivity':9},'culling_report.json'),
    ]
    for mode,params,expected in cases:
        res=client.post('/api/run', json={'batch_id':token,'method':mode,'max_edge':220,
             'auto_align':False,'auto_crop':False,'parameters':params})
        assert res.status_code==200,(mode,res.text)
        status={}
        for _ in range(180):
            status=client.get('/api/jobs/'+res.json()['job_id']).json()
            if status.get('status') in ('finished','failed'):break
            time.sleep(.05)
        assert status['status']=='finished',(mode,status)
        files={item['name']: item['url'] for item in status['result']['outputs']}
        assert expected in files and client.get(files[expected]).status_code==200


def test_memory_budget_refuses_unbounded_raw_burst():
    from pathlib import Path
    from photorecipelab.operations import _enforce_burst_memory_budget
    with pytest.raises(WorkflowError, match='安全内存预算'):
        _enforce_burst_memory_budget([Path(f'{i}.nef') for i in range(18)], max_edge=3200)
