"""Robust temporal background with shared colour weights and bounded scratch.

Temporal agreement is observable; background identity behind persistent
occluders is not. No inpainting, spatial smoothing or exposure normalization.
"""
from __future__ import annotations

import math
import cv2
import numpy as np

from .task_control import checkpoint

SCRATCH_BYTES = 64*1024**2


def _valid_masks(images, valid_masks):
    masks=[None]*len(images) if valid_masks is None else list(valid_masks)
    if len(masks)!=len(images):raise ValueError('背景有效掩膜数量不匹配')
    for mask,image in zip(masks,images):
        if mask is not None and (not isinstance(mask,np.ndarray) or mask.shape!=image.shape[:2]
                or mask.dtype!=np.uint8 or not np.all((mask==0)|(mask==255))):
            raise ValueError('背景有效掩膜需要同尺寸 0/255 uint8 图像')
    return [None if mask is None or np.all(mask==255) else mask for mask in masks]


def _observed_median(values, counts):
    """Median of finite observations padded with +inf along axis zero.

    Empty pixels explicitly yield zero; their coverage/diagnostics remain zero.
    Avoid nanmedian warnings and never use the unavailable RGB values.
    """
    ordered=np.sort(values,axis=0)
    lo=np.maximum(counts-1,0)//2;hi=counts//2
    a=np.take_along_axis(ordered,lo[None],axis=0)[0]
    b=np.take_along_axis(ordered,hi[None],axis=0)[0]
    return np.where(counts>0,(a+b)*.5,0)


def _temporal_noise(images, valid_masks=None):
    """Native mixed differences of disjoint temporal pairs; supports DiskFrame.

    Never downsample before measuring: aliasing would conflate texture and
    sensor noise. Shared spatial texture cancels before the 3x3 mixed filter;
    independent equal-variance frame noise has RMS gain 6 * sqrt(2).
    Sparse row windows keep file reads and scratch independent of frame height.
    """
    h,w=images[0].shape[:2]
    if min(h,w)<5:return 0.,[]
    centers=np.unique(np.linspace(2,h-3,min(12,h-4)).astype(int))
    step=max(1,math.ceil((w-4)/512));samples=[];sigmas=[]
    kernel=np.float32([[1,-2,1],[-2,4,-2],[1,-2,1]])
    for index in range(0,len(images)-1,2):
        checkpoint(f'测量原像素背景噪声 {index+1}/{len(images)}')
        for y in centers:
            window=images[index][y-1:y+2].astype(np.float32)-images[index+1][y-1:y+2].astype(np.float32)
            residual=cv2.filter2D(window,-1,kernel)[1,2:w-2:step]
            if valid_masks is not None:
                valid=np.ones((3,w),np.uint8)
                for mask in valid_masks[index:index+2]:
                    if mask is not None:valid &= np.uint8(mask[y-1:y+2]>0)
                # The actual 3x3 filter footprint must be observed in both
                # frames. Invalid border values cannot inflate noise/cutoff.
                observed=cv2.erode(valid,np.ones((3,3),np.uint8))[1,2:w-2:step]>0
                residual=residual[observed]
            samples.append(residual.reshape(-1))
        values=np.concatenate(samples);samples.clear()
        if not values.size:
            sigmas.append(None)
            continue
        values-=np.median(values)
        sigmas.append(float(np.median(np.abs(values))/(6*math.sqrt(2)*.67448975)))
    measured=[sigma for sigma in sigmas if sigma is not None]
    return (float(np.median(measured)) if measured else 0.),sigmas


def estimate_background(images, *, threshold=24, mode='robust', noise_model='adaptive', stripe=48, return_support=False, valid_masks=None):
    from .scene_quality import _validate
    _validate(images, 3)
    if (not isinstance(threshold, (int,float,np.integer,np.floating)) or isinstance(threshold,(bool,np.bool_))
            or not math.isfinite(threshold) or not 5<=threshold<=100
            or mode not in {'median','medoid','robust'} or noise_model not in {'adaptive','fixed'}
            or type(stripe) is not int or stripe<1):
        raise ValueError('背景恢复阈值、像素规则或条带大小无效')
    h,w=images[0].shape[:2];n=len(images)
    masks=_valid_masks(images,valid_masks)
    masked=any(mask is not None for mask in masks)
    # Includes median partition copies, RGB residuals and robust work planes.
    rows=max(1,min(stripe, SCRATCH_BYTES//max(1,n*w*(64 if masked else 48))))
    result=np.empty((h,w,3),np.uint8)
    occupancy=np.empty((h,w),np.uint8);agreement=np.empty_like(occupancy)
    support=np.empty((h,w),np.float32) if return_support else None
    sigma,pair_sigmas=(_temporal_noise(images,masks if masked else None)
                       if mode=='robust' and noise_model=='adaptive' else (0.,[]))
    cutoff_cap=max(float(threshold),3.5*sigma)
    total_support=0.;low_support=0;fallback_count=0;variable_count=0
    missing_count=0;few_observations=0;coverage_min=n;coverage_max=0
    for y in range(0,h,rows):
        checkpoint(f'恢复背景条带 {min(y+rows,h)}/{h}')
        end=min(y+rows,h)
        block=np.empty((n,end-y,w,3),np.float32)
        for index,image in enumerate(images):
            checkpoint()
            block[index]=image[y:end]
        valid=None;coverage=None
        if masked:
            valid=np.stack([np.ones((end-y,w),bool) if mask is None else mask[y:end]>0 for mask in masks])
            coverage=np.sum(valid,axis=0,dtype=np.int32)
            missing_count+=int(np.count_nonzero(coverage==0))
            few_observations+=int(np.count_nonzero(coverage<3))
            coverage_min=min(coverage_min,int(coverage.min()));coverage_max=max(coverage_max,int(coverage.max()))
            if valid.all():valid=None
        centre=np.median(block,axis=0)
        incomplete=None
        if valid is not None:
            block[~valid]=0
            # Most registered pixels still have every frame. Keep their fast
            # partition path, and sort only pixels with unavailable samples.
            incomplete=coverage<n
            centre[incomplete]=_observed_median(
                np.where(valid[:,incomplete,None],block[:,incomplete],np.inf),coverage[incomplete,None])
        residual=np.abs(block-centre)
        distance=np.max(residual,axis=3)
        stable=distance<=threshold
        if valid is not None:stable &= valid
        counts=np.sum(stable,axis=0)
        if mode=='robust':
            # Channel residuals are measured about each channel's own temporal
            # median, then pooled into one robust scale and one RGB weight.
            scale=np.median(residual,axis=(0,3))/.67448975
            if valid is not None:
                pooled=np.where(valid[:,incomplete,None],residual[:,incomplete],np.inf).transpose(0,2,1).reshape(n*3,-1)
                scale[incomplete]=_observed_median(pooled,coverage[incomplete]*3)/.67448975
                del pooled
            cutoff=np.clip(3.5*scale,2.5,cutoff_cap)
            weights=distance/cutoff[None]
            np.square(weights,out=weights);weights*= -1;weights+=1
            np.maximum(weights,0,out=weights);np.square(weights,out=weights)
            if valid is not None:weights[~valid]=0
            weight_sum=np.sum(weights,axis=0)
            weight_square_sum=np.sum(weights*weights,axis=0)
            effective=np.divide(weight_sum*weight_sum,weight_square_sum,
                out=np.zeros_like(weight_sum),where=weight_square_sum>0)
            candidate=np.sum(block*weights[:,:,:,None],axis=0)/np.maximum(weight_sum[:,:,None],1e-12)
            fallback=weight_sum<1e-6
            if valid is not None:fallback &= coverage>0
            if np.any(fallback):
                # A channelwise centre may not be an observed colour mode.
                # Keep an actual RGB vector instead of inventing a black pixel
                # for alternating R/G/B observations with no central support.
                distances=np.sum(residual,axis=3)
                if valid is not None:distances[~valid]=np.inf
                chosen=np.argmin(distances,axis=0)
                nearest=np.take_along_axis(block,chosen[None,:,:,None],axis=0)[0]
                candidate[fallback]=nearest[fallback];effective[fallback]=1
                fallback_count+=int(np.count_nonzero(fallback))
        elif mode=='medoid':
            distances=np.sum(residual,axis=3)
            if valid is not None:distances[~valid]=np.inf
            chosen=np.argmin(distances,axis=0)
            candidate=np.take_along_axis(block,chosen[None,:,:,None],axis=0)[0]
            # Exactly one frame contributes, even if many agree with it.
            effective=np.ones((end-y,w),np.float32)
            if valid is not None:effective[coverage==0]=0
        else:
            candidate=centre
            effective=None  # nonlinear per-channel order statistic, no mean weights
        result[y:end]=np.uint8(np.clip(candidate+.5,0,255))
        fraction=counts/n if valid is None else np.divide(counts,coverage,out=np.zeros_like(coverage,dtype=float),where=coverage>0)
        occupancy[y:end]=np.uint8((1-fraction)*255+.5)
        agreement[y:end]=np.uint8(fraction*255+.5)
        if valid is not None:occupancy[y:end][coverage==0]=0
        if effective is None:
            effective=np.full((end-y,w),np.nan,np.float32)
            if valid is not None:effective[coverage==0]=0
        else:
            total_support+=float(np.sum(effective,dtype=np.float64))
            low_support+=int(np.count_nonzero(effective<2))
        if support is not None:support[y:end]=effective
        # Temporal span within each channel, never across unrelated B/G/R.
        span=np.max(np.max(block,axis=0)-np.min(block,axis=0),axis=2)
        if valid is not None:
            span[incomplete]=np.max(np.max(np.where(valid[:,incomplete,None],block[:,incomplete],-np.inf),axis=0)
                                   -np.min(np.where(valid[:,incomplete,None],block[:,incomplete],np.inf),axis=0),axis=1)
        variable_count+=int(np.count_nonzero(span>threshold*2))
    report={'algorithm':'Tukey-temporal-background' if mode=='robust' else 'temporal-background-median',
        'mode':mode,'frames':n,'difference_threshold':float(threshold),'working_space':'8-bit display BGR code values',
        'noise_model':noise_model if mode=='robust' else 'not used',
        'temporal_noise_sigma_codes':sigma if any(s is not None for s in pair_sigmas) else None,'pair_temporal_noise_sigma_codes':pair_sigmas,
        'robust_cutoff_cap_codes':cutoff_cap if mode=='robust' else None,
        'robust_window':'clip(3.5 * temporal pooled MAD / .67448975, 2.5, max(threshold, 3.5 * temporal-pair sigma))',
        'noise_scope':'median disjoint-pair mixed-difference MAD at <=12 native rows x512 columns x3 channels; shared texture cancels; motion/correlation can bias it',
        'mean_foreground_occupancy':float(np.mean(occupancy,dtype=np.float64)/255),
        'occupancy_semantics':'fraction outside the temporal median threshold; not semantic foreground occupancy',
        'uncertain_area_fraction':float(np.mean(agreement<128)),
        'agreement_semantics':'fraction near temporal median; not probability of a correct or unobstructed background',
        'mean_effective_support':total_support/(h*w) if mode!='median' else None,
        'low_support_area_fraction':low_support/(h*w) if mode!='median' else None,
        'support_semantics':'Kish (sum w)^2/sum(w^2); medoid=one; per-channel median=undefined (NaN)',
        'support_limitations':'weight diversity only; repeated frames and temporal noise correlation are not measured',
        'fallback_source_fraction':fallback_count/(h*w),'variable_area_fraction':variable_count/(h*w),
        'row_stripe':rows,'scratch_budget_bytes':SCRATCH_BYTES,'exposure_normalization':False,
        'resampling':'none in background reducer',
        'warning':'稳定性与贡献数不证明真实背景；持续遮挡超过半数帧无法可靠恢复，请检查原帧、阴影、树叶和水面'}
    if masked:
        report.update(geometry_policy='unavailable observations excluded from noise, median, MAD, weights, fallback and temporal diagnostics',
            geometric_valid_fraction=[1. if mask is None else float(np.count_nonzero(mask)/mask.size) for mask in masks],
            geometric_coverage_range=[coverage_min,coverage_max],unobserved_area_fraction=missing_count/(h*w),
            fewer_than_three_observations_fraction=few_observations/(h*w),
            coverage_encoding='uint16 background_coverage.tiff: geometrically observed frame count, not independent or unobstructed background observations',
            occupancy_semantics='fraction of geometrically observed frames outside the temporal median threshold; zero where unobserved',
            agreement_semantics='fraction of geometrically observed frames near temporal median; zero where unobserved; not background probability',
            noise_scope=report['noise_scope']+'; only fully observed 3x3 footprints in both frames; unavailable pairs=null',
            warning=report['warning']+'；边缘可能不足三张有效观测，无观测区输出零并由coverage标明，请先检查或确认公共裁切')
    output=(result,occupancy,agreement,report)
    return (*output,support) if return_support else output


class DiskFrame:
    """Row slices from a staged RGB byte file; no full-stack resident mappings."""
    dtype=np.dtype('uint8')

    def __init__(self,path,index,shape):
        self.path=path;self.shape=shape;self.offset=index*math.prod(shape)

    def __getitem__(self,rows):
        start,end,step=rows.indices(self.shape[0])
        if step!=1:raise ValueError('背景缓存只支持连续行')
        with self.path.open('rb') as stream:
            stream.seek(self.offset+start*self.shape[1]*3)
            data=np.fromfile(stream,dtype=np.uint8,count=(end-start)*self.shape[1]*3)
        return data.reshape(end-start,self.shape[1],3)
