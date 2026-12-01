"""Freeze aligned focus inputs; inspect or correct a local source before export."""
import json
import shutil
from pathlib import Path
import cv2
import numpy as np
from .model_manager import sha256
from .image_io import imread
from .task_control import checkpoint

CORE={'focus_candidate.png','focus_map.png','focus_sources.tiff','focus_confidence.png','focus_report.json','focus_comparison.jpg'}


def save_preview(folder,images,result,valid_masks=None):
    from .operations import _write
    report=json.loads((folder/'focus_report.json').read_text(encoding='utf8'))
    photometry=report.get('photometric_alignment',{})
    matched=bool(photometry.get('applied_frames'))
    lookups=[frame['lookup_table'] for frame in photometry['frames']] if matched else [None]*len(images)
    (folder/'focus_frames').mkdir(exist_ok=True)
    for i,image in enumerate(images):
        if lookups[i] is not None:image=cv2.LUT(image,np.asarray(lookups[i],np.uint8))
        checkpoint(f'冻结已配准焦点源 {i+1}/{len(images)}');_write(folder/f'focus_frames/{i:04d}.png',image)
    (folder/'focus_stack.png').replace(folder/'focus_candidate.png')
    h,w=images[0].shape[:2];scale=min(1,640/max(h,w));size=(max(1,round(w*scale)),max(1,round(h*scale)));tiles=[]
    for label,image in [('First prepared source' if matched else 'First aligned source',imread(folder/'focus_frames/0000.png')),
                        ('Candidate / inspect at100%',imread(folder/'focus_candidate.png')),
                        ('Automatic fine-layer source / not depth',imread(folder/'focus_map.png')),('Score margin / not probability',imread(folder/'focus_confidence.png'))]:
        tile=cv2.resize(image,size,interpolation=cv2.INTER_AREA);tile=cv2.copyMakeBorder(tile,26,0,0,0,cv2.BORDER_CONSTANT)
        cv2.putText(tile,label,(5,18),cv2.FONT_HERSHEY_SIMPLEX,.42,(255,255,255),1,cv2.LINE_AA);tiles.append(tile)
    _write(folder/'focus_comparison.jpg',np.vstack([np.hstack(tiles[:2]),np.hstack(tiles[2:])]))
    report.update(stage='preview',working_size=[w,h],frozen_frames=len(images),
        review='Inspect candidate and aligned original pixels; optional source regions use zero-based frame index and prepared/cropped coordinates')
    if matched:report.update(review='Inspect candidate and brightness-matched prepared pixels; optional patches copy the exact frozen mapped source',
        frozen_source_policy='reported common-RGB uint8 table applied once; originals remain unchanged')
    (folder/'focus_report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    names=CORE|{f'focus_frames/{i:04d}.png' for i in range(len(images))}
    result['outputs'][0]='focus_candidate.png';result['outputs'].append('focus_comparison.jpg')
    receipt={'version':1,'frame_count':len(images)}
    masked=[i for i,mask in enumerate(valid_masks or []) if mask is not None]
    if masked:
        (folder/'focus_valid').mkdir(exist_ok=True)
        for i in masked:
            checkpoint('冻结焦点几何有效区域');_write(folder/f'focus_valid/{i:04d}.png',valid_masks[i])
        names|={'focus_coverage.tiff'}|{f'focus_valid/{i:04d}.png' for i in masked}
        result['outputs'].extend(f'focus_valid/{i:04d}.png' for i in masked)
        receipt.update(version=2,masked_frames=masked)
    if matched:receipt.update(version=3,masked_frames=masked,source_pixel_policy='brightness-matched-aligned-uint8')
    receipt['hashes']={name:sha256(folder/name) for name in sorted(names)}
    result['focus_preparation']=receipt
    result['detail']='检查候选、逐像素来源和已配准原帧后确认；可选局部来源修正，不重新配准或融合'
    return result


def reviewed(folder,receipt,patches=None):
    n=receipt.get('frame_count')
    version=receipt.get('version')
    if version not in {1,2,3} or type(n) is not int or not 2<=n<=200:raise ValueError('焦点候选记录无效，请重新预览')
    if version==3 and receipt.get('source_pixel_policy')!='brightness-matched-aligned-uint8':
        raise ValueError('焦点亮度匹配来源记录无效')
    expected=CORE|{f'focus_frames/{i:04d}.png' for i in range(n)}
    masked=[]
    if version in {2,3}:
        masked=receipt.get('masked_frames')
        if (not isinstance(masked,list) or (version==2 and not masked) or any(type(i) is not int or not 0<=i<n for i in masked)
                or sorted(set(masked))!=masked):raise ValueError('焦点有效掩膜列表无效')
        if masked:expected|={'focus_coverage.tiff'}|{f'focus_valid/{i:04d}.png' for i in masked}
    if set(receipt.get('hashes',{}))!=expected:raise ValueError('焦点候选文件列表无效')
    for name in sorted(expected):
        checkpoint('核对焦点候选与已配准原像素')
        if sha256(folder/name)!=receipt['hashes'][name]:raise ValueError('焦点候选或原像素已改变，请重新预览')
    report=json.loads((folder/'focus_report.json').read_text(encoding='utf8'));w,h=report['working_size'];regions=[]
    patches=[] if patches is None else patches
    if not isinstance(patches,list) or len(patches)>20:raise ValueError('局部焦点来源最多20个区域')
    for patch in patches:
        if not isinstance(patch,dict) or set(patch)-{'frame','rect','feather'}:raise ValueError('局部焦点来源格式无效')
        index=patch.get('frame');rect=patch.get('rect');feather=patch.get('feather',0)
        if type(index) is not int or not 0<=index<n:raise ValueError('局部焦点来源帧序号无效')
        if not isinstance(rect,list) or len(rect)!=4 or any(type(v) is not int for v in rect):raise ValueError('焦点区域必须是四个整数像素')
        x,y,cw,ch=rect
        if min(x,y)<0 or min(cw,ch)<1 or x+cw>w or y+ch>h:raise ValueError('局部焦点区域越界')
        if type(feather) is not int or not 0<=feather<=min(64,cw//2,ch//2):raise ValueError('焦点区域羽化必须是0–64整数且不超过半个区域边长')
        if index in masked:
            valid=imread(folder/f'focus_valid/{index:04d}.png',cv2.IMREAD_UNCHANGED)
            if (valid is None or valid.dtype!=np.uint8 or valid.shape!=(h,w)
                    or not np.all(valid[y:y+ch,x:x+cw]==255)):
                raise ValueError('局部焦点来源包含配准无效像素，请选择有效原帧或缩小区域')
        if any(x<r['rect'][0]+r['rect'][2] and x+cw>r['rect'][0] and y<r['rect'][1]+r['rect'][3] and y+ch>r['rect'][1] for r in regions):
            raise ValueError('局部焦点修正区域不可重叠，请合并或缩小区域')
        regions.append({'frame':index,'rect':list(rect),'feather':feather})
    return report,regions


def export_confirmed(folder,receipt,dest,source_job,patches=None,preparation=None):
    from .operations import _write
    report,regions=reviewed(folder,receipt,patches);dest=Path(dest);dest.mkdir(parents=True,exist_ok=True)
    if not regions:shutil.copyfile(folder/'focus_candidate.png',dest/'focus_stack.png')
    else:
        from .editing import linear_to_srgb,srgb_to_linear
        image=imread(folder/'focus_candidate.png');h,w=image.shape[:2]
        indices=np.full((h,w),65535,np.uint16);weights=np.zeros((h,w),np.uint16)
        for region in regions:
            checkpoint('应用已选择的局部焦点来源')
            source=imread(folder/f"focus_frames/{region['frame']:04d}.png");x,y,cw,ch=region['rect'];f=region['feather']
            for row in range(0,ch,128):
                checkpoint('以已冻结原像素修正焦点区域')
                end=min(ch,row+128);part=np.s_[y+row:y+end,x:x+cw]
                if not f:alpha=np.ones((end-row,cw),np.float32)
                else:
                    dx=np.minimum(np.arange(cw,dtype=np.float32)+.5,cw-np.arange(cw,dtype=np.float32)-.5)
                    dy=np.minimum(np.arange(row,end,dtype=np.float32)+.5,ch-np.arange(row,end,dtype=np.float32)-.5)
                    t=np.minimum(1,np.minimum(dy[:,None],dx[None,:])/f);alpha=t*t*(3-2*t)
                # Use the saved uint16 weight itself for the blend, so the
                # output can be reproduced from candidate/source/weight.
                stored=np.uint16(np.clip(alpha*65535+.5,0,65535));a=stored.astype(np.float32)/65535
                if not f:image[part]=source[part]
                else:
                    blended=srgb_to_linear(image[part].astype(np.float32)/255)*(1-a[...,None])+srgb_to_linear(source[part].astype(np.float32)/255)*a[...,None]
                    image[part]=np.uint8(np.clip(linear_to_srgb(blended)*255+.5,0,255))
                    image[part][stored==65535]=source[part][stored==65535]
                indices[part]=region['frame'];weights[part]=stored
        _write(dest/'focus_stack.png',image);_write(dest/'focus_manual_sources.tiff',indices);_write(dest/'focus_manual_weight.tiff',weights)
    for name in ['focus_map.png','focus_sources.tiff','focus_confidence.png']:shutil.copyfile(folder/name,dest/name)
    report.update(stage='confirmed',source_job=source_job,source_receipt=receipt,manual_regions=regions,
        original_sources_decoded_again=False,geometry_recomputed=False,fusion_recomputed=False,candidate_bytes_identical=not regions,
        automatic_diagnostics_scope='original automatic fine-layer selection before optional manual corrections',
        manual_source_encoding='uint16 preview-frame index;65535=no override',manual_weight_encoding='uint16 common RGB alpha/65535; feather blends in linear sRGB',
        manual_limits='source choice is a human edit, not a focus measurement; incorrect source or region can introduce seams/defocus')
    if preparation:report['preparation']=preparation
    (dest/'focus_report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    outputs=['focus_stack.png','focus_map.png','focus_sources.tiff','focus_confidence.png','focus_report.json']
    if receipt.get('version')==2 or receipt.get('version')==3 and receipt.get('masked_frames'):
        shutil.copyfile(folder/'focus_coverage.tiff',dest/'focus_coverage.tiff');outputs.append('focus_coverage.tiff')
    if regions:outputs+=['focus_manual_sources.tiff','focus_manual_weight.tiff']
    return {'method':'focus','outputs':outputs,'focus_confirmation':report,'detail':'确认焦点候选及可选局部来源修正；不重新解码原片、配准或多尺度融合'}
