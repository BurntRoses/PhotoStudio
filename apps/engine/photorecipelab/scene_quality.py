"""Static-camera temporal scene compositing with interpretable diagnostics.

PhotoStudio original code. Only 8-bit BGR arrays and already-aligned frames.
Median assumes background occupies most frames; persistent occlusion cannot
be resolved without independent evidence or inpainting.
"""
from __future__ import annotations

import cv2
import numpy as np
from .scene_core import srgb_to_linear, linear_to_srgb, ease_weights
from .task_control import checkpoint


def _validate(images: list[np.ndarray], minimum: int) -> None:
    if len(images) < minimum:
        raise ValueError(f'至少需要 {minimum} 张照片')
    shape = images[0].shape
    if len(shape) != 3 or shape[2] != 3 or images[0].dtype != np.uint8:
        raise ValueError('当前仅支持 8-bit BGR 处理')
    if any(im.shape != shape or im.dtype != np.uint8 for im in images):
        raise ValueError('素材尺寸或位深不一致，请先执行配准和尺寸匹配')


def background_median(images, *, threshold=24, mode='robust', noise_model='adaptive', stripe=48, return_support=False, valid_masks=None):
    """Background reducer; traditional medoid/median remain explicit options."""
    from .background_quality import estimate_background
    return estimate_background(images, threshold=threshold, mode=mode, noise_model=noise_model, stripe=stripe,
                               return_support=return_support, valid_masks=valid_masks)


def motion_trail(images: list[np.ndarray], *, threshold: int = 24,
                 opacity: float = .85, min_area: int = 12, decay: float = .65,
                 region: tuple[float, float, float, float] = (0,0,1,1),
                 selection: str = 'all', reference_frame: int = 0,
                 subject_region: tuple[float, float, float, float] = (.25,.25,.75,.75),
                 match_confidence: float = .8, colour_space: str = 'linear',
                 render: bool = True, on_mask=None, valid_masks=None):
    """Difference masks, fixed-reference matching or optional local SAM2 masks.

    Appearance matching is translation-only, not semantic or identity tracking.
    SAM2 propagates an anchor in both directions; its masks need frame review.
    A preview can emit every mask without allocating colour accumulators.
    `decay` controls historical opacity; source colours mix in linear light by
    default. `srgb` reproduces the previous colour calculation.
    """
    from .motion_selection import ReferenceSelector, normalized_rect
    from .time_composite import valid_masks as normalize_masks
    _validate(images, 4)
    if not 5<=threshold<=100 or not .1<=opacity<=1 or not 0<=decay<=1 or not 0<=min_area<=5000:
        raise ValueError('运动轨迹检测参数越界')
    if selection not in {'all','reference','sam2'} or colour_space not in {'linear','srgb'}:
        raise ValueError('运动主体筛选或混合色彩空间无效')
    if not np.isfinite(match_confidence) or not .5<=match_confidence<=.99:
        raise ValueError('主体匹配置信阈值越界')
    if selection in {'reference','sam2'} and (not isinstance(reference_frame, (int,np.integer)) or
                                    not 0<=reference_frame<len(images)):
        raise ValueError('主体参考帧序号无效（从 0 开始）')
    h,w=images[0].shape[:2]; n=len(images)
    rect=normalized_rect(region,w,h)
    x0,y0,x1,y1=rect
    if selection in {'reference','sam2'}:
        normalized_rect(subject_region,w,h)
    masks=normalize_masks(images,valid_masks)
    bg,_,_,bg_report=background_median(images,threshold=threshold,mode='medoid',valid_masks=masks)
    selector = (ReferenceSelector(images,bg,frame=reference_frame,region=subject_region,
                                 allowed=rect,threshold=threshold,confidence=match_confidence,
                                 valid_mask=masks[reference_frame])
                if selection == 'reference' else None)
    video_selector = None
    if selection == 'sam2':
        from .motion_video import VideoSubjectSelector
        video_selector = VideoSubjectSelector(images,frame=reference_frame,region=subject_region,allowed=rect)
    allowed=np.zeros((h,w),np.uint8);allowed[y0:y1,x0:x1]=255
    from .motion_blend import MotionBlend
    blend=MotionBlend(bg,opacity,colour_space) if render else None
    visible=np.zeros((h,w),np.uint8) if not render else None
    activity=np.zeros((h,w),np.uint16)
    coverage=np.zeros_like(activity) if any(mask is not None for mask in masks) else None
    contours_per_frame=[]
    kernel=cv2.getStructuringElement(cv2.MORPH_ELLIPSE,(3,3))
    for idx,im in enumerate(images):
        checkpoint(f'提取运动轨迹 {idx+1}/{n}')
        observation=masks[idx]
        if coverage is not None:coverage+=1 if observation is None else observation>0
        if video_selector:
            # Keep the learned complete subject, including low-contrast pixels;
            # background difference must not punch holes in its body.
            mask,match=video_selector.mask(idx)
            mask &= allowed
            if observation is not None:mask &= observation
            points=cv2.findNonZero(mask)
            if points is None:
                selected=None
            else:
                bx,by,bw,bh=cv2.boundingRect(points)
                selected=(bx,by,bx+bw,by+bh)
                match['rect']=list(selected)
        else:
            difference=np.max(cv2.absdiff(im,bg),axis=2)
            mask=np.uint8(difference>threshold)*255
            mask &= allowed
            if observation is not None:mask &= observation
            mask=cv2.morphologyEx(mask,cv2.MORPH_OPEN,kernel) & allowed
            selected,match=(selector.select(im,mask,idx,valid_mask=observation) if selector else (rect,{'status':'all'}))
        if selected is None:
            mask[:]=0
        elif selector:
            sx0,sy0,sx1,sy1=selected
            chosen=np.zeros_like(mask)
            chosen[sy0:sy1,sx0:sx1]=mask[sy0:sy1,sx0:sx1]
            mask=chosen
        _,labels,stats,_=cv2.connectedComponentsWithStats(mask,8)
        keep=stats[:,cv2.CC_STAT_AREA]>=min_area
        keep[0]=False
        good=np.uint8(keep[labels])*255
        retained=int(np.count_nonzero(keep))
        active=good>0
        area=int(np.count_nonzero(active))
        age=(n-1-idx)/max(1,n-1)
        weight=decay+(1-decay)*(1-age)
        if selector and selected is not None and area==0:
            match['status']='empty_mask'
        detail={'index':idx,'components':retained,'area_pixels':area,'selection':match,
                'contribution_weight':round(weight,6),'weight':weight}
        contours_per_frame.append(detail)
        if on_mask is not None:
            on_mask(idx,good,detail)
        activity+=active
        if not render and weight>0:
            visible |= good
        if render and area:
            bx0,by0,bx1,by1=selected
            blend.add(im[by0:by1,bx0:bx1],good[by0:by1,bx0:bx1],selected,weight)
    out=None
    if render:
        out,motion_mask=blend.finish()
    else:motion_mask=visible
    count_values=activity.astype(np.float32)*255
    if coverage is None:count_values/=n
    else:count_values/=np.maximum(coverage,1)
    counts=np.uint8(np.clip(count_values,0,255))
    report={'algorithm':'temporal-background-motion-mask','frames':n,'threshold':threshold,
            'opacity':opacity,'min_area':min_area,'decay':decay,'foreground_area_fraction':round(float(np.mean(motion_mask>0)),5),
            'colour_space':colour_space,'phase':'composite' if render else 'mask_preview',
            'selection':selection,'review_required':selection!='all',
            'components_per_frame':contours_per_frame,'background':bg_report,
            'detection_region':list(region),'detection_rect':[x0,y0,x1-x0,y1-y0],
            'warning':'长期静止或遮挡超过半数帧的主体可能并入背景；光照与阴影变化可能被检测为运动'}
    if coverage is not None:
        report['geometry_support']={
            'rule':'exclude missing warp pixels from background, mask, matching and composition',
            'activity_denominator':'geometrically observed frames per pixel',
            'incomplete_pixels':int(np.count_nonzero(coverage<n)),
            'available_frame_range':[int(coverage.min()),int(coverage.max())],
        }
    if selector or video_selector:
        report['selected_frames']=[d['index'] for d in contours_per_frame if d['area_pixels']>0]
        report['rejected_frames']=[d['index'] for d in contours_per_frame if d['area_pixels']==0]
    if video_selector:
        report['algorithm']='sam2-video-subject-medoid-composite'
        report['reference']={'index':reference_frame,'region':list(subject_region)}
        report['video_segmentation']=video_selector.report
        report['warning']='SAM2 适用于连续同一主体序列；遮挡、相似主体或稀疏帧可能漂移；检查每帧掩膜后再合成'
    if selector:
        report['reference']={'index':reference_frame,'region':list(subject_region),
                             'match_confidence':match_confidence,'matching_max_edge':960,
                             'ambiguity_margin':.06,'minimum_foreground_support':.5}
        report['warning']+='；参考筛选仅匹配相近大小和姿态的外观，不证明同一主体；请逐帧检查，失配帧不叠加'
    return out,bg,motion_mask,counts,report



def time_gradient(images, *, direction='horizontal',easing='smooth',colour_space='linear',
                  exposure_match='off',stripe=48,return_plan=False,valid_masks=None,return_support=False):
    from .time_composite import plan_axis,render_plan,validate_frames,valid_masks as normalize_masks,masked_midtones
    validate_frames(images)
    if exposure_match not in {'off','relative'}:raise ValueError('曝光策略无效')
    h,w=images[0].shape[:2];n=len(images)
    plan=plan_axis(w if direction=='horizontal' else h,n,kind='gradient_blend',direction=direction,easing=easing)
    factors=[1.]*n
    masks=normalize_masks(images,valid_masks)
    if exposure_match=='relative':
        base=[masked_midtones(images[i],masks[i]) for i in range(n)]
        measured=[v for v in base if v is not None]
        target=float(np.median(measured)) if measured else 0.
        factors=[float(np.clip(target/max(5.,v),.75,1.33)) if v is not None else 1. for v in base]
    result,support,geometry=render_plan(images,plan,colour_space=colour_space,factors=factors,stripe=stripe,
        masks=masks,return_support=True)
    shape=(1,w) if plan['axis']=='x' else (h,1)
    index=np.broadcast_to(np.uint8(np.rint(plan['lower'].astype(np.float32)*255/max(1,n-1))).reshape(shape),(h,w)).copy()
    weights=np.broadcast_to(np.uint8(np.rint(plan['alpha']*255)).reshape(shape),(h,w)).copy()
    report={'algorithm':'adjacent-time-gradient','frames':n,'direction':direction,'easing':easing,
        'colour_space':colour_space,'exposure_match':exposure_match,'exposure_factors':factors,
        'weight_sum':1.,'maximum_sources_per_pixel':2,
        'warning':'8位显示域近似线性光；不同时间移动主体会产生混合重影，请检查原尺寸候选'}
    report.update(geometry)
    if geometry and exposure_match=='relative':report['unmeasurable_exposure_frames']=[i for i,v in enumerate(base) if v is None]
    values=(result,index,weights,report,plan) if return_plan else (result,index,weights,report)
    return (*values,support) if return_support else values
