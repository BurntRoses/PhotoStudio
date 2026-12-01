"""Bounded-scratch dark rank selection with exact provenance and opt-in checks."""
import math
import cv2
import numpy as np
from .task_control import checkpoint


def _isolated_threshold(gray,requested,rows,mask=None):
    from .restoration_quality import _noise_sigma
    h,w=gray.shape;sigma=_noise_sigma(gray,valid_mask=mask)*255 if min(h,w)>=5 else 0.
    threshold=min(256,max(requested,int(math.ceil(6*sigma))))
    evidence=np.full((h,w),256,np.uint16)
    # A wider real-neighbour support window preserves the endpoints of thin
    # lines, which have only one neighbour in a 3x3 window. Borders stay intact.
    for y in range(2,h-2,rows):
        checkpoint('检查来源帧的空间孤立暗点')
        end=min(h-2,y+rows);block=gray[y-1:end+1]
        centre=gray[y:end,2:-2];median=cv2.medianBlur(block,3)[1:-1,2:-2]
        neighbours=np.zeros_like(centre,np.uint8);ceiling=centre.astype(np.uint16)+threshold/2
        observed=None if mask is None else cv2.erode(
            mask[y-2:end+2],np.ones((5,5),np.uint8))[2:-2,2:-2]>0
        for dy in (-2,-1,0,1,2):
            for dx in (-2,-1,0,1,2):
                if dy or dx:neighbours+=gray[y+dy:end+dy,2+dx:w-2+dx]<=ceiling
        possible=(median.astype(np.int16)-centre>=threshold)&(neighbours<=1)
        if observed is not None:possible &= observed
        evidence[y:end,2:-2][possible]=threshold
    return evidence,sigma,threshold


def reduce_dark(images,*,mode='source',robust='off',frame_count=None,threshold=20,stripe_rows=128,
                return_details=False,valid_masks=None):
    from .tonal_quality import _bgr8
    count=len(images) if frame_count is None else frame_count
    if type(count) is not int or not 2<=count<=65535:raise ValueError('暗值合成需要2–65535张照片')
    if mode not in {'source','channel'} or robust not in {'off','second','isolated'}:raise ValueError('暗值合成模式无效')
    if robust!='off' and count<3:raise ValueError('第二暗值或孤立点保护至少需要三张照片')
    if robust=='isolated' and mode!='source':raise ValueError('空间孤立暗点保护需要整像素来源模式')
    if type(threshold) is not int or not 4<=threshold<=80 or type(stripe_rows) is not int or stripe_rows<1:
        raise ValueError('暗点阈值或条带高度无效')
    iterator=iter(images)
    try:initial=next(iterator)
    except StopIteration as exc:raise ValueError('暗值工作帧数量不足') from exc
    _bgr8(initial);shape=initial.shape;h,w=shape[:2]
    if valid_masks is not None:
        from .time_composite import valid_masks as normalize_masks
        # This path is used by aligned, already materialized work frames.
        if len(images)!=count:raise ValueError('暗值工作帧数量不一致')
        valid_masks=normalize_masks(images,valid_masks)
        if all(mask is None for mask in valid_masks):valid_masks=None
    first_mask=valid_masks[0] if valid_masks is not None else None
    support=None if valid_masks is None else (
        np.ones((h,w),np.uint16) if first_mask is None else (first_mask>0).astype(np.uint16))
    first=initial.copy();index=np.zeros(shape[:2] if mode=='source' else shape,np.uint16)
    first_luma=cv2.cvtColor(initial,cv2.COLOR_BGR2GRAY) if mode=='source' else None
    ranked=robust!='off'
    second=np.empty_like(first) if ranked and mode=='source' else np.full(shape,256,np.uint16) if ranked else None
    second_luma=np.full((h,w),256,np.uint16) if ranked and mode=='source' else None
    second_index=np.zeros_like(index) if ranked else None
    evidence=None;noise=[]
    if robust=='isolated':
        evidence,sigma,limit=_isolated_threshold(first_luma,threshold,stripe_rows,first_mask);noise.append({'sigma_luma_codes':sigma,'effective_threshold':limit})
    del initial
    actual=1
    for actual,image in enumerate(iterator,start=2):
        checkpoint(f'暗值来源选择 {actual}/{count}')
        if actual>count:raise ValueError('暗值工作帧数量超过声明')
        _bgr8(image)
        if image.shape!=shape:raise ValueError('暗值合成需要同尺寸照片')
        lum=cv2.cvtColor(image,cv2.COLOR_BGR2GRAY) if mode=='source' else None
        mask=valid_masks[actual-1] if valid_masks is not None else None
        candidate=None
        if robust=='isolated':
            candidate,sigma,limit=_isolated_threshold(lum,threshold,stripe_rows,mask);noise.append({'sigma_luma_codes':sigma,'effective_threshold':limit})
        for y in range(0,h,stripe_rows):
            checkpoint(f'暗值条带 {actual}/{count} · {min(y+stripe_rows,h)}/{h}')
            row=image[y:y+stripe_rows];out=first[y:y+stripe_rows];idx=index[y:y+stripe_rows]
            value=lum[y:y+stripe_rows] if mode=='source' else row
            lowest=first_luma[y:y+stripe_rows] if mode=='source' else out
            replace=value<lowest
            if support is not None:
                coverage=support[y:y+stripe_rows];seen=coverage>0
                observed=True if mask is None else mask[y:y+stripe_rows]>0
                coverage+=observed
                if mode=='channel':
                    seen=seen[...,None]
                    if mask is not None:observed=observed[...,None]
                replace=(replace | ~seen) & observed
            if ranked:
                next_value=second_luma[y:y+stripe_rows] if mode=='source' else second[y:y+stripe_rows]
                new_second=(~replace)&(value<next_value)
                demote=replace
                if support is not None:new_second &= observed;demote=replace&seen
                next_idx=second_index[y:y+stripe_rows]
                if mode=='source':
                    cv2.copyTo(row,np.uint8(new_second)*255,second[y:y+stripe_rows])
                    cv2.copyTo(out,np.uint8(demote)*255,second[y:y+stripe_rows])
                next_value[new_second]=value[new_second];next_idx[new_second]=actual-1
                next_value[demote]=lowest[demote];next_idx[demote]=idx[demote]
            if mode=='source':
                use=np.uint8(replace)*255
                cv2.copyTo(row,use,out)
                if support is None:cv2.min(lowest,value,dst=lowest)
                else:cv2.copyTo(value,use,lowest)
            elif support is None:np.minimum(out,row,out=out)
            else:np.copyto(out,row,where=replace)
            idx[replace]=actual-1
            if evidence is not None:evidence[y:y+stripe_rows][replace]=candidate[y:y+stripe_rows][replace]
    if actual!=count:raise ValueError('暗值工作帧数量不足')
    if support is not None and support.min()==0:
        raise ValueError('暗值合成含无有效观测的像素，请确认配准或裁切公共区域')
    changed=np.zeros((h,w),np.uint8);gap=np.zeros((h,w),np.uint8)
    for y in range(0,h,stripe_rows):
        checkpoint('建立暗值秩差与替换记录')
        if ranked:
            enough=True if support is None else support[y:y+stripe_rows]>=2
            delta=(second_luma[y:y+stripe_rows].astype(np.int16)-first_luma[y:y+stripe_rows] if mode=='source' else
                (second[y:y+stripe_rows].astype(np.int16)-first[y:y+stripe_rows]).max(axis=2))
            if support is not None:delta[~enough]=0
            gap[y:y+stripe_rows]=np.uint8(np.clip(delta,0,255))
            if robust=='isolated':
                replace=delta>=evidence[y:y+stripe_rows];changed[y:y+stripe_rows]=np.uint8(replace)*255
                cv2.copyTo(second[y:y+stripe_rows],changed[y:y+stripe_rows],first[y:y+stripe_rows])
                index[y:y+stripe_rows][replace]=second_index[y:y+stripe_rows][replace]
            elif robust=='second' and support is not None:
                changed[y:y+stripe_rows]=np.uint8(enough)*255
                second[y:y+stripe_rows][~enough]=first[y:y+stripe_rows][~enough]
                second_index[y:y+stripe_rows][~enough]=index[y:y+stripe_rows][~enough]
    if robust=='second':
        first=second.astype(np.uint8) if mode=='channel' else second;index=second_index
        if support is None:changed.fill(255)
    legacy=index if mode=='source' else index[:,:,1]
    preview_lut=np.uint8(np.clip(np.arange(count,dtype=np.float32)*255.0/max(1,count-1),0,255))
    selection=preview_lut[legacy]
    outliers=np.uint8(np.minimum(np.arange(256,dtype=np.uint16)*5,255))[gap]
    mixed_count=0
    if mode=='channel':
        for y in range(0,h,stripe_rows):
            checkpoint('统计通道混合来源')
            part=index[y:y+stripe_rows]
            mixed_count+=int(np.count_nonzero((part[:,:,0]!=part[:,:,1])|(part[:,:,0]!=part[:,:,2])))
    mixed=mixed_count/(h*w)
    report={'algorithm':'striped-source-dark-rank' if mode=='source' else 'striped-channel-dark-rank',
        'frames':count,'mode':mode,'robust':robust,'stripe_rows':stripe_rows,'second_rank_allocated':ranked,
        'synthetic_color_fraction':round(mixed,6),'mixed_channel_source_fraction':mixed,
        'mixed_source_semantics':'different source indices, not proof of false colour',
        'second_darkest_difference_fraction':round(float(np.mean(gap>8)),6),'rank_difference_available':ranked,
        'rank_difference_semantics':'second minus first gray/channel code x5; not a cold-pixel truth mask',
        'replacement_fraction':float(np.mean(changed!=0)),'isolated_threshold':threshold if robust=='isolated' else None,
        'isolated_noise':noise,'source_index':'uint16 zero-based; channel mode BGR planes in memory, RGB planes in TIFF',
        'legacy_index_preview':'whole source' if mode=='source' else 'green channel only; exact RGB indices in TIFF',
        'isolation_rule':'source 3x3 median deficit and temporal rank gap >= max(requested,6*MAD sigma), at most one dark neighbour in 5x5; 2px image border excluded' if robust=='isolated' else None,
        'limitations':'8-bit gamma BGR / quantized OpenCV gray ranking; no radiometric calibration. Second rank can suppress legitimate dark motion; isolated mode cannot distinguish a true tiny dark object or repeated cold defect. Spatial/temporal evidence is not a defect probability.'}
    if support is not None:
        report['geometry_support']={
            'rule':'rank fully observed source pixels only; retain sole observation under second rank',
            'incomplete_pixels':int(np.count_nonzero(support<count)),
            'single_observation_pixels':int(np.count_nonzero(support==1)),
            'available_frame_range':[int(support.min()),int(support.max())],
        }
    output=(first,selection,outliers,report)
    return (*output,index,changed) if return_details else output
