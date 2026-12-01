"""Colour-independent panorama inspection and confirmed pixel-only cropping."""
from __future__ import annotations
import json
from pathlib import Path

import cv2
import numpy as np

from .model_manager import sha256
from .panorama_quality import validate_panorama_crop
from .task_control import checkpoint
from .image_io import imread


def crop_preview(image,mask,rect):
    h,w=image.shape[:2];scale=min(1.,1200/max(h,w))
    preview=cv2.resize(image,(max(1,round(w*scale)),max(1,round(h*scale))),interpolation=cv2.INTER_AREA)
    invalid=cv2.resize(mask,preview.shape[1::-1],interpolation=cv2.INTER_NEAREST)==0
    preview[invalid]=np.uint8(preview[invalid].astype(np.float32)*.35+np.float32([35,35,190])*.65)
    if rect:
        x,y,cw,ch=rect
        cv2.rectangle(preview,(round(x*scale),round(y*scale)),
                      (round((x+cw-1)*scale),round((y+ch-1)*scale)),(70,240,70),2)
    return preview


def preparation_receipt(folder,full_name,shape):
    return {'version':1,'full_image':full_name,'valid_mask':'panorama_valid_mask.png',
            'full_sha256':sha256(folder/full_name),'mask_sha256':sha256(folder/'panorama_valid_mask.png'),
            'full_size':[int(shape[1]),int(shape[0])],'crop_coordinates':'integer pixels in full panorama'}


def reviewed_inputs(folder,receipt,rect):
    if (receipt.get('version')!=1 or receipt.get('full_image') not in {'panorama.png','panorama_full.png'}
            or receipt.get('valid_mask')!='panorama_valid_mask.png'):
        raise ValueError('全景阶段记录无效，请重新拼接')
    image=folder/receipt['full_image'];mask_path=folder/'panorama_valid_mask.png'
    checkpoint('核对全景阶段文件')
    if sha256(image)!=receipt['full_sha256'] or sha256(mask_path)!=receipt['mask_sha256']:
        raise ValueError('全景图像或有效掩膜已改变，请重新拼接并检查')
    mask=imread(mask_path,cv2.IMREAD_GRAYSCALE)
    if mask is None or list(mask.shape[1::-1])!=receipt['full_size']:
        raise ValueError('全景有效区域尺寸已改变，请重新拼接')
    return image,validate_panorama_crop(mask,rect)


def crop_confirmed(folder,receipt,rect,dest,source_job):
    from .operations import _write
    path,rect=reviewed_inputs(folder,receipt,rect)
    checkpoint('读取已确认完整全景')
    image=imread(path)
    if image is None or list(image.shape[1::-1])!=receipt['full_size']:
        raise ValueError('完整全景图像无法读取或尺寸已改变')
    x,y,w,h=rect
    dest=Path(dest);dest.mkdir(parents=True,exist_ok=True)
    _write(dest/'panorama.png',image[y:y+h,x:x+w])
    report={'pipeline':'panorama-confirmed-integer-crop-v1','source_job':source_job,
            'source_sha256':receipt['full_sha256'],'mask_sha256':receipt['mask_sha256'],
            'source_size':receipt['full_size'],'crop_rect':rect,'output_size':[w,h],
            'geometry_recomputed':False,'resampling':'none; integer pixel slice',
            'validity':'every output pixel belongs to the saved blender support mask'}
    (dest/'panorama_crop_report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    return {'method':'panorama','outputs':['panorama.png','panorama_crop_report.json'],
            'panorama_crop':report,'detail':'已确认全景裁切；仅做整数像素切片，没有重复配准、投影或缩放'}
