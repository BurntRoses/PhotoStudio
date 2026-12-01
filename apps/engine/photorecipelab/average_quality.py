"""Bounded-scratch Welford average with explicit display-linear photometry."""
import math
import cv2
import numpy as np

from .scene_core import srgb_to_linear,linear_to_srgb
from .task_control import checkpoint

DECODE=srgb_to_linear(np.arange(256,dtype=np.uint8))
FULL_REGION=(0.,0.,1.,1.)


def measure(image,colour_space='linear',region=FULL_REGION,*,valid_mask=None):
    if colour_space not in {'linear','srgb'}:raise ValueError('时间平均色彩空间无效')
    if len(region)!=4 or not np.isfinite(region).all():raise ValueError('时间平均测光区域无效')
    left,top,right,bottom=region
    if not 0<=left<right<=1 or not 0<=top<bottom<=1:raise ValueError('时间平均测光区域边界无效')
    h,w=image.shape[:2];x1,y1,x2,y2=int(w*left),int(h*top),int(w*right),int(h*bottom)
    if valid_mask is not None and valid_mask.shape!=(h,w):raise ValueError('时间平均几何有效掩膜与工作帧不一致')
    if min(x2-x1,y2-y1)<min(8,h,w):raise ValueError('时间平均测光区域每边至少8像素')
    stride=max(1,math.ceil(math.sqrt((x2-x1)*(y2-y1)/262144)))
    sample=image[y1:y2:stride,x1:x2:stride]
    checkpoint('检查时间平均的稳定测光区域')
    if colour_space=='linear':
        rgb=cv2.LUT(sample,DECODE)
        values=rgb[:,:,0]*.0722+rgb[:,:,1]*.7152+rgb[:,:,2]*.2126
        good=(values>DECODE[12])&(sample.max(axis=2)<243);floor=float(DECODE[5])
    else:
        values=cv2.cvtColor(sample,cv2.COLOR_BGR2GRAY)
        good=(values>12)&(values<243);floor=5.
    valid=None if valid_mask is None else valid_mask[y1:y2:stride,x1:x2:stride]!=0
    if valid is not None:good&=valid
    reliable=int(good.sum())>=max(1,math.ceil(good.size*.04))
    measured=values[good] if reliable else (values if valid is None else values[valid])
    level=float(np.median(measured)) if measured.size else floor
    return {'median_luminance':level,'log2_luminance':float(np.log2(max(floor,level))),
        'reliable':reliable,'usable_fraction':float(good.mean()),'rect':[x1,y1,x2-x1,y2-y1],
        'sample_stride':stride,'sample_pixels':int(good.size),
        **({'valid_sample_fraction':float(valid.mean())} if valid is not None else {})}


def exposure_plan(measurements,mode):
    if mode not in {'off','relative'}:raise ValueError('时间平均曝光匹配模式无效')
    levels=[m['log2_luminance'] for m in measurements if m['reliable']]
    target=float(np.median(levels)) if levels else float(np.median([m['log2_luminance'] for m in measurements]))
    return [float(np.clip(2**(target-m['log2_luminance']),.65,1.5))
        if mode=='relative' and m['reliable'] else 1. for m in measurements],target


def accumulate(frames,shape,factors,colour_space='linear',stripe_rows=128,*,valid_masks=None,return_coverage=False):
    """RGB mean and scalar trace(M2); scratch grows with stripe, not image."""
    if type(stripe_rows) is not int or stripe_rows<1:raise ValueError('时间平均条带高度无效')
    h,w=shape[:2]
    if valid_masks is not None and (len(valid_masks)!=len(factors) or any(
            mask is not None and mask.shape!=(h,w) for mask in valid_masks)):
        raise ValueError('时间平均几何有效掩膜与工作帧不一致')
    masked=valid_masks is not None and any(mask is not None for mask in valid_masks)
    # Per-pixel observation counts fit uint16 under the import frame limit.
    seen=np.zeros((h,w),np.uint16) if masked else None
    mean=np.zeros((h,w,3),np.float32) if masked else np.empty((h,w,3),np.float32)
    # Trace of the three channel M2 values is sufficient for the existing
    # activity map. float64 accumulates that scalar without three RGB planes.
    m2=np.zeros((h,w),np.float64);limited=[];count=0
    for count,image in enumerate(frames,start=1):
        if image.shape!=shape or image.dtype!=np.uint8:raise ValueError('时间平均工作帧尺寸或位深改变')
        factor=factors[count-1];clamped=0;valid_pixels=0
        mask=valid_masks[count-1] if masked else None
        for y in range(0,h,stripe_rows):
            checkpoint(f'时间平均 {count}/{len(factors)} · {min(y+stripe_rows,h)}/{h}')
            source=image[y:y+stripe_rows]
            valid=None if mask is None else mask[y:y+stripe_rows]!=0
            valid_pixels+=source.shape[0]*w if valid is None else np.count_nonzero(valid)
            if colour_space=='linear':
                x=cv2.LUT(source,DECODE)
                if factor>1:
                    maximum=np.maximum(np.maximum(x[:,:,0],x[:,:,1]),x[:,:,2])
                    gain=np.minimum(factor,np.divide(1.,maximum,out=np.full_like(maximum,factor),where=maximum>0))
                    limited_gain=gain<factor
                    if valid is not None:limited_gain&=valid
                    clamped+=int(np.count_nonzero(limited_gain))
                    x=cv2.multiply(x,cv2.merge([gain,gain,gain]))
                elif factor!=1:x*=factor
            else:
                x=source.astype(np.float32);x*=factor;np.clip(x,0,255,out=x)
            mu=mean[y:y+stripe_rows]
            if masked:
                observed=seen[y:y+stripe_rows]
                observed+=1 if valid is None else valid
                delta=x-mu
                if valid is not None:delta*=valid[...,None]
                mu+=delta/np.maximum(observed,1)[...,None]
                product=delta*(x-mu)
                m2[y:y+stripe_rows]+=product.sum(axis=2,dtype=np.float64)
            elif count==1:mu[:]=x
            else:
                delta=x-mu;mu+=delta/count
                product=delta*(x-mu)
                m2[y:y+stripe_rows]+=product.sum(axis=2,dtype=np.float64)
        limited.append(clamped/max(1,valid_pixels))
    if count!=len(factors):raise ValueError('时间平均工作帧数量改变')
    result=np.empty((h,w,3),np.uint8);activity=np.empty((h,w),np.uint8);std_sum=0.
    counts=np.zeros(count+1,np.int64) if masked else None
    for y in range(0,h,stripe_rows):
        checkpoint('生成时间平均与时域活动图')
        mu=mean[y:y+stripe_rows]
        encoded=linear_to_srgb(mu) if colour_space=='linear' else mu
        result[y:y+stripe_rows]=np.uint8(np.clip(encoded+.5,0,255))
        n=count
        if masked:
            observed=seen[y:y+stripe_rows]
            counts+=np.bincount(observed.ravel(),minlength=count+1)
            n=observed.astype(np.int32)
        std=np.sqrt(np.maximum(m2[y:y+stripe_rows],0)/(3*np.maximum(n-1,1)))*(255 if colour_space=='linear' else 1)
        activity[y:y+stripe_rows]=np.uint8(np.clip(std*2.4,0,255));std_sum+=float(std.sum(dtype=np.float64))
    summary=None
    if masked:
        if counts[0]:raise ValueError('时间平均存在无有效来源的像素；请重新确认配准或裁切')
        nonempty=np.flatnonzero(counts)
        summary={'min_frames':int(nonempty[0]),'max_frames':int(nonempty[-1]),
                 'pixel_counts_by_frame_support':counts.tolist()}
    data=(result,activity,std_sum/(h*w),limited)
    return (*data,summary) if return_coverage else data


def combine(frames,shape,measurements,*,exposure_match='off',colour_space='linear',stripe_rows=128,valid_masks=None):
    factors,target=exposure_plan(measurements,exposure_match)
    result,activity,std,limited,coverage=accumulate(frames,shape,factors,colour_space,stripe_rows,
        valid_masks=valid_masks,return_coverage=True)
    logs=[m['log2_luminance'] for m in measurements]
    report={'algorithm':'striped-welford-RGB-mean-scalar-M2','frames':len(measurements),'colour_space':colour_space,
        'exposure_match':exposure_match,'exposure_factors':[round(f,6) for f in factors],
        'correction_log2':[float(np.log2(f)) for f in factors],
        'metering':measurements,'input_log2':logs,'target_log2':[target]*len(logs),
        'output_log2_predicted':[v+float(np.log2(f)) for v,f in zip(logs,factors)],
        'midtone_luminance':[round(m['median_luminance'],6) for m in measurements],
        'metering_unit':'relative linear luminance / EV' if colour_space=='linear' else 'sRGB luma code / log2 code gain',
        'mean_temporal_std':round(std,4),'gamut_limited_fraction':limited,'stripe_rows':stripe_rows,
        'activity':'post-correction sample standard deviation, RMS across RGB, x2.4; motion/light/noise combined, not uncertainty',
        'exposure_policy':'median reliable log luminance, gain .65..1.5; unreliable frames unchanged; optional correction may remove intentional lighting',
        'colour_policy':'common linear RGB gain capped by brightest channel' if colour_space=='linear' else 'legacy code multiplication and channel clipping',
        'limits':'8-bit display sRGB approximation, not calibrated RAW radiance; moving content intentionally blends; exposure graph predicts unclipped gain'}
    if coverage is not None:
        report.update(coverage=coverage,activity=report['activity']+'; defined as zero for one observation',
                      geometry_policy='mean, metering and activity ignore unsupported warp pixels')
    return result,activity,report
