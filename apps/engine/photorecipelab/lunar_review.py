"""Inspectable lunar candidates and exact accepted-file export."""
import json
import shutil

import cv2
import numpy as np

from .model_manager import sha256
from .task_control import checkpoint

BASE_FILES={'moon_candidate.png','moon_reference.png','moon_preview.jpg','moon_frames.jpg','moon_quality_report.json','moon_frames.csv'}
REVIEW_FILES=BASE_FILES|{'moon_quality_grid.jpg','moon_contributions.tiff','moon_valid_mask.png'}


def save_diagnostics(folder,images,reference,candidate,support,report):
    from .operations import _write
    _write(folder/'moon_reference.png',reference)
    grid=reference.copy()
    for region in report['regions']:
        x,y,w,h=region['rect'];index=region['best_frame']
        colour=tuple(int(v) for v in cv2.applyColorMap(np.uint8([[index*47%256]]),cv2.COLORMAP_TURBO)[0,0])
        cv2.rectangle(grid,(x,y),(x+w-1,y+h-1),colour,1)
        cv2.putText(grid,str(index),(x+3,y+15),cv2.FONT_HERSHEY_SIMPLEX,.4,colour,1,cv2.LINE_AA)
    if support is not None:_write(folder/'moon_quality_grid.jpg',grid)
    selected=set(report['selected_frames']);ref=report['reference_index']
    ranked=sorted(range(len(images)),key=lambda i:(-report['sharpness_scores'][i],i))
    order=list(dict.fromkeys([ref,*ranked]))[:16];tiles=[]
    for index in order:
        checkpoint('保存月面筛帧联系图')
        im=images[index];scale=min(240/im.shape[1],160/im.shape[0])
        thumb=cv2.resize(im,(max(1,round(im.shape[1]*scale)),max(1,round(im.shape[0]*scale))),interpolation=cv2.INTER_AREA)
        tile=np.zeros((192,240,3),np.uint8);h,w=thumb.shape[:2];tile[32:32+h,:w]=thumb
        label=f"{index}: {'REF' if index==ref else 'KEEP' if index in selected else 'DROP'} {report['sharpness_scores'][index]:.2g}"
        cv2.putText(tile,label,(5,20),cv2.FONT_HERSHEY_SIMPLEX,.43,(255,255,255),1,cv2.LINE_AA);tiles.append(tile)
    sheet=np.zeros((((len(tiles)+3)//4)*192,4*240,3),np.uint8)
    for i,tile in enumerate(tiles):sheet[i//4*192:(i//4+1)*192,i%4*240:(i%4+1)*240]=tile
    _write(folder/'moon_frames.jpg',sheet)
    if support is not None:
        heat=cv2.applyColorMap(np.uint8(np.clip((support.astype(np.float32)/256-1)/7*255,0,255)),cv2.COLORMAP_VIRIDIS)
        heat[support==0]=0
    display=np.uint8((candidate.astype(np.uint32)+128)//257) if candidate.dtype==np.uint16 else candidate
    scale=min(1,640/max(reference.shape[:2]));size=(max(1,round(reference.shape[1]*scale)),max(1,round(reference.shape[0]*scale)))
    panels=[]
    views=[('Reference' if support is not None else 'Pre-screen reference / PSS owns geometry',reference),('Candidate',display)]
    if support is not None:views += [('Valid region candidates: 1 to 8+',heat),('Region best source / blended output',grid)]
    for label,im in views:
        scale=min(size[0]/im.shape[1],size[1]/im.shape[0]);w=max(1,round(im.shape[1]*scale));h=max(1,round(im.shape[0]*scale))
        tile=np.zeros((size[1]+26,size[0],3),np.uint8)
        tile[26:26+h,:w]=cv2.resize(im,(w,h),interpolation=cv2.INTER_AREA)
        cv2.putText(tile,label,(5,18),cv2.FONT_HERSHEY_SIMPLEX,.43,(255,255,255),1,cv2.LINE_AA);panels.append(tile)
    _write(folder/'moon_preview.jpg',np.vstack([np.hstack(panels[:2]),np.hstack(panels[2:])]) if support is not None else np.hstack(panels))


def preparation_receipt(folder,*,pss=False):
    return {'version':1,'hashes':{name:sha256(folder/name) for name in sorted(BASE_FILES if pss else REVIEW_FILES)}}


def reviewed_candidate(folder,receipt):
    files=set(receipt.get('hashes',{}))
    if receipt.get('version')!=1 or files not in (BASE_FILES,REVIEW_FILES):
        raise ValueError('月面候选记录无效，请重新预览')
    for name in sorted(files):
        checkpoint('核对月面候选与检查图')
        if sha256(folder/name)!=receipt['hashes'][name]:raise ValueError('月面候选或检查图已改变，请重新预览')


def export_confirmed(folder,receipt,dest,source_job):
    reviewed_candidate(folder,receipt);checkpoint('导出已确认月面候选')
    dest.mkdir(parents=True,exist_ok=True)
    shutil.copyfile(folder/'moon_candidate.png',dest/'moon_stack.png')
    report=json.loads((folder/'moon_quality_report.json').read_text(encoding='utf8'))
    report.update({'phase':'confirmed','source_job':source_job,'source_receipt':receipt,
        'original_sources_decoded_again':False,'geometry_recomputed':False,'stack_recomputed':False,
        'candidate_sha256':receipt['hashes']['moon_candidate.png']})
    (dest/'moon_quality_report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    return {'method':'moon','outputs':['moon_stack.png','moon_quality_report.json'],'moon_confirmation':report,
        'detail':'导出已检查月面候选的相同PNG文件，未重复解码、几何或局部堆栈'}
