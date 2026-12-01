"""Reference-preserving display-domain burst fusion, with bounded work stripes.

Independent patch-consistency estimator. Temporal averaging follows published
burst-denoising principles; this is not the HDR+ RAW/Fourier pipeline.
"""
from __future__ import annotations

import cv2
import numpy as np

from .task_control import checkpoint

_STRIPE_ROWS=128


def _check(images, trim, clip_sigma, reference_index):
    if not 2<=len(images)<=120 or len({im.shape for im in images})!=1:
        raise ValueError('连拍降噪需要 2–120 张同尺寸图像')
    if any(im.dtype!=np.uint8 or im.ndim!=3 or im.shape[2]!=3 or not im.size for im in images):
        raise ValueError('连拍降噪需要同尺寸 8-bit BGR 图像')
    if not np.isfinite([trim,clip_sigma]).all() or not (0<=trim<=.3 and 1.5<=clip_sigma<=4):
        raise ValueError('鲁棒降噪参数越界')
    if (isinstance(reference_index,bool) or not isinstance(reference_index,(int,np.integer))
            or not -1<=reference_index<len(images)):
        raise ValueError('降噪参考帧序号无效；-1 使用中间帧，其余从 0 开始')


def _masks(images, valid_masks, reference_index):
    """None denotes full real support; black pixel values never denote holes."""
    masks=[None]*len(images) if valid_masks is None else list(valid_masks)
    if len(masks)!=len(images):raise ValueError('降噪有效掩膜数量不匹配')
    for mask,image in zip(masks,images):
        if mask is not None and (mask.shape!=image.shape[:2] or mask.dtype!=np.uint8
                                or not np.all((mask==0)|(mask==255))):
            raise ValueError('降噪有效掩膜需要同尺寸 0/255 uint8 图像')
    if masks[reference_index] is not None and not np.all(masks[reference_index]==255):
        raise ValueError('降噪参考帧含配准无效区域；请以该帧重新配准或先确认公共裁切')
    return [None if mask is None or np.all(mask==255) else mask for mask in masks]


def _pair_profile(reference, image, spatial_limit, valid_mask=None):
    """Robust paired noise by reference intensity, without resizing samples.

    Native differences cancel aligned scene texture. Median/MAD suppress sparse
    motion; the independent high-pass cap bounds a badly contaminated fit.
    Neither estimate is a calibrated camera noise model.
    """
    stride=max(1,int(np.ceil(np.sqrt(reference.shape[0]*reference.shape[1]/65536))))
    a=reference[::stride,::stride];b=image[::stride,::stride]
    guide=cv2.GaussianBlur(cv2.cvtColor(reference,cv2.COLOR_BGR2GRAY),(5,5),1.)[::stride,::stride]
    valid=(a.min(axis=2)>4)&(a.max(axis=2)<251)&(b.min(axis=2)>4)&(b.max(axis=2)<251)
    overlap=None if valid_mask is None else valid_mask[::stride,::stride]>0
    if overlap is not None:valid &= overlap
    if valid.sum()<64:
        same=np.array_equal(a,b) if overlap is None else bool(overlap.any() and np.array_equal(a[overlap],b[overlap]))
        return np.ones((256,3),np.float32),{'status':'identical' if same else 'insufficient_overlap',
            'eligible':same,'samples':int(valid.sum()),'relative_exposure_ev':None}
    levels=guide[valid];delta=b[valid].astype(np.float32)-a[valid]
    exposure=float(np.median(np.log2((b[valid].astype(np.float32)+8)/(a[valid].astype(np.float32)+8))))
    lut=np.empty((256,3),np.float32);global_sigma=[]
    for channel in range(3):
        values=delta[:,channel]
        sigma=1.4826*float(np.median(np.abs(values-np.median(values))))
        global_sigma.append(sigma)
        # A moving object can dominate one intensity bin while remaining a
        # minority of the image. Do not let that bin call its pose difference
        # arbitrarily large "noise" and then accept the ghost it introduced.
        limit=max(1.,min(spatial_limit[channel],2*max(1.,sigma*sigma)))
        xs=[];variances=[]
        for bin_index in range(16):
            selected=values[(levels//16)==bin_index]
            if selected.size<96:continue
            local=1.4826*float(np.median(np.abs(selected-np.median(selected))))
            xs.append(bin_index*16+7.5)
            variances.append(max(1.,min(local*local,limit)))
        lut[:,channel]=(np.interp(np.arange(256),xs,variances) if xs else
                        max(1.,min(sigma*sigma,limit)))
    return lut,{'status':'fitted','eligible':abs(exposure)<=.15,'samples':int(valid.sum()),
        'relative_exposure_ev':round(exposure,5),'pair_noise_sigma_bgr':global_sigma,
        'variance_range_bgr':[[round(float(lut[:,c].min()),3),round(float(lut[:,c].max()),3)] for c in range(3)]}


def denoise_burst(images, *, trim=.15, clip_sigma=2.8, reference_index=-1, valid_masks=None):
    """Average only patches consistent with the selected reference pose.

    Patch distances are normalized by empirical paired noise. Soft whole-pixel
    weights preserve colour, and the reference always contributes one full
    observation. No spatial filtering is applied to the output RGB detail.
    """
    _check(images,trim,clip_sigma,reference_index)
    automatic=reference_index==-1
    if automatic:reference_index=len(images)//2
    masks=_masks(images,valid_masks,reference_index)
    reference=images[reference_index];h,w=reference.shape[:2];n=len(images)
    from .quality_fusion import _focus_noise_variance
    spatial=[]
    for image,mask in zip(images,masks):
        checkpoint('估计连拍噪声上界')
        spatial.append(_focus_noise_variance(image,mask)*(255**2))
    profiles=[];comparisons=[]
    for index,image in enumerate(images):
        if index==reference_index:
            profiles.append(None);continue
        checkpoint(f'检查同曝光与噪声 {index+1}/{n}')
        limit=np.maximum(4.,9*(spatial[reference_index]+spatial[index]))
        profile,info=_pair_profile(reference,image,limit,masks[index])
        profiles.append(profile if info['eligible'] else None)
        comparisons.append({'index':index,**info})
    output=np.empty_like(reference);rejection=np.empty((h,w),np.uint8)
    support=np.empty((h,w),np.uint16);frame_weights=np.zeros(n,np.float64)
    # Guide radius 2 + box distance radius 2 + erosion radius 1 = five rows.
    for y in range(0,h,_STRIPE_ROWS):
        checkpoint('按参考姿态分块融合')
        end=min(h,y+_STRIPE_ROWS);top=max(0,y-5);bottom=min(h,end+5)
        region=slice(top,bottom);core=slice(y-top,end-top)
        anchor=reference[region]
        guide=cv2.GaussianBlur(cv2.cvtColor(anchor,cv2.COLOR_BGR2GRAY),(5,5),1.)
        accum=reference[y:end].astype(np.float32)
        weights=np.ones((end-y,w),np.float32);squared=np.ones_like(weights)
        frame_weights[reference_index]+=(end-y)*w
        for index,image in enumerate(images):
            if index==reference_index or profiles[index] is None:continue
            checkpoint(f'融合连拍候选 {index+1}/{n}')
            score=np.zeros(anchor.shape[:2],np.float32)
            for channel in range(3):
                difference=image[region,:,channel].astype(np.float32)-anchor[...,channel]
                np.square(difference,out=difference)
                score+=difference/profiles[index][guide,channel]
            score*=1/3
            score=cv2.boxFilter(score,-1,(5,5),normalize=True,borderType=cv2.BORDER_REFLECT_101)
            ratio=np.clip((score-1)/max(1.,clip_sigma**2-1),0,1)
            weight=np.power(1-ratio,1+4*trim)
            weight=cv2.erode(weight,np.ones((3,3),np.uint8))[core]
            if masks[index] is not None:
                # Distance radius 2 + weight erosion radius 1. A candidate
                # needs a complete real 7x7 patch, not padded warp pixels.
                valid=cv2.erode(masks[index][region],np.ones((7,7),np.uint8))[core]
                weight=np.where(valid>0,weight,0)
            accum+=image[y:end].astype(np.float32)*weight[...,None]
            weights+=weight;squared+=weight*weight
            frame_weights[index]+=float(np.sum(weight,dtype=np.float64))
        accum/=weights[...,None]
        output[y:end]=np.uint8(np.clip(accum+.5,0,255))
        rejection[y:end]=np.uint8(np.clip((1-weights/n)*255+.5,0,255))
        # Kish effective observation count, quantized to 1/256 frame.
        effective=weights*weights/squared
        support[y:end]=np.uint16(np.clip(effective*256+.5,256,n*256))
    excluded=[r['index'] for r in comparisons if not r['eligible']]
    warnings=[]
    if excluded:warnings.append('部分帧曝光不一致或缺少有效层次，未参与降噪；请检查原片与参考帧。')
    coverage=[1. if mask is None else float(np.count_nonzero(mask)/mask.size) for mask in masks]
    if min(coverage)<1:warnings.append('保留完整参考画幅；配准空边及其不完整邻域不参与融合，边缘贡献可能更低。')
    report={'algorithm':'reference-patch-noise-weighted-mean-v2','frames':n,
        'reference_index':reference_index,'reference_selection':'middle' if automatic else 'selected',
        'clip_sigma':clip_sigma,'trim_fraction':trim,'comparisons':comparisons,'excluded_frames':excluded,
        'mean_frame_weights':(frame_weights/(h*w)).tolist(),
        'geometric_valid_fraction':coverage,
        'validity_policy':'full 7x7 real candidate patch; full reference support required; pixel value zero is not a validity test',
        'coverage_encoding':'optional uint16 denoise_coverage.tiff: number of geometrically valid input pixels before exposure/patch rejection',
        'estimated_temporal_noise':float(np.median([v for r in comparisons for v in r.get('pair_noise_sigma_bgr',[])])) if any('pair_noise_sigma_bgr' in r for r in comparisons) else 0.,
        'pixels_with_rejection_fraction':round(float(np.mean(rejection>0)),5),
        'low_support_fraction':round(float(np.mean(support<1.5*256)),5),
        'support_encoding':'uint16: round(effective observations * 256); Kish weights, not independent-noise guarantee',
        'rejection_encoding':'round((1 - sum weights / total input frames) * 255); includes geometry/exposure exclusions and soft downweighting, not binary motion segmentation',
        'noise_model':'display-domain paired MAD by 16 intensity bins; bounded by 2x global paired variance and 9x spatial difference variance',
        'working_space':'8-bit display BGR; no RAW linear calibration or output spatial smoothing',
        'memory_policy':'128-row accumulators, one candidate/channel, no full float burst',
        'warnings':warnings,'limit':'reference-only regions retain reference noise; sub-noise motion, correlated noise and large occlusions need review'}
    return output,rejection,support,report


def robust_burst_denoise(images, *, trim=.15, clip_sigma=2.8, reference_index=-1, valid_masks=None):
    """Compatibility return shape for callers which do not request support maps."""
    result,rejection,_,report=denoise_burst(images,trim=trim,clip_sigma=clip_sigma,reference_index=reference_index,valid_masks=valid_masks)
    return result,rejection,report


def nlm_burst(images, *, reference_index=-1, strength=10.,tile_size=768, valid_masks=None):
    """OpenCV temporal coloured NLM, tiled with its complete 13px context.

    Search radius 10 + template radius 3. Selected reference is placed at the
    temporal window centre; other frames need not exist before/after it in the
    original order. At most seven nearby eligible observations bound CPU cost.
    """
    _check(images,.15,2.8,reference_index)
    if not np.isfinite(strength) or not 3<=strength<=20:
        raise ValueError('NLM 强度必须在 3–20')
    if type(tile_size) is not int or tile_size<32:raise ValueError('NLM 分块尺寸无效')
    automatic=reference_index==-1
    if automatic:reference_index=len(images)//2
    masks=_masks(images,valid_masks,reference_index)
    if any(mask is not None for mask in masks):
        raise ValueError('时空 NLM 需要公共有效裁切；请开启自动裁边，或先检查配准并确认公共裁切。保留全幅可选择参考融合。')
    reference=images[reference_index];eligible=[];comparisons=[]
    for index,image in enumerate(images):
        if index==reference_index:continue
        checkpoint('检查 NLM 候选曝光')
        _,info=_pair_profile(reference,image,np.full(3,np.inf))
        comparisons.append({'index':index,**info})
        if info['eligible']:eligible.append(index)
    window=min(7,len(eligible)+1)
    if window%2==0:window-=1
    if window<3:raise ValueError('时空 NLM 需要至少三张曝光相近且有共同有效层次的照片')
    others=sorted(sorted(eligible,key=lambda i:(abs(i-reference_index),i))[:window-1])
    half=window//2;order=others[:half]+[reference_index]+others[half:]
    h,w=reference.shape[:2];output=np.empty_like(reference)
    for y in range(0,h,tile_size):
        for x in range(0,w,tile_size):
            checkpoint('分块时空 NLM 精细降噪')
            end_y=min(h,y+tile_size);end_x=min(w,x+tile_size)
            top=max(0,y-13);left=max(0,x-13);bottom=min(h,end_y+13);right=min(w,end_x+13)
            patches=[np.ascontiguousarray(images[i][top:bottom,left:right]) for i in order]
            try:
                result=cv2.fastNlMeansDenoisingColoredMulti(patches,half,window,None,strength,strength,7,21)
            except cv2.error as exc:raise ValueError('OpenCV 时空 NLM 降噪失败') from exc
            output[y:end_y,x:end_x]=result[y-top:end_y-top,x-left:end_x-left]
    checkpoint('完成时空 NLM')
    difference=np.empty((h,w),np.uint8)
    for y in range(0,h,128):
        delta=np.mean(np.abs(output[y:y+128].astype(np.float32)-reference[y:y+128]),axis=2)
        difference[y:y+128]=np.uint8(np.clip(delta*4+.5,0,255))
    report={'algorithm':'opencv-coloured-temporal-NLM-tiled-v1','frames':len(images),
        'reference_index':reference_index,'reference_selection':'middle' if automatic else 'selected',
        'selected_frames':order,'unused_frames':[i for i in range(len(images)) if i not in order],
        'excluded_frames':[r['index'] for r in comparisons if not r['eligible']],
        'comparisons':comparisons,'nlm_strength':strength,'temporal_window':window,'search_window':21,'template_window':7,
        'tile_size':tile_size,'context_radius':13,'working_space':'OpenCV 8-bit BGR to Lab temporal NLM',
        'difference_encoding':'mean absolute code change from reference * 4; not motion segmentation or contribution',
        'memory_policy':f'one {tile_size}px tile plus complete context; at most seven uint8 source patches',
        'warnings':['精细 NLM 会平滑细纹理，先检查原尺寸文字、枝叶和运动边界；此后端不提供内部逐像素贡献。'],
        'limit':'at most seven nearest eligible input frames; stronger spatial denoising costs CPU and can remove detail'}
    return output,difference,None,report
