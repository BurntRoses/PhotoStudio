"""Inspect native uint16 results and contributions, then copy or integer-crop."""
import json
import shutil
import tempfile
from pathlib import Path
import cv2
import numpy as np
from .image_io import imread,imwrite
from .model_manager import sha256
from .task_control import checkpoint

FILES={'precision_candidate_16bit.tiff','display_preview.jpg','precision_report.json',
       'precision_accepted_count.tiff','precision_available_count.tiff','precision_rejection.png',
       'precision_reference_16bit.tiff','precision_comparison.jpg','precision_checksums.json'}


def comparison_preview(reference,candidate,rejected,target):
    from .precision import _linear_to_srgb8
    h,w=candidate.shape[:2];scale=min(1,640/max(h,w));size=(max(1,round(w*scale)),max(1,round(h*scale)))
    tiles=[]
    for label,pixels in [('Reference / same display transfer',reference),('Candidate / inspect uint16 TIFF at 100%',candidate),
                         ('Rejected fraction / not confidence',rejected)]:
        tile=cv2.resize(pixels,size,interpolation=cv2.INTER_AREA)
        if tile.dtype==np.uint16:tile=_linear_to_srgb8(tile)
        if tile.ndim==2:tile=cv2.cvtColor(tile,cv2.COLOR_GRAY2BGR)
        tile=cv2.copyMakeBorder(tile,26,0,0,0,cv2.BORDER_CONSTANT)
        cv2.putText(tile,label,(5,18),cv2.FONT_HERSHEY_SIMPLEX,.42,(255,255,255),1,cv2.LINE_AA);tiles.append(tile)
    if not imwrite(target,np.hstack(tiles)):raise ValueError('无法保存16位比较预览')


def make_receipt(folder,names):
    return {'version':1,'hashes':{name:sha256(folder/name) for name in sorted(names)}}


def reviewed(folder,receipt,rect=None):
    names=set(receipt.get('hashes',{}))
    if receipt.get('version')!=1 or names not in (FILES,FILES|{'precision_alignment.json'}):raise ValueError('16位候选文件记录无效，请重新预览')
    for name in sorted(names):
        checkpoint('核对16位候选、参考和有效贡献')
        if sha256(folder/name)!=receipt['hashes'][name]:raise ValueError('16位候选或检查文件已改变，请重新预览')
    report=json.loads((folder/'precision_report.json').read_text(encoding='utf8'))
    w,h=report['image_size']
    if rect is None:rect=report['suggested_common_rectangle_xywh'] if report['requested_common_crop'] else [0,0,w,h]
    if len(rect)!=4 or any(type(v) is not int for v in rect):raise ValueError('16位裁切必须是四个整数像素')
    x,y,cw,ch=rect
    if min(x,y)<0 or min(cw,ch)<16 or x+cw>w or y+ch>h:raise ValueError('16位裁切越界或小于16像素')
    return report,list(rect)


def export_confirmed(folder,receipt,dest,source_job,rect=None):
    from .precision import _linear_to_srgb8
    from .precision_product import prepare_output_manifest,publish_checked
    report,rect=reviewed(folder,receipt,rect);x,y,w,h=rect
    whole=rect==[0,0,*report['image_size']];dest=Path(dest);dest.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.precision-confirm-',dir=dest.parent) as temporary:
        staging=Path(temporary);outputs=[]
        for source,target in [('precision_candidate_16bit.tiff','linear_average_16bit.tiff'),
                              ('precision_accepted_count.tiff','precision_accepted_count.tiff'),
                              ('precision_available_count.tiff','precision_available_count.tiff'),('precision_rejection.png','precision_rejection.png')]:
            checkpoint('导出已检查16位像素及整数裁切')
            if whole:shutil.copyfile(folder/source,staging/target)
            else:
                image=imread(folder/source,cv2.IMREAD_UNCHANGED)
                cropped=image[y:y+h,x:x+w]
                if not imwrite(staging/target,cropped):raise ValueError('无法写入16位确认裁切')
                reread=imread(staging/target,cv2.IMREAD_UNCHANGED)
                if not np.array_equal(cropped,reread):raise ValueError('16位确认裁切回读不一致')
            outputs.append(target)
        if whole:shutil.copyfile(folder/'display_preview.jpg',staging/'display_preview.jpg')
        else:
            pixels=imread(staging/'linear_average_16bit.tiff',cv2.IMREAD_UNCHANGED)
            if not imwrite(staging/'display_preview.jpg',_linear_to_srgb8(pixels),[cv2.IMWRITE_JPEG_QUALITY,92]):raise ValueError('无法生成16位确认预览')
        outputs.append('display_preview.jpg')
        report.update(stage='confirmed',source_job=source_job,source_receipt=receipt,image_size=[w,h],
            output='linear_average_16bit.tiff',cropped_rectangle_xywh=rect,
            original_sources_decoded_again=False,geometry_recomputed=False,average_recomputed=False,
            candidate_bytes_identical=whole,confirmation_resampling='none; integer pixel slice only',
            diagnostic_coordinates='count TIFFs cropped with candidate; alignment and input provenance retain preview coordinates')
        if 'precision_alignment.json' in receipt['hashes']:
            shutil.copyfile(folder/'precision_alignment.json',staging/'precision_alignment.json');outputs.append('precision_alignment.json')
        (staging/'precision_report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8');outputs.append('precision_report.json')
        outputs.append(prepare_output_manifest(staging,outputs));publish_checked(staging,dest,outputs)
    return {'method':'precision_average','outputs':outputs,'precision':report,
            'detail':'导出已检查16位候选和实际贡献；仅复制或整数裁切，不重新解码、配准或合成'}
