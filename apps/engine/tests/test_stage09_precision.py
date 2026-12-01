"""Stage09 pixel-true precision tests, without pretending synthetic TIFFs are RAW."""
from __future__ import annotations
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import cv2
import numpy as np
import pytest

from photorecipelab.precision import (read_linear16, _linear_to_srgb8,
    precision_average, LinearDecodeCache)
from photorecipelab.operations import WorkflowError, run_workflow


def make_tiff(path: Path, val, h=32, w=48):
    ar = np.full((h,w,3),val,np.uint16)
    assert cv2.imwrite(str(path),ar)
    return path


def test_true_uint16_survives_decode_and_mean(tmp_path):
    a,b=make_tiff(tmp_path/'a.tif',700),make_tiff(tmp_path/'b.tif',701)
    result=precision_average([a,b],tmp_path/'out',assume_linear_tiff=True)
    img=cv2.imread(str(tmp_path/'out'/'linear_average_16bit.tiff'),cv2.IMREAD_UNCHANGED)
    assert img.dtype==np.uint16 and np.all(img==701) # rounded half-up, not uint8 quantized
    assert cv2.imread(str(tmp_path/'out'/'display_preview.jpg')).dtype==np.uint8
    meta=json.loads((tmp_path/'out'/'precision_report.json').read_text(encoding='utf8'))
    assert meta['output_dtype']=='uint16' and meta['accumulator_dtype']=='float64'
    assert result['outputs'][0].endswith('.tiff')


def test_precision_rejects_8bit_and_unconfirmed_transfer(tmp_path):
    a,b=make_tiff(tmp_path/'a.tif',30000),make_tiff(tmp_path/'b.tif',50000)
    with pytest.raises(WorkflowError,match='显式确认'):
        precision_average([a,b],tmp_path/'out')
    with pytest.raises(WorkflowError,match='不受支持'):
        precision_average([a,tmp_path/'fake.jpg'],tmp_path/'out',assume_linear_tiff=True)
    assert not (tmp_path/'out'/'linear_average_16bit.tiff').exists()


def test_precision_rejects_uint8_tiff(tmp_path):
    p=tmp_path/'eight.tif';cv2.imwrite(str(p),np.full((16,16,3),200,np.uint8))
    with pytest.raises(WorkflowError,match='16 位'):
        read_linear16(p,assume_linear_tiff=True)


def test_precision_mismatched_dimensions_no_fake_registration(tmp_path):
    a=make_tiff(tmp_path/'a.tif',30000,32,48)
    b=make_tiff(tmp_path/'b.tif',30000,40,48)
    with pytest.raises(WorkflowError,match='尺寸不一致'):
        precision_average([a,b],tmp_path/'out',assume_linear_tiff=True)


def test_precision_rawpy_16bit_mock(tmp_path,monkeypatch):
    f=tmp_path/'sample.nef';f.write_bytes(b'fake test fixture (not real NEF)')
    calls=[]
    class FakeRaw:
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def postprocess(self,**k):
            calls.append(k)
            return np.full((10,12,3),257,np.uint16)
    fake=SimpleNamespace(imread=lambda _:FakeRaw(),ColorSpace=SimpleNamespace(sRGB=1))
    monkeypatch.setitem(sys.modules,'rawpy',fake)
    im,meta=read_linear16(f)
    assert im.dtype==np.uint16 and im[0,0,0]==257
    assert calls[0]['output_bps']==16 and calls[0]['gamma']==(1,1)
    assert calls[0]['no_auto_bright'] is True and meta['source']=='rawpy'


def test_cache_hit_content_invalidation_and_same_settings(tmp_path):
    cache=LinearDecodeCache(tmp_path/'cache',max_bytes=1024*1024)
    p=make_tiff(tmp_path/'a.tif',5000)
    im,a=cache.load(p,assume_linear_tiff=True)
    same,b=cache.load(p,assume_linear_tiff=True)
    assert a['cache_hit'] is False and b['cache_hit'] is True
    assert np.array_equal(im,same)
    make_tiff(p,19000) # content mutation invalidates even if name remains
    altered,c=cache.load(p,assume_linear_tiff=True)
    assert not c['cache_hit'] and altered[0,0,0]==19000
    assert a['cache_key']!=c['cache_key']


def test_corrupt_cache_is_rebuilt(tmp_path):
    p=make_tiff(tmp_path/'a.tif',9000)
    cache=LinearDecodeCache(tmp_path/'cache')
    _,r=cache.load(p,assume_linear_tiff=True)
    artifact=cache.root/(r['cache_key']+'.npy');artifact.write_bytes(b'corrupted')
    img,r2=cache.load(p,assume_linear_tiff=True)
    assert img[0,0,0]==9000 and r2['cache_hit'] is False


def test_lru_prunes_old_files(tmp_path):
    p=make_tiff(tmp_path/'a.tif',9000,128,128)
    c=LinearDecodeCache(tmp_path/'cache',max_bytes=220000)
    c.load(p,assume_linear_tiff=True)
    make_tiff(p,12000,128,128)
    c.load(p,assume_linear_tiff=True)
    assert sum(x.stat().st_size for x in c.root.glob('*.npy'))<=220000


def test_gamma_preview_is_different_from_linear_quantization():
    a=np.full((4,4,3),16384,np.uint16)
    preview=_linear_to_srgb8(a)
    assert 130 < preview[0,0,0] < 143


def test_integration_new_algorithm_manifest(tmp_path):
    p1=make_tiff(tmp_path/'01.tif',15000)
    p2=make_tiff(tmp_path/'02.tif',30000)
    result=run_workflow('precision_average',[p1,p2],tmp_path/'outputs'/'job',
                        auto_align=False,auto_crop=False,
                        parameters={'tiff_linear':'on'},max_edge=0)
    assert result['method']=='precision_average'
    assert 'linear_average_16bit.tiff' in result['outputs']
    assert (tmp_path/'outputs'/'job'/'manifest.json').is_file()
    assert (tmp_path/'cache'/'linear16').is_dir()
    with pytest.raises(WorkflowError, match='关闭自动对齐'):
        run_workflow('precision_average',[p1,p2],tmp_path/'error',
                     auto_align=True, parameters={'tiff_linear':'on'})


def test_api_preflight_requires_rawpy_or_declared_tiff(tmp_path,monkeypatch):
    # Patch the app's state roots in isolation; no user documents.
    from photorecipelab import app as api
    p1=make_tiff(tmp_path/'first.tif',1234)
    p2=make_tiff(tmp_path/'second.tif',3456)
    api.SETS['f'*16]={'paths':[p1,p2],'kind':'upload'}
    try:
        report=api.check('f'*16,method='precision_average')
        assert report['ready'] and any('线性' in note for note in report['warnings'])
        assert report['defaults']['auto_align'] is False
    finally:api.SETS.pop('f'*16,None)


def test_shared_decoded_cache_avoids_second_decode_and_survives_mutation(tmp_path,monkeypatch):
    from photorecipelab import operations
    from photorecipelab.decode_cache import cache_context, stats
    p=tmp_path/'x.png'
    cv2.imwrite(str(p),np.full((48,70,3),77,np.uint8))
    original=operations._decode_image_uncached
    calls=[]
    def tracked(file,max_edge):
        calls.append(max_edge)
        return original(file,max_edge)
    monkeypatch.setattr(operations,'_decode_image_uncached',tracked)
    with cache_context(tmp_path/'common'):
        a=operations.read_image(p,1600)
        a[:]=0 # processing a first image must not poison cached source
        b=operations.read_image(p,1600)
        assert b[0,0,0]==77 and len(calls)==1
        operations.read_image(p,200)
        assert len(calls)==2
    cv2.imwrite(str(p),np.full((48,70,3),155,np.uint8))
    with cache_context(tmp_path/'common'):
        c=operations.read_image(p,1600)
        assert c[0,0,0]==155 and len(calls)==3
    assert stats(tmp_path/'common')['frames']==3


def test_decoded_cache_recovers_corruption(tmp_path):
    from photorecipelab.operations import read_image
    from photorecipelab.decode_cache import cache_context
    p=tmp_path/'x.png';cv2.imwrite(str(p),np.full((40,40,3),44,np.uint8))
    with cache_context(tmp_path/'cache'):
        read_image(p,50)
        file=next((tmp_path/'cache').glob('*.npy'))
        file.write_bytes(b'bad npy')
        a=read_image(p,50)
    assert a[0,0,0]==44 and file.stat().st_size>100


def test_cache_status_and_safe_delete(tmp_path,monkeypatch):
    from photorecipelab import app as api
    monkeypatch.setattr(api,'ROOT',tmp_path)
    monkeypatch.setattr(api,'OUTPUTS',tmp_path/'outputs')
    (tmp_path/'cache'/'decoded8').mkdir(parents=True)
    (tmp_path/'cache'/'decoded8'/'ignore.txt').write_text('placeholder')
    status=api.decoded_cache_status()
    assert status['decoded8']['frames']==0
    with api.MUTEX:
        api.JOBS['1'*16]={'status':'running'}
    try:
        with pytest.raises(Exception, match='任务执行中'):
            api.clear_decode_cache()
    finally:
        with api.MUTEX:api.JOBS.pop('1'*16,None)
    result=api.clear_decode_cache()
    assert result['cleared']
    assert not (tmp_path/'cache'/'decoded8').exists()


def test_full_api_background_job_linear16(tmp_path,monkeypatch):
    import time
    from fastapi.testclient import TestClient
    from photorecipelab import app as api
    monkeypatch.setattr(api,'ROOT',tmp_path)
    out=tmp_path/'outputs';out.mkdir()
    monkeypatch.setattr(api,'OUTPUTS',out)
    sources=[make_tiff(tmp_path/f'{i:02d}.tif',val) for i,val in enumerate([400,10000,55000])]
    monkeypatch.setitem(api.SETS,'e'*16,{'paths':sources,'kind':'upload'})
    originals=[f.read_bytes() for f in sources]
    with TestClient(api.app) as client:
        response=client.post('/api/run',json={'batch_id':'e'*16,'method':'precision_average','max_edge':0,
               'auto_align':False,'auto_crop':False,'parameters':{'tiff_linear':'on'}})
        assert response.status_code==200,response.text
        job=response.json()['job_id']
        for _ in range(150):
            result=client.get(f'/api/jobs/{job}').json()
            if result['status'] in ('finished','failed'):break
            time.sleep(.04)
        assert result['status']=='finished',result
        paths={x['name'] for x in result['result']['outputs']}
        assert 'linear_average_16bit.tiff' in paths and 'precision_report.json' in paths
        raw=cv2.imread(str(out/job/'linear_average_16bit.tiff'),cv2.IMREAD_UNCHANGED)
        assert raw.dtype==np.uint16 and np.all(raw==21800)
        assert all(f.read_bytes()==b for f,b in zip(sources,originals))
        assert client.get('/api/cache').status_code==200
