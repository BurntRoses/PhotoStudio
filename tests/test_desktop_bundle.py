"""Sample staging is an allowlist, independent from the developer's workspace."""
import hashlib
import importlib.util
import sys
from pathlib import Path

import pytest

def builder():
    scripts=Path(__file__).resolve().parents[1]/'scripts'
    sys.path.insert(0,str(scripts))
    try:
        spec=importlib.util.spec_from_file_location('sample_bundle_builder',scripts/'build_desktop.py')
        module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        return module
    finally:sys.path.remove(str(scripts))

def test_bundle_only_contains_manifest_samples(tmp_path):
    source=tmp_path/'source';folder=source/'demo'/'1';folder.mkdir(parents=True)
    (folder/'photo.jpg').write_bytes(b'sample');(folder/'verified.json').write_text('{}')
    for name in ['private/library.sqlite3','uploads/personal.nef','outputs/result.png','cache/decoded.bin']:
        path=folder/name;path.parent.mkdir(exist_ok=True);path.write_bytes(b'private')
    pack={'id':'demo','version':'1','files':[{'name':'photo.jpg','sha256':hashlib.sha256(b'sample').hexdigest()}]}
    stage=builder().stage_samples(source,tmp_path/'stage',[pack])
    assert {p.name for p in stage.rglob('*') if p.is_file()}=={'photo.jpg','verified.json','ATTRIBUTION.json'}
    assert not any(p.is_symlink() for p in stage.rglob('*'))
    (folder/'photo.jpg').write_bytes(b'corrupt')
    with pytest.raises(ValueError,match='checksum'):builder().stage_samples(source,stage,[pack])


def test_partial_bundle_skips_absent_and_noncommercial_packs(tmp_path):
    source=tmp_path/'source';folder=source/'research'/'1';folder.mkdir(parents=True)
    (folder/'photo.jpg').write_bytes(b'noncommercial')
    packs=[{'id':'missing','version':'1','files':[]},
           {'id':'research','version':'1','release_bundle':False,
            'files':[{'name':'photo.jpg','sha256':hashlib.sha256(b'noncommercial').hexdigest()}]}]
    stage=builder().stage_samples(source,tmp_path/'stage',packs)
    assert not list(stage.iterdir())
