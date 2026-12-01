import importlib
import io
import time
import numpy as np
import pytest
from PIL import Image
from astropy.io import fits
from fastapi.testclient import TestClient
from photorecipelab.astronomy import (stellar_transform,stellar_output_transform,calibration_groups,calibration_script,validate_options,star_trails)
from photorecipelab.editing import fits_metadata,read_working,validate_recipe,render
from photorecipelab.operations import WORKFLOWS,WorkflowError,run_workflow
from photorecipelab.scenes import catalog,analyze
from photorecipelab.asset_store import AssetStore


def test_stellar_similarity_and_failure():
    points=np.random.default_rng(56).uniform(20,500,(60,2)).astype(np.float32)
    angle=.012;m=np.array([[np.cos(angle),-np.sin(angle),4],[np.sin(angle),np.cos(angle),-3]],np.float32)
    import cv2
    moved=cv2.transform(points[None],m)[0]
    transform,quality=stellar_transform(points,moved)
    np.testing.assert_allclose(cv2.transform(moved[None],transform)[0],points,atol=.01)
    assert quality['matched_stars']>=50 and quality['rms_pixels']<.01
    with pytest.raises(WorkflowError):stellar_transform(points[:5],points[:5])


def test_stellar_transform_preserves_output_pixel_centers_at_odd_sizes():
    import cv2
    rng = np.random.default_rng(301)
    output_hw, proxy_hw = (245, 4097), (84, 1400)
    ratio = np.array(proxy_hw[::-1]) / output_hw[::-1]
    corners = rng.uniform([0,0], np.array(output_hw[::-1])-1, (80, 2))
    angle = .07
    proxy_matrix = np.array([[np.cos(angle), -np.sin(angle), 25.3],
                             [np.sin(angle), np.cos(angle), -17.41]])
    known_proxy = cv2.transform(((corners + .5) * ratio - .5)[None], proxy_matrix)[0]
    expected = (known_proxy + .5) / ratio - .5
    actual = stellar_output_transform(proxy_matrix, proxy_hw, output_hw)
    np.testing.assert_allclose(cv2.transform(corners[None], actual)[0], expected, atol=1e-10)
    np.testing.assert_array_equal(stellar_output_transform(proxy_matrix, proxy_hw, proxy_hw), proxy_matrix)


def test_fits_float_values_and_integer_depth(tmp_path):
    a=np.linspace(0,4,32*32*3,dtype=np.float32).reshape(3,32,32)
    fits.writeto(tmp_path/'float.fits',a)
    rgb,meta=read_working(tmp_path/'float.fits')
    assert meta['source_bit_depth']==32 and meta['fits_bitpix']==-32
    np.testing.assert_array_equal(rgb,np.moveaxis(a,0,-1))
    fits.writeto(tmp_path/'integer.fits',np.full((32,32),32768,np.uint16))
    rgb,meta=read_working(tmp_path/'integer.fits');assert abs(rgb.mean()-.5)<.001


@pytest.mark.parametrize('image_type',[fits.ImageHDU,fits.CompImageHDU])
def test_multiextension_fits_reads_image_not_spectrum_or_catalog(tmp_path,image_type):
    path=tmp_path/'image.fits'
    image=np.arange(12*24,dtype=np.uint16).reshape(12,24)*100
    spectrum=fits.PrimaryHDU(np.arange(512,dtype=np.int16))
    table=fits.BinTableHDU.from_columns([fits.Column(name='WAVELENGTH',format='D',array=[1.,2.,3.])])
    fits.HDUList([spectrum,table,image_type(image,name='SCI')]).writeto(path)
    md=fits_metadata(path)
    assert (md['width'],md['height'],md['source_bit_depth'])==(24,12,16)
    rgb,meta=read_working(path)
    assert (meta['width'],meta['height'],meta['source_bit_depth'])==(24,12,16)
    np.testing.assert_allclose(rgb,np.repeat((image/65535)[...,None],3,axis=2),atol=1e-7)


def test_calibration_group_validation_and_script_order(tmp_path):
    paths=[];roles=[]
    for role,exposure,count in [('light',30,3),('dark',30,2),('flat',.1,2),('bias',.00001,2)]:
        for i in range(count):
            path=tmp_path/f'{role}_{i}.fits';paths.append(path);roles.append(role)
            fits.writeto(path,np.zeros((24,24),np.uint16),fits.Header({'BAYERPAT':'RGGB','INSTRUME':'test','EXPTIME':exposure,'GAIN':100,'CCD-TEMP':-5}))
    groups,meta=calibration_groups(paths,roles);script=calibration_script(groups)
    assert '-opt' not in script and script.index('calibrate flat')<script.index('calibrate light')<script.index('-debayer')
    assert 'requires 1.4.4' in script and '-nonorm' in script and '-32b' in script
    with pytest.raises(WorkflowError):calibration_groups(paths[:3],roles[:3])
    with pytest.raises(WorkflowError):validate_options({'roles':['../dark']},1)
    with fits.open(paths[3],mode='update') as h:h[0].header['EXPTIME']=20
    with pytest.raises(WorkflowError,match='曝光'):calibration_groups(paths,roles)


def test_scene_registry_covers_every_module_and_is_deterministic(tmp_path):
    covered={m for s in catalog()['items'] for m in s['methods']};assert covered==set(WORKFLOWS)
    paths=[]
    for i in range(3):
        p=tmp_path/f'{i}.png';Image.new('RGB',(64,48),(30+i,40,50)).save(p);paths.append(p)
    a=analyze(paths,'denoise','burst',{'clip_sigma':3.7})
    assert a==analyze(paths,'denoise','burst',{'clip_sigma':3.7})
    assert a['parameters']['clip_sigma']==3.7 and a['manual_overrides']['clip_sigma']==3.7
    with pytest.raises(WorkflowError):analyze(paths,'max','hdr')


def test_linear_trails_keep_source_colour_and_order(tmp_path):
    import tifffile
    paths=[]
    for i in range(3):
        a=np.full((32,48,3),1000,np.uint16);a[12,i+10]=[40000,10000,2000]
        p=tmp_path/f'{2-i}.tif';tifffile.imwrite(p,a,photometric='rgb');paths.append(p)
    output=run_workflow('max',paths,tmp_path/'out',max_edge=0,parameters={'trail_pipeline':'linear'})
    assert output['files']==[p.name for p in paths] and output['precision']['working_bit_depth']==32
    rgb,_=read_working(tmp_path/'out/startrail.fits')
    assert rgb[12,10,0]>rgb[12,10,1]*3


def test_scene_job_recipe_retry_and_isolated_context(tmp_path,monkeypatch):
    m=importlib.import_module('photorecipelab.app');store=AssetStore(tmp_path)
    monkeypatch.setattr(m,'ASSETS',store);monkeypatch.setattr(m,'OUTPUTS',tmp_path/'outputs');monkeypatch.setattr(m,'SETS',{})
    client=TestClient(m.app);stream=io.BytesIO();Image.new('RGB',(48,32),(30,40,50)).save(stream,'PNG')
    item=client.post('/api/assets/import',files=[('files',('one.png',stream.getvalue(),'image/png'))]).json()['items'][0]
    batch=client.post('/api/assets/batches',json={'asset_ids':[item['id']]}).json()
    payload={'method':'develop','batch_id':batch['batch_id'],'client_task_id':'task-A','scene_id':'photo','edit_recipe':{'adjustments':{'exposure':.25}}}
    response=client.post('/api/scenes/run',json=payload);assert response.status_code==200,response.text
    def wait(job):
        for _ in range(500):
            record=client.get('/api/jobs/'+job).json()
            if record['status'] not in {'queued','running'}:return record
            time.sleep(.01)
        pytest.fail('job timed out')
    record=wait(response.json()['job_id']);assert record['status']=='finished',record
    assert record['client_task_id']=='task-A' and record['result']['analysis']['scene_id']=='photo'
    assert record['settings']['edit_recipe']['adjustments']['exposure']==.25
    again=client.post('/api/jobs/'+record['id']+'/retry');assert again.status_code==200
    retried=wait(again.json()['job_id']);assert retried['settings']['edit_recipe']==record['settings']['edit_recipe']
    assert retried['settings']['scene']==record['settings']['scene']
    assert client.post('/api/jobs/'+record['id']+'/edit-source').status_code==200
    assert client.post('/api/scenes/run',json={**payload,'scene_id':'astro'}).status_code==400
