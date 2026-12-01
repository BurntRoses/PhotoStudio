"""Content-addressed grayscale mask resources, referenced by recipes and snapshots."""
import hashlib
import io
import os
from pathlib import Path
import re
from PIL import Image


def root():
    folder=Path(os.environ.get('PRL_WORKSPACE','./workspace')).resolve()/'private'/'masks'
    folder.mkdir(parents=True,exist_ok=True)
    return folder


def save(data):
    if len(data)>16*1024*1024:raise ValueError('蒙版文件超过 16 MB')
    with Image.open(io.BytesIO(data)) as image:
        if image.width*image.height>16_000_000:raise ValueError('蒙版尺寸超过 16 MP')
        stream=io.BytesIO();image.convert('L').save(stream,format='PNG');content=stream.getvalue()
    reference=hashlib.sha256(content).hexdigest();path=root()/(reference+'.png')
    if not path.exists():
        import uuid
        temp=path.with_name(uuid.uuid4().hex+'.tmp');temp.write_bytes(content);temp.replace(path)
    return reference


def path(reference):
    if not isinstance(reference,str) or not re.fullmatch('[a-f0-9]{64}',reference):raise ValueError('蒙版引用无效')
    target=root()/(reference+'.png')
    if not target.is_file():raise ValueError('蒙版资源缺失，请重新创建选区')
    return target
