"""Frozen lossless orbit candidates, manual angle order and one shared crop."""
import json
import shutil
import zipfile
from pathlib import Path
import cv2
import numpy as np
from .model_manager import sha256
from .task_control import checkpoint

CORE={'viewer.html','turntable_report.json','turntable_contact_sheet.jpg','turntable_review.json','turntable_descriptors.npz'}


def make_receipt(folder,count):
    names=CORE|{f'frames/{i:04d}.png' for i in range(count)}
    return {'version':1,'frame_count':count,'hashes':{name:sha256(folder/name) for name in sorted(names)}}


def reviewed(folder,receipt,keep_frames=None,rect=None):
    count=receipt.get('frame_count')
    if receipt.get('version')!=1 or type(count) is not int or not 4<=count<=600:
        raise ValueError('转台候选记录无效，请重新预览')
    expected=CORE|{f'frames/{i:04d}.png' for i in range(count)}
    if set(receipt.get('hashes',{}))!=expected:raise ValueError('转台候选文件列表无效')
    for name in sorted(expected):
        checkpoint('核对转台工作像素和检查记录')
        if sha256(folder/name)!=receipt['hashes'][name]:raise ValueError('转台候选或检查文件已改变，请重新预览')
    data=json.loads((folder/'turntable_review.json').read_text(encoding='utf8'))
    if data.get('version')!=1 or len(data.get('frames',[]))!=count:raise ValueError('转台帧列表无效')
    keep=list(range(count)) if keep_frames is None else keep_frames
    if not 4<=len(keep)<=count or len(set(keep))!=len(keep) or any(type(i) is not int or not 0<=i<count for i in keep):
        raise ValueError('请按需要的角度顺序选择至少4帧，序号不可重复或越界')
    if rect is not None:
        if len(rect)!=4 or any(type(v) is not int for v in rect):raise ValueError('统一裁切必须是四个整数像素')
        x,y,w,h=rect
        if min(x,y)<0 or min(w,h)<16 or any(x+w>data['frames'][i]['size'][0] or y+h>data['frames'][i]['size'][1] for i in keep):
            raise ValueError('统一裁切越界或小于16像素；必须适用于每张选定工作帧')
    return data,list(keep)


def package(folder,data):
    (folder/'manifest.json').write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf8')
    with zipfile.ZipFile(folder/'complete_result.zip','w',compression=zipfile.ZIP_DEFLATED,compresslevel=4) as archive:
        for name in data['outputs']+['manifest.json']:
            checkpoint('打包转台查看器和检查文件')
            archive.write(folder/name,arcname=name)
        for name in data['frame_files']:
            checkpoint('打包已编码转台工作帧')
            archive.write(folder/name,arcname=name,compress_type=zipfile.ZIP_STORED)
    data['outputs'].append('complete_result.zip')


def export_confirmed(folder,receipt,dest,source_job,keep_frames=None,rect=None):
    from .turntable_quality import report,contact_sheet
    from .geometry_viewers import write_turntable_viewer
    from .operations import _write
    from .image_io import imread
    data,keep=reviewed(folder,receipt,keep_frames,rect);dest=Path(dest);(dest/'frames').mkdir(parents=True,exist_ok=True)
    options=data['options'];extension='png' if options['image_format']=='png' else 'jpg';files=[];samples=[]
    picks=set(np.unique(np.linspace(0,len(keep)-1,min(20,len(keep))).astype(int)).tolist())
    for order,index in enumerate(keep):
        checkpoint(f'导出已检查转台帧 {order+1}/{len(keep)}')
        source=folder/f'frames/{index:04d}.png';name=f'frames/{order:04d}.{extension}';target=dest/name
        image=None
        if rect is None and extension=='png':shutil.copyfile(source,target)
        else:
            image=imread(source)
            if rect is not None:
                x,y,w,h=rect;image=image[y:y+h,x:x+w]
            _write(target,image)
        files.append(name)
        if order in picks:
            if image is None:image=imread(target)
            scale=min(1,200/max(image.shape[:2]));samples.append(cv2.resize(image,(max(1,round(image.shape[1]*scale)),max(1,round(image.shape[0]*scale))),interpolation=cv2.INTER_AREA))
    with np.load(folder/'turntable_descriptors.npz',allow_pickle=False) as archive:
        appearances=archive['appearance'][keep];valid=archive['valid'][keep]
    records=[data['frames'][i]['diagnostics'] for i in keep];names=[data['frames'][i]['filename'] for i in keep]
    quality=report(appearances,valid,records,names,duplicate_threshold=options['duplicate_threshold'])
    groups={}
    for order,index in enumerate(keep):groups.setdefault(data['frames'][index]['pixel_sha256'],[]).append(order)
    quality['exact_working_pixel_groups']=[indices for indices in groups.values() if len(indices)>1]
    quality.update(phase='confirmed',source_job=source_job,source_receipt=receipt,selected_preview_indices=keep,crop_rect=rect,
        output_sizes=[[rect[2],rect[3]] if rect else data['frames'][i]['size'] for i in keep],
        originals_decoded_again=False,geometry_recomputed=False,pose_alignment=False,resampling='none; shared integer slice' if rect else 'none',
        native_quality_recomputed=False,adjacency_recomputed_from_frozen_descriptors=True,
        quality_coordinates='pre-crop preview pixels; crop quality itself not re-estimated',options=options,
        pixels_reencoded=rect is not None or extension=='jpg',png_bytes_identical=rect is None and extension=='png')
    (dest/'turntable_report.json').write_text(json.dumps(quality,ensure_ascii=False,indent=2),encoding='utf8')
    contact_sheet(samples,dest,label_indices=[keep[i] for i in sorted(picks)])
    write_turntable_viewer(dest/'viewer.html',files,autoplay=options['autoplay'],speed=options['speed'],reverse=options['reverse'])
    result={'method':'spin360','outputs':['viewer.html','turntable_contact_sheet.jpg','turntable_report.json'],
        'frame_files':files,'warnings':quality['warnings'],'turntable_confirmation':quality,'detail':'按确认顺序导出已保存工作像素与统一裁切；不对齐不同视角或重读原片'}
    package(dest,result);return result
