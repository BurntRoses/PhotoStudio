import hashlib
import importlib
import io
import json
import threading
from pathlib import Path

import httpx
import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from photorecipelab import model_manager,sample_packs
from photorecipelab.editing import validate_recipe,mask_alpha
from photorecipelab.mask_store import save
from photorecipelab.asset_store import AssetStore


def test_raster_mask_persistence_and_path_validation(tmp_path,monkeypatch):
    monkeypatch.setenv('PRL_WORKSPACE',str(tmp_path));stream=io.BytesIO()
    Image.fromarray(np.tile(np.arange(32,dtype=np.uint8)*8,(24,1))).save(stream,format='PNG')
    ref=save(stream.getvalue());assert save(stream.getvalue())==ref
    recipe=validate_recipe({'masks':[{'components':[{'type':'raster','reference':ref}]}]})
    a=mask_alpha(recipe['masks'][0],np.zeros((48,64,3),np.float32));assert a.shape==(48,64) and a[:,0].max()==0 and a[:,-1].min()>.9
    with pytest.raises(Exception):validate_recipe({'masks':[{'components':[{'type':'raster','reference':'../../secret'}]}]})


def test_download_resume_hash_and_cancellation(tmp_path,monkeypatch):
    data=b'photostudio'*1000;target=tmp_path/'model.bin';target.with_name('model.bin.part').write_bytes(data[:100])
    requests=[]
    def request(req):
        requests.append(req.headers['range']);a,b=map(int,req.headers['range'][6:].split('-'))
        return httpx.Response(206,headers={'content-range':f'bytes {a}-{b}/{len(data)}'},content=data[a:b+1])
    original=httpx.Client
    monkeypatch.setattr(httpx,'Client',lambda **kwargs:original(transport=httpx.MockTransport(request)))
    model_manager.fetch_file('https://models.example/file',target,len(data),hashlib.sha256(data).hexdigest(),threading.Event(),lambda n:None)
    assert target.read_bytes()==data and requests[0].startswith('bytes=100-')
    cancel=threading.Event();cancel.set()
    with pytest.raises(model_manager.DownloadCancelled):model_manager.fetch_file('https://models.example/file',tmp_path/'cancel.bin',len(data),'0'*64,cancel,lambda n:None)
    with pytest.raises(ValueError):model_manager.fetch_file('https://models.example/file',tmp_path/'wrong.bin',len(data),'0'*64,threading.Event(),lambda n:None)
    assert not (tmp_path/'wrong.bin').exists()


def test_optional_models_manifest_and_unavailable_runtime(tmp_path,monkeypatch):
    d=model_manager.manifest();assert {m['id'] for m in d['models']}=={'grounding-dino','sam2'}
    for m in d['models']:
        assert m['license']=='Apache-2.0' and len(m['revision'])==40
        assert all(len(f['sha256'])==64 and f['bytes']>0 for f in m['files'])
    manager=model_manager.ModelManager(tmp_path)
    with pytest.raises(Exception):manager.entry('../path')
    monkeypatch.setattr(model_manager,'device_report',lambda root:{'runtime_installed':False,'status':'runtime missing'})
    with pytest.raises(Exception,match='runtime missing'):manager.infer(tmp_path/'photo.png','sky',[])
    manager.close()


def test_colmap_explicit_runtime_path_overrides_system_lookup(tmp_path,monkeypatch):
    from photorecipelab.operations import colmap_binary
    runtime=tmp_path/'runtime with spaces'/'colmap';runtime.parent.mkdir();runtime.write_text('');runtime.chmod(0o755)
    monkeypatch.setenv('PRL_COLMAP',str(runtime))
    assert colmap_binary()==str(runtime.resolve())
    monkeypatch.setenv('PRL_COLMAP',str(runtime.parent/'missing'))
    assert colmap_binary() is None


def test_sample_index_licensing_and_offline_import(tmp_path,monkeypatch):
    source=sample_packs.manifest();assert not source['complete_coverage']
    for p in source['packs']:
        licenses = {**{f'CC-BY-{v}': f'by/{v}' for v in ('2.0','3.0','4.0')},
                    **{f'CC-BY-SA-{v}': f'by-sa/{v}' for v in ('2.0','3.0','4.0')},
                    'CC-BY-NC-4.0':'by-nc/4.0', 'Public-Domain':None,'GPL-2.0-or-later':None}
        assert p['license'] in licenses
        if licenses[p['license']]:
            assert p['license_url'] == f"https://creativecommons.org/licenses/{licenses[p['license']]}/"
        elif p['license']=='GPL-2.0-or-later':
            assert p['license_url']=='https://www.gnu.org/licenses/old-licenses/gpl-2.0.html'
            assert p['license_evidence']==p['source'] and p['release_bundle'] is False
        else:
            assert p['license_url'].startswith('https://www.loc.gov/')
        assert p['source'].startswith(('https://zenodo.org/', 'https://www.eso.org/public/videos/', 'https://commons.wikimedia.org/wiki/File:',
                                       'https://hdrplusdata.org/', 'https://github.com/facebookresearch/co3d', 'https://www.loc.gov/', 'https://github.com/rimchang/RSBlur/',
                                       'https://hugin.sourceforge.io/tutorials/', 'https://data.mendeley.com/', 'https://data.public.lu/'))
        if '-NC-' in p['license']:
            assert p['release_bundle'] is False and p['usage_conditions']
        assert p['author'].strip()
        assert len({f['name'] for f in p['files']})==len(p['files'])
        assert all(Path(f['name']).name==f['name'] and len(f['sha256'])==64 for f in p['files'])
    monkeypatch.setenv('PRL_SAMPLE_ROOT',str(tmp_path/'samples'));pack=source['packs'][0]
    assert not sample_packs.installed(pack)
    with pytest.raises(Exception):sample_packs.import_pack(pack['id'],AssetStore(tmp_path))


def test_every_algorithm_has_a_source_recipe_with_valid_parameters():
    from photorecipelab.operations import WORKFLOWS, validate_parameters
    recipes=sample_packs.algorithm_examples()['items']
    assert len(recipes)==len(WORKFLOWS)==26
    assert {r['method'] for r in recipes}==set(WORKFLOWS)
    for recipe in recipes:
        pack=sample_packs.entry(recipe['pack_id'])
        declared={f['name'] for f in pack['files']}
        assert recipe['files'] and set(recipe['files'])<=declared
        assert len(recipe['files'])>=WORKFLOWS[recipe['method']]['min']
        validate_parameters(recipe['method'],recipe['settings'].get('parameters',{}))
        roles=recipe['settings'].get('astro_options',{}).get('roles')
        if roles:assert len(roles)==len(recipe['files'])
        assert recipe['acceptance'] in {'PASS','FAIL','NOT TESTED'}


def test_algorithm_example_api_uses_exact_recipe_order(tmp_path,monkeypatch):
    api=importlib.import_module('photorecipelab.app')
    monkeypatch.setattr(api,'ASSETS',AssetStore(tmp_path))
    monkeypatch.setattr(api,'_inspect_one',lambda path:{})
    monkeypatch.setattr(sample_packs,'requirements',lambda *a:[])
    recipe=next(r for r in sample_packs.algorithm_examples()['items'] if r['method']=='focus')
    pack=sample_packs.entry(recipe['pack_id']);folder=tmp_path/'sample';folder.mkdir()
    files=[]
    for i,name in enumerate(recipe['files']):
        path=folder/name
        Image.new('RGB',(24,24),(i*10,40,80)).save(path)
        files.append({'name':name,'bytes':path.stat().st_size,'sha256':model_manager.sha256(path),'order':i})
    monkeypatch.setattr(sample_packs,'entry',lambda _: {**pack,'files':files})
    monkeypatch.setattr(sample_packs,'folder',lambda _:folder)
    monkeypatch.setattr(sample_packs,'installed',lambda _:True)
    client=TestClient(api.app)
    result=client.post('/api/algorithm-examples/focus/import')
    assert result.status_code==200,result.text
    assert [i['name'] for i in result.json()['items']]==recipe['files']
    assert result.json()['recipe']==recipe and result.json()['batch_id']
    assert client.post('/api/algorithm-examples/no-such/import').status_code==404
    assert client.post('/api/algorithm-examples/focus/import',headers={'origin':'https://other.example'}).status_code==403
