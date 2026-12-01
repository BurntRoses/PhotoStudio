"""Pinned sample downloads publish atomically, resume and retain API boundaries."""
import hashlib
import importlib
import io
import json
import threading
import zipfile

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from photorecipelab import sample_installer as module


@pytest.fixture
def pack_source(monkeypatch):
    photo=bytes(range(256))*700
    buffer=io.BytesIO()
    with zipfile.ZipFile(buffer,'w') as archive:
        archive.writestr('photos/frame.bin',photo)
        archive.writestr('../unlisted.bin',b'unlisted files never extract')
    payload=buffer.getvalue()
    pack={'id':'fixture','version':'1','method':'focus','title':'有许可的真实样片','original_bytes':len(photo),
          'source_archive':{'url':'https://samples.example/sequence.zip','bytes':len(payload),'sha256':hashlib.sha256(payload).hexdigest()},
          'files':[{'name':'frame.bin','archive_path':'photos/frame.bin','bytes':len(photo),'sha256':hashlib.sha256(photo).hexdigest()}]}
    requests=[];client=httpx.Client
    def respond(request):
        start,end=map(int,request.headers['range'][6:].split('-'));requests.append((start,end))
        return httpx.Response(206,headers={'content-range':f'bytes {start}-{end}/{len(payload)}'},content=payload[start:end+1])
    monkeypatch.setattr(httpx,'Client',lambda **kw:client(transport=httpx.MockTransport(respond)))
    monkeypatch.setattr(module.sample_packs,'manifest',lambda:{'packs':[pack]})
    return pack,payload,photo,requests


def test_sample_pause_resume_and_verified_publish(tmp_path,pack_source):
    pack,payload,photo,requests=pack_source;cancel=threading.Event();target=tmp_path/'source.zip'
    def progress(received):
        if received>=65536:cancel.set()
    with pytest.raises(module.DownloadCancelled):
        module.download_archive(pack['source_archive'],target,cancel,progress)
    assert not target.exists()
    partial=target.with_name('source.zip.part').stat().st_size
    assert 0<partial<len(payload)
    cancel.clear();module.download_archive(pack['source_archive'],target,cancel,lambda _:None)
    assert target.read_bytes()==payload and requests[-1][0]==partial
    updates=[];module.install_pack(pack,tmp_path/'installed',cancel,lambda **state:updates.append(state))
    dest=tmp_path/'installed'/'fixture'/'1'
    assert (dest/'frame.bin').read_bytes()==photo
    assert json.loads((dest/'ATTRIBUTION.json').read_text(encoding='utf8'))['title']==pack['title']
    assert json.loads((dest/'verified.json').read_text(encoding='utf8'))['hashes']==[pack['files'][0]['sha256']]
    assert not (tmp_path/'installed'/'unlisted.bin').exists()
    assert updates[-1]['status']=='installed'
    count=len(requests);module.install_pack(pack,tmp_path/'installed',cancel,lambda **_:None)
    assert len(requests)==count,'Verified CLI installations must not download again'


def test_hash_failure_never_publishes_or_marks_installed(tmp_path,pack_source):
    pack,*_=pack_source;pack['files'][0]['sha256']='0'*64
    with pytest.raises(ValueError,match='校验失败'):
        module.install_pack(pack,tmp_path,threading.Event(),lambda **_:None)
    assert not (tmp_path/'fixture'/'1'/'verified.json').exists()
    pack['source_archive']['sha256']='0'*64
    with pytest.raises(ValueError,match='校验失败'):
        module.download_archive(pack['source_archive'],tmp_path/'wrong.zip',threading.Event(),lambda _:None)
    assert not (tmp_path/'wrong.zip').exists() and not (tmp_path/'wrong.zip.part').exists()


def test_download_identifies_application_to_public_sources(tmp_path, monkeypatch):
    payload = b'licensed photographic sample'
    original_client = httpx.Client
    def respond(request):
        assert request.headers['user-agent'].startswith('PhotoStudio/')
        assert 'github.com/BurntRoses/PhotoStudio' in request.headers['user-agent']
        return httpx.Response(206, headers={'content-range': f'bytes 0-{len(payload)-1}/{len(payload)}'}, content=payload)
    monkeypatch.setattr(httpx, 'Client', lambda **kwargs: original_client(
        **kwargs, transport=httpx.MockTransport(respond)))
    target = tmp_path/'source.bin'
    module.download_archive({'url': 'https://samples.example/source.bin', 'bytes': len(payload),
                             'sha256': hashlib.sha256(payload).hexdigest()},
                            target, threading.Event(), lambda _: None)
    assert target.read_bytes() == payload


def test_archive_size_and_filename_checks(tmp_path,pack_source):
    pack,*_=pack_source;pack['files'][0]['bytes']+=1
    with pytest.raises(ValueError,match='索引不符'):
        module.install_pack(pack,tmp_path,threading.Event(),lambda **_:None)
    pack['files'][0]['name']='../escape.bin'
    with pytest.raises(ValueError,match='文件名无效'):
        module.install_pack(pack,tmp_path,threading.Event(),lambda **_:None)
    assert not (tmp_path/'escape.bin').exists()


def test_manager_idempotency_pause_restart_and_no_automatic_download(tmp_path,pack_source,monkeypatch):
    pack,*_=pack_source;started=threading.Event();calls=[]
    def install(pack,root,cancel,update):
        calls.append(pack['id']);update(status='downloading');started.set()
        assert cancel.wait(3)
        raise module.DownloadCancelled()
    monkeypatch.setattr(module,'install_pack',install)
    manager=module.SampleInstaller(tmp_path)
    try:
        manager.install('fixture');assert started.wait(2)
        assert manager.install('fixture')['status']=='downloading' and calls==['fixture']
        manager.pause('fixture');manager.futures['fixture'].result(timeout=3)
        assert manager.status('fixture')['status']=='paused'
    finally:manager.close()
    path=tmp_path/'.install-state'/'fixture.json';path.write_text(json.dumps({'status':'verifying','received':123}))
    restored=module.SampleInstaller(tmp_path)
    try:
        assert restored.status('fixture')=={'status':'paused','received':123,'error':None}
        assert not restored.futures and calls==['fixture']
    finally:restored.close()


def test_ready_packs_skip_download_and_disk_gate_is_explicit(tmp_path,pack_source,monkeypatch):
    pack,*_=pack_source;module.install_pack(pack,tmp_path,threading.Event(),lambda **_:None)
    manager=module.SampleInstaller(tmp_path)
    try:
        assert manager.install('fixture')=={'status':'installed'} and not manager.futures
        (tmp_path/'fixture'/'1'/'verified.json').unlink()
        from collections import namedtuple
        Disk=namedtuple('Disk','total used free')
        monkeypatch.setattr(module.shutil,'disk_usage',lambda _:Disk(10,10,0))
        with pytest.raises(HTTPException) as error:manager.install('fixture')
        assert error.value.status_code==507
        with pytest.raises(HTTPException) as error:manager.install('../unknown')
        assert error.value.status_code==404
    finally:manager.close()


def test_api_origin_and_unknown_ids(tmp_path,pack_source,monkeypatch):
    app=importlib.import_module('photorecipelab.app');manager=module.SampleInstaller(tmp_path)
    monkeypatch.setattr(app,'SAMPLES',manager);client=TestClient(app.app)
    try:
        assert client.get('/api/sample-packs/installations').json()=={'items':[]}
        assert client.post('/api/sample-packs/fixture/install',headers={'origin':'https://other.example'}).status_code==403
        assert not manager.futures
        assert client.post('/api/sample-packs/unknown/install').status_code==404
        assert client.post('/api/sample-packs/unknown/pause').status_code==404
    finally:manager.close()


def test_video_pause_reaps_decoder(tmp_path,pack_source,monkeypatch):
    import imageio_ffmpeg
    monkeypatch.setattr(imageio_ffmpeg,'get_ffmpeg_exe',lambda:'/test/ffmpeg')
    pack,*_=pack_source;pack['source_archive']['type']='video';pack['extraction']={'filter':'fps=1'}
    cancel=threading.Event();calls=[]
    monkeypatch.setattr(module,'download_archive',lambda source,target,*_:target.write_bytes(b'video'))
    class Decoder:
        returncode=None
        def poll(self):return self.returncode
        def terminate(self):calls.append('terminate');self.returncode=-15
        def wait(self,timeout=None):calls.append('wait');return self.returncode
    monkeypatch.setattr(module.subprocess,'Popen',lambda *a,**kw:Decoder())
    def update(**state):
        if state.get('status')=='extracting':cancel.set()
    with pytest.raises(module.DownloadCancelled):module.install_pack(pack,tmp_path,cancel,update)
    assert calls==['terminate','wait']


def test_video_output_pattern_stays_inside_staging(tmp_path,pack_source,monkeypatch):
    pack,*_=pack_source;pack['source_archive']['type']='video'
    pack['extraction']={'filter':'fps=1','pattern':'../escape-%04d.png'}
    monkeypatch.setattr(module,'download_archive',lambda source,target,*_:target.write_bytes(b'video'))
    with pytest.raises(ValueError,match='文件名无效'):
        module.install_pack(pack,tmp_path,threading.Event(),lambda **_:None)
    assert not (tmp_path/'fixture'/'1'/'verified.json').exists()


def test_jpeg_video_sequence_is_encoded_verified_and_published(tmp_path,pack_source,monkeypatch):
    import imageio_ffmpeg
    monkeypatch.setattr(imageio_ffmpeg,'get_ffmpeg_exe',lambda:'/test/ffmpeg')
    pack,_,photo,_=pack_source
    pack['source_archive']['type']='video'
    pack['extraction']={'filter':'select=not(mod(n\\,2))','pattern':'night-%04d.jpg','jpeg_quality':2}
    pack['files'][0].update(name='night-0001.jpg')
    monkeypatch.setattr(module,'download_archive',lambda source,target,*_:target.write_bytes(b'video'))
    commands=[]
    class Decoder:
        returncode=0
        def poll(self):return 0
        def wait(self,timeout=None):return 0
    def decode(command,**kw):
        commands.append(command)
        from pathlib import Path
        Path(command[-1].replace('%04d','0001')).write_bytes(photo)
        return Decoder()
    monkeypatch.setattr(module.subprocess,'Popen',decode)
    module.install_pack(pack,tmp_path,threading.Event(),lambda **_:None)
    assert (tmp_path/'fixture'/'1'/'night-0001.jpg').read_bytes()==photo
    assert commands[0][commands[0].index('-q:v')+1]=='2'
    assert json.loads((tmp_path/'fixture'/'1'/'verified.json').read_text(encoding='utf8'))['hashes']==[pack['files'][0]['sha256']]


@pytest.mark.parametrize('quality',[0,32,True,'2'])
def test_video_jpeg_quality_rejected_before_decoder(tmp_path,pack_source,monkeypatch,quality):
    pack,*_=pack_source;pack['source_archive']['type']='video'
    pack['extraction']={'filter':'fps=1','pattern':'night-%04d.jpg','jpeg_quality':quality}
    monkeypatch.setattr(module,'download_archive',lambda source,target,*_:target.write_bytes(b'video'))
    with pytest.raises(ValueError,match='质量参数无效'):
        module.install_pack(pack,tmp_path,threading.Event(),lambda **_:None)


def test_selected_archive_reports_transfer_upper_bound(pack_source):
    pack,*_=pack_source;pack['source_archive'].update(selected_members=True,bytes=10**9)
    plan=module.transfer_plan(pack)
    assert plan['download_is_upper_bound'] and plan['download_bytes']<10**9
    assert plan['required_disk_bytes']>plan['download_bytes']+pack['original_bytes']


def test_cancel_queued_pack_never_starts(tmp_path,pack_source,monkeypatch):
    import copy
    pack,*_=pack_source;second=copy.deepcopy(pack);second['id']='second'
    monkeypatch.setattr(module.sample_packs,'manifest',lambda:{'packs':[pack,second]})
    started=threading.Event();calls=[]
    def install(pack,root,cancel,update):
        calls.append(pack['id']);started.set();assert cancel.wait(3)
        raise module.DownloadCancelled()
    monkeypatch.setattr(module,'install_pack',install);manager=module.SampleInstaller(tmp_path)
    try:
        manager.install('fixture');assert started.wait(2)
        assert manager.install('second')['status']=='queued'
        assert manager.pause('second')['status']=='paused'
        assert manager.futures['second'].cancelled()
    finally:manager.close()
    assert calls==['fixture']


@pytest.mark.parametrize('status,headers,content',[(200,{},b'abcd'),(206,{'content-range':'bytes 0-9/10'},b'abc')])
def test_stream_rejects_oversized_or_wrong_range(tmp_path,monkeypatch,status,headers,content):
    original=httpx.Client
    monkeypatch.setattr(httpx,'Client',lambda **_:original(transport=httpx.MockTransport(lambda request:httpx.Response(status,headers=headers,content=content))))
    class Cancel:
        def is_set(self):return False
        def wait(self,_):return False
    source={'url':'https://samples.example/archive','bytes':3,'sha256':hashlib.sha256(b'abc').hexdigest()}
    with pytest.raises(ValueError):module.download_archive(source,tmp_path/'archive.zip',Cancel(),lambda _:None)
    assert not (tmp_path/'archive.zip').exists()


def test_direct_files_resume_and_verify_before_publication(tmp_path,monkeypatch):
    payload=b'real source bytes'*100
    digest=hashlib.sha256(payload).hexdigest()
    pack={'id':'direct','version':'1','original_bytes':len(payload),
          'source_archive':{'type':'files','url':'https://samples.example/','bytes':len(payload)},
          'files':[{'name':'frame.dng','url':'https://samples.example/frame.dng',
                    'bytes':len(payload),'sha256':digest}]}
    staging=tmp_path/'.staging'/'direct-1';staging.mkdir(parents=True)
    (staging/'frame.dng.part').write_bytes(payload[:120])
    original=httpx.Client;offsets=[]
    def respond(request):
        a,b=map(int,request.headers['range'][6:].split('-'));offsets.append(a)
        return httpx.Response(206,headers={'content-range':f'bytes {a}-{b}/{len(payload)}'},content=payload[a:b+1])
    monkeypatch.setattr(httpx,'Client',lambda **kw:original(transport=httpx.MockTransport(respond)))
    module.install_pack(pack,tmp_path,threading.Event(),lambda **_:None)
    assert offsets==[120] and (tmp_path/'direct/1/frame.dng').read_bytes()==payload
    assert module.sample_packs._verified(tmp_path/'direct/1',pack)
    pack['files'][0]['sha256']='0'*64
    with pytest.raises(ValueError,match='校验失败'):
        module.install_pack(pack,tmp_path/'wrong',threading.Event(),lambda **_:None)
    assert not (tmp_path/'wrong/direct/1/verified.json').exists()


def test_historical_plate_uses_actual_panel_order_and_validates_output(tmp_path):
    import cv2
    import numpy as np
    scan=np.vstack([np.full((90,120),value,np.uint8) for value in (45,110,180)])
    source=tmp_path/'plate.png';assert cv2.imwrite(str(source),scan)
    extraction={'border':5,'output':'unaligned.png'}
    module.extract_channel_plate(source,tmp_path,extraction)
    output=cv2.imread(str(tmp_path/'unaligned.png'))
    assert output.shape==(80,110,3) and np.array_equal(output[20,20],[45,110,180])
    with pytest.raises(ValueError,match='文件名无效'):
        module.extract_channel_plate(source,tmp_path,{**extraction,'output':'../escape.png'})


def test_large_zip_index_is_counted_in_partial_transfer_budget(pack_source):
    pack,*_=pack_source
    pack['source_archive'].update(selected_members=True,bytes=10**11,index_bytes=16*1024**2)
    plan=module.transfer_plan(pack)
    assert plan['download_bytes']>=16*1024**2+pack['original_bytes']
    assert plan['download_bytes']<10**11
