"""Frozen SfM inputs with explicit camera geometry and minimal focal hints."""
from __future__ import annotations

import json
import math
import shutil
import struct
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, TiffImagePlugin

from .model_manager import sha256
from .task_control import checkpoint

CORE = {'reconstruction_preparation.json', 'reconstruction_contact_sheet.jpg'}


def _positive(value):
    try:
        if isinstance(value, tuple): value = value[0] / value[1]
        value = float(value)
        return value if math.isfinite(value) and value > 0 else None
    except (TypeError, ValueError, ZeroDivisionError, OverflowError): return None


def camera_metadata(path):
    """Header only; never copy GPS, serial numbers, timestamps or maker notes."""
    try:
        with Image.open(path) as image:
            exif = image.getexif(); block = exif.get_ifd(0x8769)
            text = lambda tag: str(exif.get(tag, '')).strip()[:128]
            orientation = exif.get(274, 1)
            return {'source_size': list(image.size), 'orientation': orientation if orientation in range(1,9) else None,
                    'jpeg_passthrough_eligible':image.format=='JPEG' and image.mode in {'RGB','L'} and not image.info.get('icc_profile') and orientation==1,
                    'make': text(271), 'model': text(272),
                    'lens': str(block.get(42036, '')).strip()[:128],
                    'focal_mm': _positive(block.get(37386, exif.get(37386))),
                    'focal_35mm': _positive(block.get(41989, exif.get(41989))),
                    'digital_zoom': _positive(block.get(41988, exif.get(41988)))}
    except (OSError, ValueError, TypeError, ZeroDivisionError, OverflowError):
        return {'source_size': None, 'orientation': None, 'jpeg_passthrough_eligible':False, 'make': '', 'model': '', 'lens': '',
                'focal_mm': None, 'focal_35mm': None, 'digital_zoom': None}


def camera_decision(records, mode='auto'):
    if mode not in {'auto','shared','independent'}: raise ValueError('不支持的 COLMAP 相机内参模式')
    sizes = {tuple(r['size']) for r in records if r.get('size')}
    same_size = len(sizes) == 1 and all(r.get('size') for r in records)
    if mode == 'shared' and not same_size:
        raise ValueError('共享内参要求所有准备图像尺寸相同；请选择自动或独立内参，不要强行拉伸或裁切不同视角')
    signatures = []
    for record in records:
        meta = record['camera']
        complete = bool(meta['model'] and meta['focal_mm'] and meta['source_size'] and meta['orientation'])
        signatures.append((meta['make'],meta['model'],meta['lens'],meta['focal_mm'],meta['focal_35mm'],
                           meta['digital_zoom'],tuple(meta['source_size'] or ()),meta['orientation']) if complete else None)
    complete = bool(signatures) and all(s is not None for s in signatures)
    automatic = complete and same_size and len(set(signatures)) == 1
    shared = bool(automatic if mode == 'auto' else mode == 'shared')
    return shared, {'requested':mode,'shared':shared,'complete_exif':complete,'same_working_size':same_size,
        'basis': 'matching camera/lens/focal, source dimensions/orientation and working dimensions' if mode=='auto' and shared
                 else 'missing/mixed camera geometry; independent intrinsics' if mode=='auto' else 'explicit-user-setting',
        'calibration_claim':'EXIF is an approximate starting hint, not calibrated or fixed intrinsics',
        'warnings':[] if shared else ['独立内参可能需要更多重叠与纹理；不会把不同尺寸或方向强行配准成同一图']}


def focal_exif(meta):
    """Only physical focal hints; omit pixel-density tags invalidated by resize."""
    exif = Image.Exif(); block = {}
    if meta.get('focal_mm'): block[37386] = TiffImagePlugin.IFDRational(meta['focal_mm'])
    value = meta.get('focal_35mm')
    if value and value == int(value) and value <= 65535: block[41989] = int(value)
    if not block: return b''
    for key,tag in [('make',271),('model',272)]:
        value = meta.get(key,'')
        if value and value.isascii(): exif[tag] = value
    # Orientation has already been applied to the pixels. Do not invent a
    # gravity pose prior by labelling every prepared image Orientation=1.
    exif[0x8769] = block
    return exif.tobytes()


def write_working(path, image, meta):
    from .operations import _write
    exif = focal_exif(meta)
    if path.suffix == '.png':
        Image.fromarray(np.ascontiguousarray(image[...,::-1])).save(path, compress_level=1, exif=exif)
    else:
        _write(path,image)
        if exif:
            # Add APP1 to the already encoded JPEG. No second JPEG encoding.
            encoded = path.read_bytes()
            if not encoded.startswith(b'\xff\xd8') or len(exif)+2 > 65535: raise ValueError('准备 JPEG 元数据无效')
            path.write_bytes(encoded[:2]+b'\xff\xe1'+struct.pack('>H',len(exif)+2)+exif+encoded[2:])


def prepare(paths, dest, max_edge, options):
    from .operations import read_image
    from .frame_quality import evaluate_frame
    from .turntable_quality import contact_sheet
    folder = dest/'colmap/images'; folder.mkdir(parents=True,exist_ok=True)
    picks = set(np.linspace(0,len(paths)-1,min(20,len(paths)),dtype=int).tolist()); samples=[]; records=[]
    edge = min(max_edge,options['image_max_edge']) if max_edge > 0 else options['image_max_edge']
    for index,path in enumerate(paths):
        checkpoint(f'准备三维视角 {index+1}/{len(paths)}')
        image = read_image(path,edge); camera = camera_metadata(path)
        passthrough=options['image_format']=='source' and camera['jpeg_passthrough_eligible'] and camera['source_size']==[image.shape[1],image.shape[0]]
        extension='jpg' if passthrough or options['image_format']=='jpeg' else 'png'
        name = f'image_{index:04d}.{extension}'
        if passthrough:shutil.copyfile(path,folder/name)
        else:write_working(folder/name,image,camera)
        if extension=='jpg' and not passthrough:
            from .image_io import imread
            image=imread(folder/name)
        records.append({'filename':path.name,'working_name':name,'size':[image.shape[1],image.shape[0]],
            'camera':camera,'quality':evaluate_frame(image,region='full',heatmap_edge=96)[0],
            'encoding':'original-JPEG-bytes' if passthrough else 'lossless-working-PNG' if extension=='png' else 'single-JPEG-encoding',
            'metadata':'original EXIF retained locally; COLMAP can read its original focal/gravity/GPS hints' if passthrough else 'minimal Make/Model and physical focal hints; no source orientation or other EXIF'})
        if index in picks:
            scale=min(1,200/max(image.shape[:2]));samples.append(cv2.resize(image,(max(1,round(image.shape[1]*scale)),max(1,round(image.shape[0]*scale))),interpolation=cv2.INTER_AREA))
    shared,decision = camera_decision(records,options['camera_mode'])
    data={'version':1,'frames':records,'options':options,'intrinsics':decision,'working_max_edge':edge,
        'pixel_interpretation':'8-bit sRGB working decode; PNG preserves these pixels, not RAW precision',
        'preparation':'EXIF orientation and bounded resize only; no 2D pose alignment, crop, padding or upscaling',
        'focal_metadata':'Original JPEG copies retain original local metadata. Re-encoded inputs carry only Make/Model and physical focal hints, with density/orientation/GPS/serial/time omitted',
        'indexing':'API preview indices are zero-based; contact sheet labels are one-based',
        'quality_semantics':'native working detail/noise only; texture and scores do not prove parallax, overlap or valid SfM',
        'warnings':decision['warnings']+['需要真实相机平移；纯旋转、反光、透明或运动主体可能无法可靠重建']}
    (dest/'reconstruction_preparation.json').write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf8')
    contact_sheet(samples,dest,label_indices=sorted(picks))
    (dest/'turntable_contact_sheet.jpg').replace(dest/'reconstruction_contact_sheet.jpg')
    return data


def receipt(folder,data):
    names=CORE|{'colmap/images/'+r['working_name'] for r in data['frames']}
    return {'version':1,'frame_count':len(data['frames']),'hashes':{name:sha256(folder/name) for name in sorted(names)}}


def reviewed(folder,proof,keep_frames=None):
    count=proof.get('frame_count')
    if proof.get('version')!=1 or type(count) is not int or not 12<=count<=600:raise ValueError('三维准备记录无效，请重新预览')
    hashes=proof.get('hashes',{})
    # Validate all paths before opening records from disk.
    allowed=CORE|{f'colmap/images/image_{i:04d}.{suffix}' for i in range(count) for suffix in ('png','jpg')}
    if not CORE<=hashes.keys() or not set(hashes)<=allowed or len(hashes)!=count+len(CORE):raise ValueError('三维准备文件列表无效')
    for name,digest in hashes.items():
        checkpoint('核对三维准备像素及相机记录')
        if sha256(folder/name)!=digest:raise ValueError('三维准备像素或相机记录已改变，请重新预览')
    data=json.loads((folder/'reconstruction_preparation.json').read_text(encoding='utf8'))
    if data.get('version')!=1 or len(data.get('frames',[]))!=count:raise ValueError('三维准备视角记录无效')
    expected=CORE|{'colmap/images/'+r['working_name'] for r in data['frames']}
    if set(hashes)!=expected:raise ValueError('三维准备视角与文件不一致')
    keep=list(range(count)) if keep_frames is None else keep_frames
    if not 12<=len(keep)<=count or any(type(i) is not int or not 0<=i<count for i in keep) or len(set(keep))!=len(keep):
        raise ValueError('请按拍摄顺序选择至少12个不重复且有效的视角')
    return data,list(keep)


def reconstruct_confirmed(folder,proof,dest,source_job,keep_frames=None,log=lambda message:None):
    from .operations import _run_colmap_prepared,package_reconstruction
    data,keep=reviewed(folder,proof,keep_frames);target=dest/'colmap/images';target.mkdir(parents=True,exist_ok=True)
    selected=[]
    for index,source_index in enumerate(keep):
        checkpoint('复用已确认三维准备图像')
        record=dict(data['frames'][source_index]);source=folder/'colmap/images'/record['working_name']
        record['working_name']=f'image_{index:04d}{source.suffix}';shutil.copyfile(source,target/record['working_name']);selected.append(record)
    options=data['options'];_,decision=camera_decision(selected,options['camera_mode'])
    data.update(frames=selected,intrinsics=decision,source_job=source_job,selected_preview_indices=keep,
                originals_decoded_again=False,geometry_recomputed=False,working_bytes_identical=True,
                warnings=decision['warnings']+['需要真实相机平移；纯旋转、反光、透明或运动主体可能无法可靠重建'])
    shutil.copyfile(folder/'reconstruction_contact_sheet.jpg',dest/'reconstruction_contact_sheet.jpg')
    data['contact_sheet_coordinates']='original preview indices; not regenerated after selection'
    (dest/'reconstruction_preparation.json').write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf8')
    result=_run_colmap_prepared(data,dest,log)
    result['reconstruction_confirmation']={'source_job':source_job,'selected_preview_indices':keep,
        'originals_decoded_again':False,'working_bytes_identical':True,'source_receipt':proof}
    package_reconstruction(dest,result);return result
