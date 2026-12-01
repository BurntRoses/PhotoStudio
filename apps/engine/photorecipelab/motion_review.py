"""Confirm saved subject masks without repeating decoding, geometry or SAM2."""
import json
from pathlib import Path
import zipfile

import cv2
import numpy as np

from .model_manager import sha256
from .motion_blend import MotionBlend
from .task_control import checkpoint
from .image_io import imread

REVIEW_FILES={'motion_review.json','motion_layers.zip','background.png',
              'motion_masks.zip','motion_preview.jpg','motion_report.json'}

def save_layer(archive, index, image, mask, weight):
    points=cv2.findNonZero(mask)
    if points is None:return None
    x,y,w,h=cv2.boundingRect(points)
    for suffix,array in [('pixels',image[y:y+h,x:x+w]),('mask',mask[y:y+h,x:x+w])]:
        ok,encoded=cv2.imencode('.png',array,[cv2.IMWRITE_PNG_COMPRESSION,1])
        if not ok:raise ValueError('无法保存运动确认图层')
        archive.writestr(f'{index:04d}-{suffix}.png',encoded.tobytes())
    return {'index':index,'rect':[x,y,x+w,y+h],'weight':weight}


def seal_review(folder, layers, shape, opacity, colour_space):
    data={'version':1,'size':list(shape[1::-1]),'layers':layers,'opacity':opacity,'colour_space':colour_space}
    (folder/'motion_review.json').write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf8')
    return {'version':1,'hashes':{name:sha256(folder/name) for name in sorted(REVIEW_FILES)}}


def reviewed_layers(folder, receipt, keep_frames):
    names=REVIEW_FILES
    if receipt.get('version')!=1 or set(receipt.get('hashes',{}))!=names:
        raise ValueError('运动预览记录无效，请重新预览')
    for name in sorted(names):
        checkpoint('核对运动预览文件')
        if sha256(folder/name)!=receipt['hashes'][name]:
            raise ValueError('运动预览图层或背景已改变，请重新预览并检查')
    data=json.loads((folder/'motion_review.json').read_text(encoding='utf8'))
    available=[entry['index'] for entry in data['layers']]
    keep=available if keep_frames is None else keep_frames
    if (not keep or len(keep)!=len(set(keep)) or
            any(type(index) is not int or index not in available for index in keep)):
        raise ValueError('请保留至少一个已分割帧；帧序号不可重复或超出预览范围')
    return data,sorted(keep)


def composite_confirmed(folder, receipt, keep_frames, dest, source_job):
    from .operations import _write
    data,keep=reviewed_layers(folder,receipt,keep_frames)
    background=imread(folder/'background.png')
    if background is None or list(background.shape[1::-1])!=data['size']:
        raise ValueError('运动背景无法读取或尺寸已改变')
    blend=MotionBlend(background,data['opacity'],data['colour_space'])
    with zipfile.ZipFile(folder/'motion_layers.zip') as archive:
        for entry in data['layers']:
            if entry['index'] not in keep:continue
            checkpoint('合成已确认主体图层')
            prefix=f"{entry['index']:04d}"
            pixels=cv2.imdecode(np.frombuffer(archive.read(prefix+'-pixels.png'),np.uint8),cv2.IMREAD_COLOR)
            mask=cv2.imdecode(np.frombuffer(archive.read(prefix+'-mask.png'),np.uint8),cv2.IMREAD_GRAYSCALE)
            x0,y0,x1,y1=entry['rect']
            if (pixels is None or mask is None or pixels.shape[:2]!=(y1-y0,x1-x0) or
                    mask.shape!=pixels.shape[:2]):raise ValueError('运动确认图层尺寸不一致')
            blend.add(pixels,mask,entry['rect'],entry['weight'])
    result,mask=blend.finish()
    dest=Path(dest);dest.mkdir(parents=True,exist_ok=True)
    _write(dest/'motion_composite.png',result);_write(dest/'motion_mask.png',mask)
    report={'pipeline':'motion-reviewed-layers-v1','source_job':source_job,'source_receipt':receipt,
        'kept_frames':keep,'excluded_frames':[e['index'] for e in data['layers'] if e['index'] not in keep],
        'colour_space':data['colour_space'],'opacity':data['opacity'],
        'geometry_recomputed':False,'segmentation_recomputed':False,'sources_decoded_again':False}
    (dest/'motion_confirmation.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    return {'method':'motion_trail','outputs':['motion_composite.png','motion_mask.png','motion_confirmation.json'],
        'motion_confirmation':report,'detail':'复用已确认掩膜和像素合成；未重复配准、裁切或主体分割'}
