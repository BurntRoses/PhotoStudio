#!/usr/bin/env python3
"""Rebuild open example derivatives from pinned sources, validating originals."""
import hashlib
import io
import json
from pathlib import Path
from urllib.request import Request, urlopen
from PIL import Image, ImageCms, ImageOps

ROOT = Path(__file__).resolve().parents[1] / 'apps' / 'studio-web' / 'assets' / 'examples'


def main():
    items = json.loads((ROOT / 'manifest.json').read_text())['items']
    srgb = ImageCms.ImageCmsProfile(ImageCms.createProfile('sRGB'))
    for item in items:
        req = Request(item['original_url'], headers={'User-Agent':'PhotoStudio/1.1 open-source examples'})
        with urlopen(req, timeout=90) as response:
            content = response.read(60 * 1024 * 1024 + 1)
        if len(content) > 60 * 1024 * 1024 or hashlib.sha256(content).hexdigest() != item['original_sha256']:
            raise RuntimeError('Original changed: ' + item['id'])
        with Image.open(io.BytesIO(content)) as source:
            image = ImageOps.exif_transpose(source)
            icc = image.info.get('icc_profile')
            image = ImageCms.profileToProfile(image, ImageCms.ImageCmsProfile(io.BytesIO(icc)), srgb, outputMode='RGB') if icc else image.convert('RGB')
            image.thumbnail((2400,2400), Image.Resampling.LANCZOS)
            image.save(ROOT / item['file'], quality=90, optimize=True, icc_profile=srgb.tobytes())
            ImageOps.fit(image,(640,420),method=Image.Resampling.LANCZOS,centering=tuple(item['poster_center'])).save(ROOT / item['poster'],quality=85,optimize=True)
        checksum = hashlib.sha256((ROOT/item['file']).read_bytes()).hexdigest()
        print(item['id'], checksum, 'MATCH' if checksum==item['sha256'] else 'ENCODER DIFF: review derivative before updating manifest')


if __name__ == '__main__': main()
