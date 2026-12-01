"""Sample archives must respect byte ranges, cache boundaries and ZIP members."""
import importlib.util
import io
from pathlib import Path
import zipfile

import httpx
import pytest

SOURCE=Path(__file__).resolve().parents[1]/'scripts'/'sample_archive.py'
spec=importlib.util.spec_from_file_location('sample_archive',SOURCE)
archive=importlib.util.module_from_spec(spec);spec.loader.exec_module(archive)


def test_remote_zip_member_reads_and_cached_range_reuse(tmp_path,monkeypatch):
    buffer=io.BytesIO()
    with zipfile.ZipFile(buffer,'w') as z:
        z.writestr('photos/frame.fit',bytes(range(256))*11000)
    data=buffer.getvalue();requests=[];client=httpx.Client
    def respond(req):
        a,b=map(int,req.headers['range'][6:].split('-'));requests.append((a,b))
        return httpx.Response(206,headers={'content-range':f'bytes {a}-{b}/{len(data)}'},content=data[a:b+1])
    monkeypatch.setattr(httpx,'Client',lambda **kw:client(transport=httpx.MockTransport(respond)))
    with archive.RemoteZip('https://example.org/archive.zip',len(data),tmp_path) as stream:
        assert stream.seek(-12,2)==len(data)-12
        assert stream.read()==data[-12:]
        stream.seek(0)
        with zipfile.ZipFile(stream) as z:assert z.read('photos/frame.fit')==bytes(range(256))*11000
        before=len(requests);stream.seek(1048500);assert stream.read(400)==data[1048500:1048900]
        assert len(requests)==before
        with pytest.raises(ValueError):stream.seek(-1)


def test_remote_zip_rejects_a_server_ignoring_range(tmp_path,monkeypatch):
    client=httpx.Client
    monkeypatch.setattr(httpx,'Client',lambda **kw:client(transport=httpx.MockTransport(lambda req:httpx.Response(200,content=b'full'))))
    with archive.RemoteZip('https://example.org/archive.zip',4,tmp_path) as stream:
        with pytest.raises(ValueError,match='range'):stream.read(2)
