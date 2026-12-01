"""Persist exposure preparation; confirm precisely the inspected pixels."""
import json
from pathlib import Path
import shutil
import zipfile

import cv2
import numpy as np

from .hdr_quality import render_exposure
from .model_manager import sha256
from .task_control import checkpoint

REVIEW_FILES={'hdr_review.json','hdr_inputs.zip','hdr_reference.png',
              'hdr_preview.jpg','ghost_mask.png','fusion_report.json'}


def save_review(folder, images, prepared, motion, report, valid_masks=None):
    from .operations import _write
    reference=report['reference_index']
    _write(folder/'hdr_reference.png',images[reference])
    tiles=[]
    for index,image in enumerate(images):
        checkpoint('保存曝光预览')
        scale=min(1,480/image.shape[1]);w=max(1,round(image.shape[1]*scale));h=max(1,round(image.shape[0]*scale))
        tile=cv2.resize(image,(w,h),interpolation=cv2.INTER_AREA)
        tile=cv2.copyMakeBorder(tile,26,0,0,0,cv2.BORDER_CONSTANT)
        cv2.putText(tile,f'Frame {index}'+(' / REFERENCE' if index==reference else ''),
                    (8,18),cv2.FONT_HERSHEY_SIMPLEX,.5,(255,255,255),1,cv2.LINE_AA)
        tiles.append(tile)
    overlay=images[reference].copy();selected=motion>0
    overlay[selected]=np.uint8(.5*overlay[selected]+.5*np.float32([0,0,255]))
    tile=cv2.resize(overlay,(w,h),interpolation=cv2.INTER_AREA)
    tile=cv2.copyMakeBorder(tile,26,0,0,0,cv2.BORDER_CONSTANT)
    cv2.putText(tile,'Protected regions / red',(8,18),cv2.FONT_HERSHEY_SIMPLEX,.5,(255,255,255),1,cv2.LINE_AA)
    tiles.append(tile)
    if len(tiles)%2:tiles.append(np.zeros_like(tiles[0]))
    _write(folder/'hdr_preview.jpg',np.vstack([np.hstack(tiles[i:i+2]) for i in range(0,len(tiles),2)]))
    with zipfile.ZipFile(folder/'hdr_inputs.zip','w',compression=zipfile.ZIP_STORED) as archive:
        for index,image in enumerate(prepared):
            checkpoint('保存已检查的融合输入')
            ok,encoded=cv2.imencode('.png',image,[cv2.IMWRITE_PNG_COMPRESSION,1])
            if not ok:raise ValueError('无法保存曝光融合输入')
            archive.writestr(f'{index:04d}.png',encoded.tobytes())
    data={'version':1,'frames':len(prepared),'size':list(prepared[0].shape[1::-1]),'reference_index':reference}
    names=set(REVIEW_FILES)
    masked=[i for i,mask in enumerate(valid_masks or []) if mask is not None]
    if masked:
        with zipfile.ZipFile(folder/'hdr_masks.zip','w',compression=zipfile.ZIP_STORED) as archive:
            for index in masked:
                checkpoint('冻结曝光几何有效区域')
                ok,encoded=cv2.imencode('.png',valid_masks[index])
                if not ok:raise ValueError('无法保存曝光有效掩膜')
                archive.writestr(f'{index:04d}.png',encoded.tobytes())
        data.update(version=2,masked_frames=masked)
        names|={'hdr_masks.zip','hdr_coverage.tiff'}
    (folder/'hdr_review.json').write_text(json.dumps(data,indent=2),encoding='utf8')
    return {'version':data['version'],'hashes':{name:sha256(folder/name) for name in sorted(names)}}


def reviewed_inputs(folder,receipt):
    version=receipt.get('version');names=set(REVIEW_FILES)
    if version==2:names|={'hdr_masks.zip','hdr_coverage.tiff'}
    if version not in {1,2} or set(receipt.get('hashes',{}))!=names:
        raise ValueError('曝光预览记录无效，请重新预览')
    for name in sorted(names):
        checkpoint('核对曝光预览文件')
        if sha256(folder/name)!=receipt['hashes'][name]:
            raise ValueError('曝光预览或融合输入已改变，请重新预览并检查')
    data=json.loads((folder/'hdr_review.json').read_text(encoding='utf8'))
    if version==2:
        n=data.get('frames');masked=data.get('masked_frames')
        if (data.get('version')!=2 or type(n) is not int or not 2<=n<=120
                or not isinstance(masked,list) or not masked
                or any(type(i) is not int or not 0<=i<n for i in masked) or sorted(set(masked))!=masked):
            raise ValueError('曝光有效掩膜记录无效')
    return data


def fuse_confirmed(folder,receipt,dest,source_job):
    from .operations import _write
    folder=Path(folder);dest=Path(dest)
    data=reviewed_inputs(folder,receipt)
    images=[]
    with zipfile.ZipFile(folder/'hdr_inputs.zip') as archive:
        for index in range(data['frames']):
            checkpoint('读取已确认的曝光输入')
            image=cv2.imdecode(np.frombuffer(archive.read(f'{index:04d}.png'),np.uint8),cv2.IMREAD_COLOR)
            if image is None or list(image.shape[1::-1])!=data['size']:
                raise ValueError('曝光确认输入尺寸不一致')
            images.append(image)
    masks=[None]*len(images)
    if receipt['version']==2:
        with zipfile.ZipFile(folder/'hdr_masks.zip') as archive:
            for index in data['masked_frames']:
                checkpoint('读取已确认的曝光有效区域')
                masks[index]=cv2.imdecode(np.frombuffer(archive.read(f'{index:04d}.png'),np.uint8),cv2.IMREAD_UNCHANGED)
                if masks[index] is None:raise ValueError('曝光确认掩膜损坏')
    result=render_exposure(images,valid_masks=masks)
    dest.mkdir(parents=True,exist_ok=True);_write(dest/'fusion.png',result)
    report=json.loads((folder/'fusion_report.json').read_text(encoding='utf8'))
    report.update({'phase':'fusion','source_job':source_job,'source_receipt':receipt,
        'geometry_recomputed':False,'motion_recomputed':False,'original_sources_decoded_again':False})
    (dest/'fusion_report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    outputs=['fusion.png','fusion_report.json']
    if receipt['version']==2:
        shutil.copyfile(folder/'hdr_coverage.tiff',dest/'hdr_coverage.tiff');outputs.append('hdr_coverage.tiff')
    return {'method':'hdr_fusion','outputs':outputs,'hdr_confirmation':report,
        'detail':'使用预览冻结的曝光输入融合；参考帧、运动保护、配准和裁切沿用已检查结果'}
