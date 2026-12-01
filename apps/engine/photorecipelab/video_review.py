"""Freeze final pre-encode RGB frames; confirm timing, order and integer crop."""
import json
import shutil
import zipfile
from pathlib import Path

import cv2
import numpy as np

from .image_io import imread,imwrite
from .model_manager import sha256
from .task_control import checkpoint
from .temporal_quality import prepare_video_frame,video_plan,encode_sequence

CORE={'video_review.json','video_contact_sheet.jpg','sequence_timeline.csv'}


def diagnostic_files(method):
    if method=='timelapse':return {'timelapse_report.json'}
    if method=='deflicker':return {'deflicker_report.json','deflicker_preview.jpg','luminance_curve.png'}
    raise ValueError('视频候选类型无效')


def reserve_frames(folder,count,size):
    w,h=size
    budget=count*(w*h*3+(w*h*3)//100+65536)
    if shutil.disk_usage(folder).free<budget+256*1024**2:
        raise ValueError(f'冻结视频帧磁盘空间不足，需约 {budget/1024**3:.2f} GiB 加256MiB余量；请降低工作尺寸或减少帧数')
    return budget


def register_fixed_sequence(paths,folder,*,max_edge=1600,size_match=True,reference_index=None):
    """Fixed-camera video preparation without materializing the whole burst."""
    from .operations import read_image,_write,_enforce_burst_memory_budget,WorkflowError
    from .size_matching import size_plan,match_frame
    from .advanced import _overlay,_heatmap
    center=len(paths)//2 if reference_index is None else reference_index
    if type(center) is not int or not 0<=center<len(paths):raise WorkflowError('参考帧序号超出输入范围')
    shapes=[]
    for i,path in enumerate(paths):
        checkpoint(f'检查固定机位尺寸 {i+1}/{len(paths)}')
        _enforce_burst_memory_budget([path],max_edge,limit_pixels=70_000_000)
        image=read_image(path,max_edge);shapes.append(image.shape);del image
    try:
        (w,h),details=size_plan(shapes,enabled=size_match)
        # The registered ZIP duplicates PNG bytes; reserve both sets here.
        reserve_frames(folder,len(paths)*2,(w,h))
    except ValueError as exc:raise WorkflowError(str(exc)) from exc
    target=folder/'aligned';target.mkdir(exist_ok=True);reports=[]
    for i,path in enumerate(paths):
        checkpoint(f'准备固定机位工作帧 {i+1}/{len(paths)}')
        image=match_frame(read_image(path,max_edge),(w,h));_write(target/f'{i:04d}.png',image);del image
        reports.append({'frame':i,'filename':path.name,'method':'reference' if i==center else 'camera-fixed',
            'similarity_before':1.,'similarity_after':1.,'coverage':1.,'inliers':0,'needs_review':False,
            'transform_inverse':False,'transform':[[1,0,0],[0,1,0]]})
    details.update(reference_index=center,alignment_enabled=False,proposed_crop_rect=[0,0,w,h],
        registered_size=[w,h],common_valid_fraction=1.,frame_loading='disk-sequential',
        similarity_semantics='identity placeholder for camera-fixed mode; image similarity is not estimated')
    _write(folder/'common_valid_mask.png',np.full((h,w),255,np.uint8))
    reference=imread(target/f'{center:04d}.png');example=imread(target/f'{0 if center!=0 else 1:04d}.png')
    _write(folder/'reference.png',reference);_write(folder/'unaligned_example.png',example);_write(folder/'aligned_example.png',example)
    overlay=_overlay(reference,example);_write(folder/'before_overlay.png',overlay);_write(folder/'after_overlay.png',overlay)
    _write(folder/'difference_heatmap.png',_heatmap(reference,example))
    (folder/'registration_report.json').write_text(json.dumps({'reference_index':center,'source_count':len(paths),
        'settings':{'algorithm':'none','auto_crop':False,'size_match':size_match},'geometry':details,'frames':reports},ensure_ascii=False,indent=2),encoding='utf8')
    with zipfile.ZipFile(folder/'registered_sequence.zip','w',zipfile.ZIP_STORED) as archive:
        for i in range(len(paths)):
            checkpoint('归档固定机位工作帧');archive.write(target/f'{i:04d}.png',f'aligned/{i:04d}.png')
        archive.write(folder/'registration_report.json','registration_report.json')
    return {'outputs':['after_overlay.png','before_overlay.png','difference_heatmap.png','reference.png','aligned_example.png',
        'unaligned_example.png','registration_report.json','registered_sequence.zip','common_valid_mask.png',
        *[f'aligned/{i:04d}.png' for i in range(len(paths))]],'frames':reports,'geometry':details,
        'detail':f'逐帧准备{len(paths)}张固定机位照片，保持相机坐标；未执行运动配准，下一步单独确认裁切'}


def freeze_sequence(folder,paths,frames,*,shapes,fps,method,ordering,
                    correction_ev=None,correction_space='srgb',size_match=True):
    if type(fps) is not int or not 1<=fps<=120:raise ValueError('视频帧率应为 1–120 fps')
    if not 2<=len(paths)<=3000:raise ValueError('视频候选需要2–3000帧')
    size,plan=video_plan(shapes,size_match=size_match);w,h=plan['size']
    # PNG can be larger than RGB on incompressible photos. Reserve a conservative
    # uncompressed bound plus filter/deflate overhead and 256 MiB for the system.
    budget=reserve_frames(folder,len(paths),(w,h))
    (folder/'video_frames').mkdir(exist_ok=True)
    samples=[];records=[];hashes={}
    picks=set(np.linspace(0,len(paths)-1,min(20,len(paths)),dtype=int).tolist())
    for i,image in enumerate(frames):
        checkpoint(f'冻结视频工作帧 {i+1}/{len(paths)}')
        if i>=len(paths):raise ValueError('视频工作帧数量不一致')
        image=prepare_video_frame(image,size,correction_ev=None if correction_ev is None else correction_ev[i],
                                  correction_space=correction_space)
        name=f'video_frames/{i:04d}.png'
        if not imwrite(folder/name,image,[cv2.IMWRITE_PNG_COMPRESSION,1]):raise ValueError('视频工作帧保存失败')
        hashes[name]=sha256(folder/name)
        records.append({'index':i,'filename':paths[i].name,'timestamp':ordering['timestamps'][i],
                        'correction_ev':None if correction_ev is None else float(correction_ev[i])})
        if i in picks:
            scale=min(240/w,150/h,1);tile=np.full((178,240,3),24,np.uint8)
            small=cv2.resize(image,(max(1,round(w*scale)),max(1,round(h*scale))),interpolation=cv2.INTER_AREA)
            y=(150-small.shape[0])//2;x=(240-small.shape[1])//2
            tile[y:y+small.shape[0],x:x+small.shape[1]]=small
            cv2.putText(tile,f'Frame {i} / {len(paths)-1}',(6,169),cv2.FONT_HERSHEY_SIMPLEX,.42,(240,240,240),1,cv2.LINE_AA)
            samples.append(tile)
    if len(records)!=len(paths):raise ValueError('视频工作帧数量不一致')
    while len(samples)%4:samples.append(np.full_like(samples[0],24))
    sheet=np.vstack([np.hstack(samples[i:i+4]) for i in range(0,len(samples),4)])
    if not imwrite(folder/'video_contact_sheet.jpg',sheet):raise ValueError('视频联系表保存失败')
    report={'version':1,'method':method,'fps':fps,**plan,'frames':records,
        'working_pixels':'8-bit sRGB BGR PNG after selected geometry, size matching, exposure compensation and even-edge crop',
        'confirmation':'Select unique zero-based frame indices in final order, fps and one shared even-size integer crop; no re-metering',
        'frozen_frame_bytes':sum((folder/name).stat().st_size for name in hashes),
        'estimated_uncompressed_disk_budget':budget}
    from .video_colour import CONTRACT
    report['planned_video_colour']=dict(CONTRACT)
    (folder/'video_review.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    names=CORE|diagnostic_files(method)
    hashes.update({name:sha256(folder/name) for name in sorted(names)})
    return {'version':1,'method':method,'frame_count':len(paths),'hashes':hashes}


def reviewed(folder,receipt,*,fps=None,keep_frames=None,rect=None,verify_frames=True):
    n=receipt.get('frame_count');method=receipt.get('method')
    if receipt.get('version')!=1 or type(n) is not int or not 2<=n<=3000:raise ValueError('视频候选记录无效，请重新预览')
    core=CORE|diagnostic_files(method);names=core|{f'video_frames/{i:04d}.png' for i in range(n)}
    if set(receipt.get('hashes',{}))!=names:raise ValueError('视频候选文件列表无效')
    for name in sorted(names if verify_frames else core):
        checkpoint('核对视频工作帧和检查记录')
        if sha256(folder/name)!=receipt['hashes'][name]:raise ValueError('视频候选或检查文件已改变，请重新预览')
    report=json.loads((folder/'video_review.json').read_text(encoding='utf8'))
    if report.get('version')!=1 or report.get('method')!=method or len(report.get('frames',[]))!=n:raise ValueError('视频帧记录无效')
    keep=list(range(n)) if keep_frames is None else keep_frames
    if not isinstance(keep,list) or not 2<=len(keep)<=n or any(type(i) is not int or not 0<=i<n for i in keep) or len(set(keep))!=len(keep):
        raise ValueError('请按最终顺序选择至少2个唯一帧序号，不可重复或越界')
    fps=report['fps'] if fps is None else fps
    if type(fps) is not int or not 1<=fps<=120:raise ValueError('视频帧率应为1–120整数')
    w,h=report['size'];rect=[0,0,w,h] if rect is None else rect
    if not isinstance(rect,list) or len(rect)!=4 or any(type(v) is not int for v in rect):raise ValueError('视频统一裁切必须是四个整数像素')
    x,y,cw,ch=rect
    if min(x,y)<0 or min(cw,ch)<16 or x+cw>w or y+ch>h or cw%2 or ch%2:
        raise ValueError('视频裁切不能越界，宽高必须为至少16像素的偶数')
    return report,keep,fps,rect


def export_confirmed(folder,receipt,dest,source_job,*,fps=None,keep_frames=None,rect=None,preparation=None):
    report,keep,fps,rect=reviewed(folder,receipt,fps=fps,keep_frames=keep_frames,rect=rect)
    dest=Path(dest);dest.mkdir(parents=True,exist_ok=True);w,h=report['size'];x,y,cw,ch=rect
    paths=[folder/f'video_frames/{i:04d}.png' for i in keep]
    def read_frozen(path,_):
        image=imread(path)
        if image is None or image.shape!=(h,w,3):raise ValueError('冻结视频帧尺寸不一致')
        return image[y:y+ch,x:x+cw]
    method=report['method'];name=f'{method}.mp4'
    codec=encode_sequence(paths,dest/name,read_image=read_frozen,max_edge=0,fps=fps,size_match=False,
                          frame_shapes=[(ch,cw,3)]*len(keep))
    report.update(stage='confirmed',source_job=source_job,source_receipt=receipt,selected_preview_indices=keep,selected_fps=fps,confirmed_rect=rect,
        encoding=codec,preparation=preparation,original_sources_decoded_again=False,geometry_recomputed=False,
        metering_recomputed=False,correction_recomputed=False,
        selection_semantics='Frozen exposure corrections from full preview sequence retained; frame list order determines playback; video remains lossy')
    outputs=[name]
    for source in sorted(CORE|diagnostic_files(method)):
        if source=='video_review.json':continue
        checkpoint('复制视频预览诊断');shutil.copyfile(folder/source,dest/source);outputs.append(source)
    # Keep the original sequence diagnostics with their original scope; write the
    # selected playback order and timing separately, never relabel the old curve.
    (dest/'video_confirmation.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    outputs.append('video_confirmation.json')
    return {'method':method,'outputs':outputs,'video_confirmation':report,
        'detail':f'{len(keep)}帧 / {fps} fps；编码已检查的工作像素，不重复配准、测光或补偿；原曲线/联系表仍描述完整预览序列'}
