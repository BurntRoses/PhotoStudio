"""Versioned offline sample sequences. Original assets live outside Git."""
from __future__ import annotations
import json
import importlib.util
from functools import lru_cache
import re
import subprocess
import os
from pathlib import Path
import sys
from fastapi import HTTPException
from .model_manager import sha256


def manifest_path():
    return Path(getattr(sys,'_MEIPASS',Path(__file__).resolve().parents[3]))/'packages'/'contracts'/'sample-packs.json'


def manifest():return json.loads(manifest_path().read_text(encoding='utf8'))


def sample_root():
    if os.environ.get('PRL_SAMPLE_ROOT'):return Path(os.environ['PRL_SAMPLE_ROOT']).resolve()
    return Path(os.environ.get('PRL_WORKSPACE','./workspace')).resolve()/'samples'


def entry(pack_id):
    pack=next((p for p in manifest()['packs'] if p['id']==pack_id),None)
    if not pack:raise HTTPException(404,'样片包不存在')
    return pack


def folder(pack):
    local=sample_root()/pack['id']/pack['version']
    if os.environ.get('PRL_SAMPLE_ROOT') or _verified(local,pack):return local
    bundled=Path(getattr(sys,'_MEIPASS',Path(__file__).resolve().parents[3]))/'samples'/pack['id']/pack['version']
    return bundled if _verified(bundled,pack) else local


def _verified(base,pack):
    try:
        receipt=json.loads((base/'verified.json').read_text(encoding='utf8'))
        return receipt.get('version')==pack['version'] and receipt.get('hashes')==[f['sha256'] for f in pack['files']] and all((base/f['name']).stat().st_size==f['bytes'] for f in pack['files'])
    except (OSError,ValueError):return False


def installed(pack):return _verified(folder(pack),pack)


@lru_cache(maxsize=8)
def _siril_ready(binary, modified):
    try:
        result=subprocess.run([binary,'--version'],capture_output=True,text=True,timeout=3)
        return result.returncode==0 and bool(re.search(r'(?<!\d)1\.4\.4(?!\d)',result.stdout+result.stderr))
    except (OSError,subprocess.TimeoutExpired):return False


def requirements(pack,method=None,parameters=None):
    method=method or pack['method']
    if method=='moon' and (parameters or {}).get('moon_backend')=='pss':
        from .lunar_pss import pss_binary
        return [{'name':'PlanetarySystemStacker CLI（PRL_PSS）','available':bool(pss_binary()),
                 'url':'https://github.com/Rolf-Hempel/PlanetarySystemStacker'}]
    if method=='motion_trail' and (parameters or {}).get('motion_selection')=='sam2':
        from .motion_video import verified_sam2
        try:verified_sam2();ready=True
        except ValueError:ready=False
        return [{'name':'SAM2 视频分割运行时与固定权重','available':ready,
                 'url':'https://huggingface.co/facebook/sam2.1-hiera-tiny'}]
    if (method=='super_resolution' and (parameters or {}).get('sr_stage')!='prepare'
            and (parameters or {}).get('sr_strength',.9)>0):
        from .resolution import model_status
        status=model_status()
        scale=int((parameters or {}).get('sr_scale','2'))
        model=next(item for item in status['items'] if item['scale']==scale)
        return [{'name':'torch 超分辨率运行时','available':status['runtime_installed'],'url':'https://pytorch.org/'},
                {'name':f'EDSR {scale}× 权重','available':model['installed'],'url':model['url']}]
    if method=='colmap3d':
        from .operations import colmap_binary
        return [{'name':'COLMAP','available':bool(colmap_binary()),'url':'https://colmap.github.io/install.html'}]
    if method=='astro_stack':
        from .astronomy import siril_binary
        try:
            binary=siril_binary();ready=_siril_ready(binary,Path(binary).stat().st_mtime_ns)
        except Exception:ready=False
        return [{'name':'Siril 1.4.4','available':ready,'url':'https://siril.org/download/'}]
    if any(f['name'].lower().endswith(('.nef','.dng','.arw')) for f in pack['files']):
        return [{'name':'RAW 解码组件','available':importlib.util.find_spec('rawpy') is not None,'url':'https://github.com/BurntRoses/PhotoStudio#快速开始'}]
    return []


def catalog():
    data=manifest()
    return {'version':data['version'],'complete_coverage':data['complete_coverage'],'items':[{**p,'installed':installed(p),'requirements':requirements(p),'poster_url':('/studio-assets/assets/examples/'+p['poster'] if p.get('poster') else f"/api/sample-packs/{p['id']}/preview")} for p in data['packs']]}


def import_pack(pack_id,assets,inspect=None,selection=None):
    pack=entry(pack_id)
    if not installed(pack):raise HTTPException(409,'此示例的原尺寸照片序列尚未下载，请在示例卡片中选择“下载样片”')
    base=folder(pack)
    files = pack['files'] if selection is None else [next(f for f in pack['files'] if f['name']==name) for name in selection]
    for f in files:
        path=base/f['name']
        if sha256(path)!=f['sha256']:raise HTTPException(422,'样片校验失败，请重新安装：'+f['name'])
    items=[]
    for f in files:
        item=assets.add(base/f['name'],f['name'],'sample:'+pack_id,f"sample:{pack_id}:{pack['version']}:{f['order']}")
        if inspect:item=assets.detail(item['id'],inspect)
        assets.trash([item['id']],False);items.append({**item,'role':f.get('role','light')})
    return {'items':items,'example':{**pack,'method':pack['method']}}


def algorithm_examples():
    return json.loads((manifest_path().parent/'algorithm-examples.json').read_text(encoding='utf8'))
