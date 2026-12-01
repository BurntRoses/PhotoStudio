"""Exposure-normalized colour motion detection for 8-bit SDR fusion.

Independent monotone channel fits treat clipping as an interval, rather than
discarding all pixels containing a saturated channel. No radiance reconstruction.
"""
from __future__ import annotations

import cv2
import numpy as np

from .task_control import checkpoint


def _hist_median(hist):
    """Exact uint8 median, including the average of two central codes."""
    cumulative=np.cumsum(hist)
    count=int(cumulative[-1])
    left,right=np.searchsorted(cumulative,[(count-1)//2,count//2],side='right')
    return (int(left)+int(right))/2


def _reference_median(image):
    hist=np.zeros(256,np.int64)
    for y in range(0,image.shape[0],128):
        checkpoint('测量参考曝光')
        gray=cv2.cvtColor(image[y:y+128],cv2.COLOR_BGR2GRAY)
        hist+=np.bincount(gray.ravel(),minlength=256)
    return _hist_median(hist[21:235])+21 if hist[21:235].any() else _hist_median(hist)


def _monotone(values, weights):
    """Weighted pool-adjacent-violators least-squares fit in input order."""
    blocks=[]
    for index,(value,weight) in enumerate(zip(values,weights)):
        blocks.append([index,index+1,float(value),float(weight)])
        while len(blocks)>1 and blocks[-2][2]>blocks[-1][2]:
            right=blocks.pop();left=blocks.pop();weight=left[3]+right[3]
            blocks.append([left[0],right[1],(left[2]*left[3]+right[2]*right[3])/weight,weight])
    result=np.empty(len(values),np.float32)
    for start,end,value,_ in blocks:result[start:end]=value
    return result


def response_curve(source, target, valid=None):
    """Fit corresponding native 8-bit samples; return LUT and fitted domain."""
    stride=max(1,int(np.ceil(max(source.shape)/512)))
    a=source[::stride,::stride];b=target[::stride,::stride]
    good=(a>3)&(a<252)&(b>3)&(b<252)
    if valid is not None:good &= valid[::stride,::stride]
    a=a[good];b=b[good]
    if a.size<32:return None,{'status':'insufficient_overlap','samples':int(a.size)}
    bins=(a.astype(np.int32)*96)//256
    joint=np.bincount(bins*256+b,minlength=96*256).reshape(96,256)
    source_counts=np.bincount(a,minlength=256)
    counts=joint.sum(axis=1)
    xs=[];ys=[];weights=[]
    for index in np.flatnonzero(counts>=8):
        start=(int(index)*256+95)//96;end=((int(index)+1)*256+95)//96
        xs.append(_hist_median(source_counts[start:end])+start)
        ys.append(_hist_median(joint[index])/255)
        weights.append(int(counts[index]))
    if len(xs)<4:
        ratio=float(np.median(b/np.maximum(a,1)))
        lut=np.clip(np.arange(256,dtype=np.float32)*ratio/255,0,1)
        return (lut,3,252),{'status':'limited_levels','samples':int(a.size),'levels':len(xs),
                              'normalization':'median-ratio-fallback'}
    fitted=_monotone(ys,weights)
    lut=np.interp(np.arange(256),xs,fitted).astype(np.float32)
    return (lut,xs[0],xs[-1]),{'status':'fitted','samples':int(a.size),'levels':len(xs),
                                  'source_domain':[xs[0],xs[-1]]}


def _motion_residual(source, target, curve, strength, *, rows=128, valid_support=None):
    """Update the full mask with bounded stripes, retaining the blur's halo."""
    lut,low,high=curve
    for y in range(0,source.shape[0],rows):
        checkpoint('检查曝光通道差异')
        # sigma .8 uses at most a 9-tap float kernel; four rows preserve
        # native full-image border behaviour at every stripe boundary.
        start=max(0,y-4);end=min(source.shape[0],y+rows+4)
        codes=source[start:end]
        residual=lut[codes]-target[start:end].astype(np.float32)/255
        below=codes<low;above=codes>high
        # Clipped/unobserved codes establish only a one-sided bound.
        residual[below]=np.minimum(residual[below],0)
        residual[above]=np.maximum(residual[above],0)
        np.abs(residual,out=residual)
        if valid_support is not None:
            support=valid_support[start:end].astype(np.float32)
            residual*=support
        residual=cv2.GaussianBlur(residual,(0,0),.8)
        if valid_support is not None:
            # Normalize by observed neighbours instead of eroding away real
            # motion at a warp edge. Unknown samples contribute no residual.
            residual/=np.maximum(cv2.GaussianBlur(support,(0,0),.8),1e-12)
        stop=min(source.shape[0],y+rows)
        measured=residual[y-start:stop-start]
        if valid_support is not None:measured[~valid_support[y:stop]]=0
        np.maximum(strength[y:stop],measured,out=strength[y:stop])


# The old float32 uncertainty has a finite set of values derived from uint8
# extrema. Store indices into that exact set, without quantizing the values.
_CODES=np.arange(256,dtype=np.float32)
_HIGH=np.clip((_CODES-235)/17,0,1)
_LOW=np.clip((12-_CODES)/9,0,1)
_CLIP_LEVELS=np.unique(np.r_[_HIGH,_LOW])
_CLIP_HIGH=np.searchsorted(_CLIP_LEVELS,_HIGH).astype(np.uint8)
_CLIP_LOW=np.searchsorted(_CLIP_LEVELS,_LOW).astype(np.uint8)


def _reference_uncertainty(reference, moving):
    codes=np.empty(reference.shape[:2],np.uint8);clipped_count=0
    for y in range(0,reference.shape[0],128):
        checkpoint('检查参考帧剪裁')
        sl=slice(y,y+128);stripe=reference[sl]
        low=stripe.min(axis=2);high=stripe.max(axis=2)
        codes[sl]=np.maximum(_CLIP_HIGH[high],_CLIP_LOW[low])
        clipped_count+=int(np.count_nonzero(((low<=3)|(high>=252))&moving[sl]))
    return codes,clipped_count


def _validate_images(images):
    if not 2<=len(images)<=120 or len({im.shape for im in images})!=1:
        raise ValueError('曝光融合需要 2–120 张同尺寸图像')
    if any(im.dtype!=np.uint8 or im.ndim!=3 or im.shape[2]!=3 or not im.size for im in images):
        raise ValueError('曝光融合需要同尺寸 8-bit BGR 图像')


def _valid_masks(images, valid_masks):
    masks=[None]*len(images) if valid_masks is None else list(valid_masks)
    if len(masks)!=len(images):raise ValueError('曝光有效掩膜数量不匹配')
    for mask,image in zip(masks,images):
        if mask is not None and (not isinstance(mask,np.ndarray) or mask.shape!=image.shape[:2]
                or mask.dtype!=np.uint8 or not np.all((mask==0)|(mask==255))):
            raise ValueError('曝光有效掩膜需要同尺寸 0/255 uint8 图像')
    masks=[None if mask is None or np.all(mask==255) else mask for mask in masks]
    if not any(mask is None for mask in masks):raise ValueError('曝光融合需要至少一张全幅有效参考帧，请重新配准或确认公共裁切')
    return masks


def analyze_exposure(images, *, ghost_threshold=.10, reference_index=-1, valid_masks=None):
    _validate_images(images)
    masks=_valid_masks(images,valid_masks)
    if not np.isfinite(ghost_threshold) or not 0<=ghost_threshold<=.5:
        raise ValueError('ghost_threshold 必须在 0–0.5')
    if (isinstance(reference_index,bool) or not isinstance(reference_index,(int,np.integer))
            or not -1<=reference_index<len(images)):
        raise ValueError('曝光参考帧序号无效；-1 自动选择，其余从 0 开始')
    automatic=reference_index==-1
    if reference_index==-1:
        complete=[i for i,mask in enumerate(masks) if mask is None]
        medians=[_reference_median(images[i]) for i in complete]
        center=(min(medians)+max(medians))/2
        reference_index=complete[int(np.argmin(np.abs(np.asarray(medians)-center)))]
    if masks[reference_index] is not None:
        raise ValueError('曝光参考帧必须全幅有效；请以该帧重新配准或确认公共裁切')
    reference=images[reference_index]
    strength=np.zeros(reference.shape[:2],np.float32)
    comparisons=[]
    for index,image in enumerate(images):
        if index==reference_index:continue
        checkpoint(f'检查彩色曝光与运动 {index+1}/{len(images)}')
        valid=None if masks[index] is None else masks[index]>0
        channels=[]
        for channel in range(3):
            source=image[...,channel];target=reference[...,channel]
            curve,detail=response_curve(source,target,valid)
            channels.append(detail)
            if curve is None:continue
            _motion_residual(source,target,curve,strength,valid_support=valid)
        comparisons.append({'index':index,'channels_bgr':channels})
    motion=np.uint8(strength>ghost_threshold)*255
    del strength
    k=min(11,max(3,(min(motion.shape)//160)|1))
    kernel=cv2.getStructuringElement(cv2.MORPH_ELLIPSE,(k,k))
    motion=cv2.morphologyEx(motion,cv2.MORPH_CLOSE,kernel)
    motion=cv2.dilate(motion,kernel,iterations=1)
    opacity=cv2.GaussianBlur(motion.astype(np.float32)/255,(0,0),max(1.,k/2))
    diagnostics={'reference_index':reference_index,'reference_selection':'automatic' if automatic else 'selected',
        'moving_area_fraction':round(float(np.mean(motion>0)),5),'ghost_threshold':ghost_threshold,
        'output_type':'SDR-exposure-fusion','pipeline':'mertens-colour-interval-4','exposure_weight':1.,
        'motion_normalization':'robust-monotone-BGR-clipping-intervals','comparison_channels':comparisons,
        'memory_policy':'exact uint8 histograms; 128-row channel residuals with 4-row halos; strength released before opacity'}
    if any(mask is not None for mask in masks):
        diagnostics.update(automatic_reference_candidates=[i for i,mask in enumerate(masks) if mask is None],
            geometric_valid_fraction=[1. if mask is None else float(np.count_nonzero(mask)/mask.size) for mask in masks],
            geometry_policy='full-support reference; valid-only response fits; support-normalized residual blur at warp edges',
            fusion_geometry_policy='Mertens contrast/saturation/exposure weights; normalized source pyramids exclude missing warp samples',
            coverage_encoding='uint16 hdr_coverage.tiff: geometrically valid frame count, not quality or motion probability')
    return motion,opacity,diagnostics


def prepare_exposure(images, *, ghost_threshold=.10, reference_index=-1, valid_masks=None):
    """Freeze one subject pose *before* building any blending pyramids.

    Fit static pixels from the reference into each source's display response.
    Replacing subjects at their source exposure avoids pasting a differently
    exposed reference onto an already contaminated multiscale result.
    """
    motion,opacity,diagnostics=analyze_exposure(images,ghost_threshold=ghost_threshold,
        reference_index=reference_index,valid_masks=valid_masks)
    masks=_valid_masks(images,valid_masks)
    reference=images[diagnostics['reference_index']]
    # A clipped reference does not identify a unique source exposure. Fade all
    # channels together to its display RGB, preserving the selected pose/colour
    # instead of independently driving channels to white (false magenta edges).
    prepared=[];fits=[]
    moving=motion>0
    moving_count=int(np.count_nonzero(moving))
    clip_codes=None;clipped_count=0
    static=None
    if moving_count:
        clip_codes,clipped_count=_reference_uncertainty(reference,moving)
        static=~moving
    for index,image in enumerate(images):
        checkpoint(f'统一运动主体姿态 {index+1}/{len(images)}')
        if index==diagnostics['reference_index'] or not moving_count:
            prepared.append(image)
            continue
        repaired=image.copy();channels=[]
        for channel in range(3):
            valid=static if masks[index] is None else static&(masks[index]>0)
            curve,detail=response_curve(reference[...,channel],image[...,channel],valid)
            channels.append(detail)
            if curve is None:
                # No static overlap cannot establish a photometric transform.
                # Keep the selected pose, explicitly report the lost exposure.
                lut=np.arange(256,dtype=np.float32)/255
            else:
                lut,low,high=curve
                # Continue the measured endpoint slopes, rather than force a
                # darker bracket's final few codes abruptly up to pure white.
                lo=int(np.ceil(low));hi=int(np.floor(high))
                span=min(16,max(1,hi-lo))
                lower=max(0,float(lut[min(hi,lo+span)]-lut[lo]))/span
                upper=max(0,float(lut[hi]-lut[max(lo,hi-span)]))/span
                lut=lut.copy()
                lut[:lo]=np.clip(lut[lo]+(np.arange(lo)-lo)*lower,0,1)
                lut[hi+1:]=np.clip(lut[hi]+(np.arange(hi+1,256)-hi)*upper,0,1)
            for y in range(0,image.shape[0],128):
                checkpoint('映射参考曝光')
                sl=slice(y,y+128);alpha=opacity[sl]
                mapped=lut[reference[sl,:,channel]]*255
                uncertain=_CLIP_LEVELS[clip_codes[sl]]
                mapped=mapped*(1-uncertain)+reference[sl,:,channel]*uncertain
                repaired[sl,:,channel]=np.uint8(np.clip(
                    image[sl,:,channel]*(1-alpha)+mapped*alpha+.5,0,255))
        fits.append({'index':index,'channels_bgr':channels})
        prepared.append(repaired)
    diagnostics.update({'motion_protection':'reference-pose-at-each-source-exposure-before-pyramids',
        'clipping_policy':'shared RGB fade to reference display values near clipping; no highlight reconstruction',
        'repair_channels':fits,'reference_clipped_motion_fraction':
            round(clipped_count/moving_count,5) if moving_count else 0.,
        'phase':'motion_preview',
        'memory_policy':'exact uint8 histograms; 128-row residual/repair stripes; lossless uint8 uncertainty indices only with motion; extra uint8 repaired sources; unchanged 70M-pixel decode cap'})
    diagnostics['unresolved_comparison_channels']=sum(
        channel['status']=='insufficient_overlap' for comparison in diagnostics['comparison_channels']
        for channel in comparison['channels_bgr'])
    diagnostics['warnings']=[]
    if any(mask is not None for mask in masks):
        diagnostics['warnings'].append('保留全画幅时仅从完整帧选择运动参考；边缘可能只有少数曝光可用，无法补回缺测高光/暗部。')
    if diagnostics['unresolved_comparison_channels']:
        diagnostics['warnings'].append('部分曝光通道缺少共同有效层次；这些通道的运动未能可靠检查。')
    if diagnostics['reference_clipped_motion_fraction']:
        diagnostics['warnings'].append('运动保护区域的参考帧存在剪裁；已丢失的高光或暗部细节无法恢复。')
    if any(c['status']=='insufficient_overlap' for f in fits for c in f['channels_bgr']):
        diagnostics['warnings'].append('部分运动区缺少静态曝光对应，使用参考显示值；请检查亮度过渡。')
    return prepared,motion,diagnostics


def _exposure_weight(image, mask):
    # Keep OpenCV MergeMertens' legacy RGB-to-gray coefficient ordering on
    # the BGR working array, so full-support comparisons use the same weights.
    weight=np.empty(image.shape[:2],np.float32)
    for y in range(0,image.shape[0],128):
        checkpoint('测量曝光权重条带')
        start=max(0,y-1);stop=min(image.shape[0],y+128);end=min(image.shape[0],stop+1)
        stripe=image[start:end].astype(np.float32)/255
        contrast=np.abs(cv2.Laplacian(cv2.cvtColor(stripe,cv2.COLOR_RGB2GRAY),cv2.CV_32F))[y-start:stop-start]
        if mask is not None:
            support=cv2.erode(mask[start:end],np.ones((3,3),np.uint8))[y-start:stop-start]
            contrast[support==0]=0
        stripe=stripe[y-start:stop-start]
        saturation=np.sqrt(np.sum((stripe-stripe.mean(axis=2,keepdims=True))**2,axis=2))
        exposed=np.prod(np.exp(-((stripe-.5)**2)/.08),axis=2)
        weight[y:stop]=contrast*saturation*exposed+1e-12
        if mask is not None:weight[y:stop][mask[y:stop]==0]=0
    return weight


def _render_supported(images,masks):
    h,w=images[0].shape[:2]
    levels=int(np.floor(np.log2(min(h,w))))
    denominator=np.zeros((h,w),np.float32)
    for image,mask in zip(images,masks):
        checkpoint('测量有效曝光权重');denominator+=_exposure_weight(image,mask)
    planes=[[],[],[]]
    for index,(image,mask) in enumerate(zip(images,masks)):
        checkpoint(f'融合有效曝光 {index+1}/{len(images)}')
        weights=[_exposure_weight(image,mask)];weights[0]/=denominator
        if index==len(images)-1:del denominator
        for _ in range(levels):weights.append(cv2.pyrDown(weights[-1]))
        support=None;expanded_support=None
        if mask is not None:
            support=[mask.astype(np.float32)/255]
            for _ in range(levels):support.append(cv2.pyrDown(support[-1]))
            expanded_support=[np.maximum(cv2.pyrUp(support[l+1],
                dstsize=(support[l].shape[1],support[l].shape[0])),1e-12) for l in range(levels)]
        for channel in range(3):
            checkpoint(f'融合曝光颜色通道 {channel+1}/3')
            gaussian=[image[...,channel].astype(np.float32)];gaussian[0]/=255
            if support is not None:gaussian[0]*=support[0]
            for level in range(levels):
                if support is None:gaussian.append(cv2.pyrDown(gaussian[-1]))
                else:gaussian.append(cv2.pyrDown(gaussian[-1]*support[level])/np.maximum(support[level+1],1e-12))
            for level in range(levels+1):
                lap=gaussian[level]
                if level<levels:
                    lowpass=gaussian[level+1] if support is None else gaussian[level+1]*support[level+1]
                    expanded=cv2.pyrUp(lowpass,dstsize=(lap.shape[1],lap.shape[0]))
                    if support is not None:expanded/=expanded_support[level]
                    cv2.subtract(lap,expanded,dst=lap)
                    del expanded,lowpass
                lap*=weights[level]
                if index==0:planes[channel].append(lap)
                else:planes[channel][level]+=lap
                gaussian[level]=None
            del gaussian,lap
        del support,expanded_support,weights
    output=np.empty_like(images[0])
    for channel,layers in enumerate(planes):
        checkpoint(f'重建曝光颜色通道 {channel+1}/3')
        result=layers.pop()
        while layers:
            layer=layers.pop();expanded=cv2.pyrUp(result,dstsize=(layer.shape[1],layer.shape[0]))
            expanded+=layer;result=expanded
            del expanded,layer
        result*=255;result+=.5;np.clip(result,0,255,out=result)
        output[...,channel]=result.astype(np.uint8)
    return output


def render_exposure(images, *, valid_masks=None):
    _validate_images(images)
    masks=_valid_masks(images,valid_masks)
    checkpoint('多尺度曝光融合')
    try:
        if any(mask is not None for mask in masks):
            result=_render_supported(images,masks)
            checkpoint('完成曝光融合')
            return result
        fused=cv2.createMergeMertens(1.,1.,1.).process(images)
    except cv2.error as exc:raise ValueError('Mertens 多尺度融合失败') from exc
    checkpoint('完成曝光融合')
    np.clip(fused,0,1,out=fused)
    result=np.empty_like(images[0])
    for y in range(0,result.shape[0],128):
        checkpoint('编码融合结果')
        sl=slice(y,y+128)
        result[sl]=np.uint8(fused[sl]*255+.5)
    return result


def exposure_fusion(images, *, ghost_threshold=.10, reference_index=-1, render=True, valid_masks=None):
    prepared,motion,diagnostics=prepare_exposure(images,ghost_threshold=ghost_threshold,
        reference_index=reference_index,valid_masks=valid_masks)
    if not render:return None,motion,diagnostics
    result=render_exposure(prepared,valid_masks=valid_masks)
    diagnostics['phase']='fusion'
    return result,motion,diagnostics
