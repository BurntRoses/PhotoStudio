"""Optional bounded DIS residual registration, composed with global geometry.

OpenCV DIS estimates a reference-to-globally-aligned field. RGB is sampled
directly from the size-matched source once, never from the interpolated guide.
These are motion diagnostics, not depth, segmentation or optical ground truth.
"""
from __future__ import annotations
import cv2
import numpy as np

from .task_control import checkpoint

ANALYSIS_EDGE=1600
STRIPE_ROWS=128


def _flow(reference,current):
    return cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_MEDIUM).calc(reference,current,None)


def _field(reference,aligned,mask):
    h,w=reference.shape[:2]
    scale=min(1.,ANALYSIS_EDGE/max(h,w))
    size=(max(1,round(w*scale)),max(1,round(h*scale)))
    sx,sy=size[0]/w,size[1]/h
    if min(size)<32:
        return np.zeros((size[1],size[0],2),np.float32),{'method':'skipped','reason':'analysis narrower than 32 pixels','analysis_size':list(size)}
    def guide(image):
        gray=cv2.cvtColor(image,cv2.COLOR_BGR2GRAY)
        if size!=(w,h):gray=cv2.resize(gray,size,interpolation=cv2.INTER_AREA)
        return cv2.GaussianBlur(gray,(5,5),.8)
    a=guide(reference);b=guide(aligned)
    checkpoint('估计局部正向位移')
    forward=_flow(a,b)
    checkpoint('核对局部反向一致性')
    backward=_flow(b,a)
    y,x=np.mgrid[:size[1],:size[0]].astype(np.float32)
    mx=x+forward[...,0];my=y+forward[...,1]
    reverse=cv2.remap(backward,mx,my,cv2.INTER_LINEAR,borderMode=cv2.BORDER_CONSTANT)
    distance=np.hypot(forward[...,0]/sx,forward[...,1]/sy)
    consistency=np.hypot((forward[...,0]+reverse[...,0])/sx,(forward[...,1]+reverse[...,1])/sy)
    before=b.astype(np.float32)-a
    after=cv2.remap(b,mx,my,cv2.INTER_LINEAR).astype(np.float32)-a
    gain=cv2.boxFilter(before*before-after*after,-1,(9,9))
    valid=(cv2.resize(mask.astype(np.float32)/255,size,interpolation=cv2.INTER_AREA)>=1-1e-6
           if size!=(w,h) else mask==255)
    valid=cv2.erode(np.uint8(valid)*255,np.ones((17,17),np.uint8))
    target=cv2.remap(valid,mx,my,cv2.INTER_LINEAR,borderMode=cv2.BORDER_CONSTANT)==255
    keep=(distance>=.5)&(distance<=5)&(consistency<.5)&(gain>1)&(valid==255)&target
    keep=cv2.erode(np.uint8(keep)*255,np.ones((3,3),np.uint8))>0
    field=np.where(keep[...,None],forward,0).astype(np.float32)
    info={'method':'OpenCV DIS medium; forward-backward and guide-error gates',
          'analysis_size':list(size),'analysis_scale_xy':[sx,sy],
          'accepted_analysis_fraction':float(keep.mean()),'native_shift_range':[.5,5.],
          'forward_backward_native_limit':.5,'minimum_guide_mse_gain':1.,
          'median_accepted_shift_native':float(np.median(distance[keep])) if keep.any() else 0.,
          'median_accepted_fb_native':float(np.median(consistency[keep])) if keep.any() else 0.,
          'median_accepted_guide_mse_gain':float(np.median(gain[keep])) if keep.any() else 0.}
    return field,info


def refine_pair(reference,source,aligned,mask,geometry):
    """Return corrected RGB, exact measured support and inspectable diagnostics.

    Global affine maps may be forward or inverse. The residual field always
    maps reference output locations into global-output coordinates, so it must
    be composed with the *inverse* of the forward affine before sampling RGB.
    """
    h,w=reference.shape[:2]
    if source.shape!=reference.shape or aligned.shape!=reference.shape or mask.shape!=(h,w):
        raise ValueError('局部连拍配准需要同尺寸源、全局候选和有效掩膜')
    if min(h,w)<32:
        return aligned,mask,{'method':'skipped','reason':'image smaller than 32 pixels'}
    if max(h,w)>=32767:raise ValueError('局部连拍配准需要各边小于32767像素，请先限制工作尺寸')
    if np.array_equal(reference,aligned):
        return aligned,mask,{'method':'identity','accepted_analysis_fraction':0.,'corrected_native_fraction':0.}
    field,info=_field(reference,aligned,mask)
    if not np.any(field):
        return aligned,mask,{**info,'corrected_native_fraction':0.,'resampling':'unchanged global result'}
    matrix=np.asarray(geometry['transform'],np.float64)
    if matrix.shape!=(2,3) or not np.isfinite(matrix).all():raise ValueError('全局变换记录无效')
    inverse=matrix if geometry['transform_inverse'] else cv2.invertAffineTransform(matrix)
    ah,aw=field.shape[:2];sx,sy=aw/w,ah/h
    output=np.empty_like(reference);support=np.empty((h,w),np.uint8);corrected=0
    grid_x=np.arange(w,dtype=np.float32)[None,:]
    sample_x=np.broadcast_to((grid_x+.5)*sx-.5,(STRIPE_ROWS,w))
    for y in range(0,h,STRIPE_ROWS):
        checkpoint('从原工作帧一次采样局部配准')
        end=min(h,y+STRIPE_ROWS);rows=end-y
        grid_y=np.arange(y,end,dtype=np.float32)[:,None]
        sample_y=np.broadcast_to((grid_y+.5)*sy-.5,(rows,w))
        residual=cv2.remap(field,sample_x[:rows],sample_y,cv2.INTER_LINEAR,borderMode=cv2.BORDER_REPLICATE)
        dx=residual[...,0]/sx;dy=residual[...,1]/sy
        changed=(dx!=0)|(dy!=0);corrected+=int(changed.sum())
        rx=grid_x+dx;ry=grid_y+dy
        mx=np.float32(inverse[0,0]*rx+inverse[0,1]*ry+inverse[0,2])
        my=np.float32(inverse[1,0]*rx+inverse[1,1]*ry+inverse[1,2])
        fixed,fraction=cv2.convertMaps(mx,my,cv2.CV_16SC2)
        result=cv2.remap(source,fixed,fraction,cv2.INTER_LINEAR,borderMode=cv2.BORDER_CONSTANT)
        # Exact OpenCV 1/32-pixel bilinear taps. Unlike a black-pixel test,
        # this includes real zeros and excludes partially padded samples.
        valid=(fixed[...,0]>=0)&(fixed[...,1]>=0)
        valid &= fixed[...,0] < w-(fraction%32>0)
        valid &= fixed[...,1] < h-(fraction//32>0)
        output[y:end]=np.where(changed[...,None],result,aligned[y:end])
        support[y:end]=np.where(changed,np.uint8(valid)*255,mask[y:end])
    info.update(corrected_native_fraction=corrected/(h*w),
                resampling='compose residual field with global inverse; sample size-matched source once; zero corrections retain exact global pixels',
                limits='grayscale DIS, <=1600px guide, empirical gates; not depth/occlusion truth or a guarantee against interpolation detail loss')
    return output,support,info
