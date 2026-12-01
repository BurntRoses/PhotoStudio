"""Colour-aware orbit diagnostics; no pose estimation or automatic frame removal."""
import math
import cv2
import numpy as np
from .task_control import checkpoint

DEFAULT_BOUNDS=(.2,.2,.8,.8)


def describe(image,bounds=DEFAULT_BOUNDS):
    from .tonal_quality import _bgr8
    from .frame_quality import evaluate_frame,quality_rect
    from .average_quality import measure
    _bgr8(image);left,top,right,bottom=quality_rect(image.shape,'custom',bounds)
    checkpoint('检查转台原像素主体细节与颜色')
    roi=image[top:bottom,left:right];h,w=roi.shape[:2];scale=min(96/w,96/h,1.)
    small=cv2.resize(roi,(max(1,round(w*scale)),max(1,round(h*scale))),interpolation=cv2.INTER_AREA)
    appearance=np.zeros((96,96,3),np.float32);valid=np.zeros((96,96),bool)
    y=(96-small.shape[0])//2;x=(96-small.shape[1])//2
    appearance[y:y+small.shape[0],x:x+small.shape[1]]=cv2.GaussianBlur(small,(3,3),.8).astype(np.float32)/255
    valid[y:y+small.shape[0],x:x+small.shape[1]]=True
    if min(image.shape[:2])>=40:
        quality,_=evaluate_frame(image,region='custom',bounds=bounds,heatmap_edge=96)
    else:quality={'sharpness':None,'noise_proxy':None,'flags':['工作图过小，原像素清晰度未评估'],'samples':[]}
    meter=measure(image,'linear',bounds)
    return appearance,valid,{'size':list(image.shape[1::-1]),'assessment_rect':[left,top,right,bottom],
        'quality':quality,'metering':meter}


def distance(a,b,valid_a,valid_b):
    common=valid_a&valid_b
    if not np.any(common):return 0.
    x=a[common];y=b[common]
    # One shared mean removes a scalar brightness offset while retaining
    # chromatic differences. Per-channel means would erase uniform colours.
    raw=float(np.mean(np.abs(x-y)))
    centred=float(np.mean(np.abs((x-x.mean())-(y-y.mean()))))
    return .35*raw+.65*centred


def report(appearances,valid,records,filenames,*,duplicate_threshold=.018):
    n=len(records)
    if n<4 or not (len(appearances)==len(valid)==len(filenames)==n):raise ValueError('360° 序列至少四张，诊断和文件名数量需一致')
    if not math.isfinite(duplicate_threshold) or not .003<=duplicate_threshold<=.08:raise ValueError('重复帧敏感度须在0.003–0.08之间')
    adjacent=[]
    for i in range(n-1):
        checkpoint('检查转台相邻视角颜色差异')
        adjacent.append(distance(appearances[i],appearances[i+1],valid[i],valid[i+1]))
    wrap=distance(appearances[-1],appearances[0],valid[-1],valid[0]);typical=float(np.median(adjacent))
    cutoff=min(duplicate_threshold,max(.00035,typical*.30)) if typical>.001 else duplicate_threshold
    duplicates=[i+1 for i,v in enumerate(adjacent) if v<cutoff]
    irregular=[i+1 for i,v in enumerate(adjacent) if typical>.001 and v>max(.008,typical*2.7)]
    detail=[r['quality']['sharpness'] for r in records];available=[v for v in detail if v is not None]
    floor=max(.01,float(np.median(available))*.20) if available else .01
    low=[i for i,v in enumerate(detail) if v is None or v<floor]
    levels=[r['metering']['log2_luminance'] for r in records];centre=float(np.median(levels))
    warnings=[]
    if duplicates:warnings.append(f'{len(duplicates)}处相邻外观接近，请人工检查重复或小角度；不会自动删帧')
    if irregular:warnings.append(f'{len(irregular)}处相邻外观变化偏大，可能是顺序、视角内容或曝光变化')
    if typical>.001 and wrap>max(.010,typical*3):warnings.append('首尾外观差异大，需检查闭环；这不是角度或整圈覆盖证明')
    if low:warnings.append(f'{len(low)}帧主体区域可靠细节偏低；低纹理/视角变化也会降低评分，不证明失焦')
    if max(levels)-min(levels)>1:warnings.append('主体区域线性亮度跨度超过1档；视角内容和照明均可改变读数，不等同曝光参数变化')
    if len({tuple(r['size']) for r in records})>1:warnings.append('工作帧尺寸不同；查看器等比显示，统一整数裁切必须落在每张选定帧内')
    if typical<duplicate_threshold*.13:warnings.append('连续帧变化很小：主体可能对称、几乎未旋转，或背景主导了匹配')
    warnings.append('外观距离不是相机角度，不能证明360°覆盖、漏拍或相同物体身份')
    return {'mode':'turntable-photo-sequence','frame_count':n,'original_filenames':filenames,
        'image_sizes':[r['size'] for r in records],'adjacent_visual_distance':adjacent,'seam_visual_distance':wrap,
        'adaptive_duplicate_cutoff':cutoff,'median_adjacent_visual_distance':typical,
        'possible_duplicate_positions':duplicates,'possible_missing_capture_positions':irregular,
        'possible_blurry_frame_indices':low,'central_sharpness':detail,
        'relative_exposure_ev':[v-centre for v in levels],
        'brightness_semantics':'relative measured linear luminance in changing view content; not camera exposure EV',
        'native_quality_records':records,'distance_semantics':'RGB .35 raw MAE + .65 shared-mean-centred MAE; overlap of aspect-preserved ROI descriptors',
        'quality_semantics':'bounded native RGB noise-corrected derivatives; texture and view content affect scores; no automatic removal',
        'warnings':warnings,'coverage_claim':'unknown: no calibrated turntable encoder, camera poses or mesh'}


def contact_sheet(samples,folder,*,label_indices=None):
    from .operations import _write
    picks=np.unique(np.linspace(0,len(samples)-1,min(20,len(samples))).astype(int));cols=5;tw=180;th=140
    sheet=np.full((((len(picks)+cols-1)//cols)*th,cols*tw,3),(29,34,41),np.uint8)
    for n,idx in enumerate(picks):
        im=samples[int(idx)];h,w=im.shape[:2];scale=min((tw-16)/w,(th-26)/h,1.)
        small=cv2.resize(im,(max(1,round(w*scale)),max(1,round(h*scale))),interpolation=cv2.INTER_AREA)
        x=(n%cols)*tw+(tw-small.shape[1])//2;y=(n//cols)*th+8
        sheet[y:y+small.shape[0],x:x+small.shape[1]]=small
        label=int(idx) if label_indices is None else label_indices[int(idx)]
        cv2.putText(sheet,f'{label+1:03d}',((n%cols)*tw+12,(n//cols+1)*th-8),cv2.FONT_HERSHEY_SIMPLEX,.42,(210,218,228),1,cv2.LINE_AA)
    _write(folder/'turntable_contact_sheet.jpg',sheet)
