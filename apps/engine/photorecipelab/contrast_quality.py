"""Noise-aware base-layer CLAHE with linear-RGB chromaticity preservation.

8-bit display input; one scalar CIE L* histogram map, no quantized Lab colour
roundtrip. Common linear RGB gain is capped by the brightest source channel.
"""
from __future__ import annotations

import math
import cv2
import numpy as np

from .task_control import checkpoint

_CODES=np.arange(256,dtype=np.float32)/255
_LINEAR=np.where(_CODES<=.04045,_CODES/12.92,((_CODES+.055)/1.055)**2.4)
_LUMA=np.float32([.0722,.7152,.2126])
# Sum of the three absolute uint8 channel differences, mapped exactly to the
# existing rounded mean-RGB-times-four diagnostic (0..765 possible sums).
_IMPACT=np.uint8(np.minimum(np.arange(766,dtype=np.float64)*(4/3)+.5,255))


def _constant_colour(image,rows):
    first=image[0,0]
    # Ordinary photographs stop after the first stripe; constant fields retain
    # an exact bounded-memory scan without channel-axis min/max reductions.
    for y in range(0,image.shape[0],rows):
        checkpoint('检查原像素纯色旁路')
        if np.any(image[y:y+rows]!=first):return False
    return True


def _gain_tables(mix,protect,sigma):
    """Evaluate the existing pixel equations for their finite input domains.

    L* is uint8 and mapped-base is an integer in [-255,255]. Nothing is
    quantized, interpolated, sampled or shared across parameter changes here.
    """
    lightness=np.arange(256,dtype=np.float32)
    shadow=np.clip(lightness/48,0,1);high=np.clip((255-lightness)/25,0,1)
    noise_weight=1-protect*sigma/(sigma+3)
    weight=mix*(1-protect*(1-shadow))*noise_weight*high
    difference=np.arange(-255,256,dtype=np.float32)
    target=_inverse_lightness(np.clip(lightness[:,None]+difference[None,:]*weight[:,None],0,255))
    original=_inverse_lightness(lightness)
    gain=np.divide(target,original[:,None],out=np.ones_like(target),where=original[:,None]>1e-12)
    return weight,gain


def _box(image,radius):
    return cv2.boxFilter(image,-1,(2*radius+1,2*radius+1),normalize=True,borderType=cv2.BORDER_REFLECT_101)


def _lightness(y):
    return np.where(y>216/24389,116*np.cbrt(y)-16,(24389/27)*y)*(255/100)


def _inverse_lightness(lightness):
    value=lightness*(100/255)
    return np.where(value>8,((value+16)/116)**3,value/(24389/27))


def _base_stripe(lightness,sigma,radius):
    value=lightness.astype(np.float32)
    mean=_box(value,radius);variance=np.maximum(_box(value*value,radius)-mean*mean,0)
    # Self-guided edge-preserving smoothing: coefficients averaged once more.
    coefficient=variance/(variance+max(1.,4*sigma*sigma))
    base=_box(coefficient,radius)*value+_box(mean*(1-coefficient),radius)
    return base,variance


def enhance_contrast(image,*,clip=2.,grid=8,mix=.75,shadow_protect=.6,stripe_rows=128,return_gate=False):
    from .tonal_quality import _bgr8
    from .restoration_quality import _noise_sigma
    _bgr8(image)
    def bounded(v,a,b):
        return isinstance(v,(int,float,np.integer,np.floating)) and not isinstance(v,(bool,np.bool_)) and math.isfinite(v) and a<=v<=b
    if (not bounded(clip,1,5) or type(grid) is not int or not 4<=grid<=16
            or not bounded(mix,0,1) or not bounded(shadow_protect,0,1)
            or type(stripe_rows) is not int or stripe_rows<1):
        raise ValueError('局部对比度参数越界或类型无效')
    # Accepted NumPy numeric scalars use the same float32 working equations as
    # JSON/Python numbers; float64 promotion would mismatch OpenCV operands.
    mix=float(mix);shadow_protect=float(shadow_protect)
    h,w=image.shape[:2];result=image.copy();impact=np.zeros((h,w),np.uint8);gate=np.zeros_like(impact)
    report={'algorithm':'guided-base-Lstar-CLAHE-linear-RGB-gain','clip_limit':float(clip),
        'tile_grid':grid,'mix':float(mix),'shadow_protect':float(shadow_protect),
        'working_space':'8-bit display sRGB interpreted as D65 linear RGB; CIE L* scalar mapping',
        'colour':'common linear RGB gain, capped by brightest channel; no Lab RGB roundtrip',
        'resampling':'none','stripe_rows':stripe_rows,
        'limitations':['Not RAW denoising or scene-linear HDR','MAD can confuse texture or correlated noise',
            'Gamut cap limits brightening saturated colours; brightness/contrast may remain uneven',
            'CLAHE may shift broad tones; inspect natural gradients and boundaries']}
    if mix==0 or _constant_colour(image,stripe_rows):
        report.update(applied=False,bypass='zero mix' if mix==0 else 'spatially constant input; no contrast structure',
            noise_sigma_lightness_codes=None,changed_pixel_fraction=0.)
        output=(result,impact,report)
        return (*output,gate) if return_gate else output
    lightness=np.empty((h,w),np.uint8)
    for y in range(0,h,stripe_rows):
        checkpoint('建立线性亮度与单通道L*')
        linear=cv2.LUT(image[y:y+stripe_rows],_LINEAR)
        lum=linear[:,:,0]*_LUMA[0]+linear[:,:,1]*_LUMA[1]+linear[:,:,2]*_LUMA[2]
        lightness[y:y+stripe_rows]=np.uint8(np.clip(_lightness(lum)+.5,0,255))
    sigma=_noise_sigma(lightness)*255 if min(h,w)>=5 else 0.
    radius=8;halo=2*radius
    base=np.empty_like(lightness)
    for y in range(0,h,stripe_rows):
        checkpoint('保边平滑CLAHE基础亮度')
        end=min(h,y+stripe_rows);a=max(0,y-halo);b=min(h,end+halo)
        smoothed,_=_base_stripe(lightness[a:b],sigma,radius)
        base[y:end]=np.uint8(np.clip(smoothed[y-a:end-a]+.5,0,255))
    checkpoint('计算全局一致的局部直方图映射')
    mapped=cv2.createCLAHE(clipLimit=float(clip),tileGridSize=(grid,grid)).apply(base)
    weight_table,gain_table=_gain_tables(mix,shadow_protect,sigma)
    gate_table=np.uint8(np.clip(weight_table*255+.5,0,255))
    changed=0;limited=0;total_gate=0.
    for y in range(0,h,stripe_rows):
        checkpoint(f'应用保色局部对比 {min(h,y+stripe_rows)}/{h}')
        end=min(h,y+stripe_rows)
        l=lightness[y:end]
        weight=weight_table[l]
        difference=mapped[y:end].astype(np.int16)-base[y:end]
        gain=gain_table[l,difference+255]
        linear=cv2.LUT(image[y:end],_LINEAR)
        maximum=np.maximum(np.maximum(linear[:,:,0],linear[:,:,1]),linear[:,:,2])
        cap=np.divide(1.,maximum,out=np.full_like(maximum,1e6),where=maximum>0)
        limited+=int(np.count_nonzero(gain>cap));gain=np.minimum(gain,cap)
        rgb=cv2.multiply(linear,cv2.merge([gain,gain,gain]))
        code=np.where(rgb<=.0031308,rgb*12.92,1.055*np.power(rgb,1/2.4)-.055)
        output=np.uint8(np.clip(code*255+.5,0,255))
        # No applicable gain means no colour conversion noise.
        unchanged=np.uint8((difference==0)|(weight==0))*255
        cv2.copyTo(image[y:end],unchanged,output)
        difference=cv2.absdiff(output,image[y:end])
        changed+=int(np.count_nonzero((difference[:,:,0]!=0)|(difference[:,:,1]!=0)|(difference[:,:,2]!=0)))
        result[y:end]=output
        summed=difference[:,:,0].astype(np.int16)+difference[:,:,1]+difference[:,:,2]
        impact[y:end]=_IMPACT[summed]
        gate[y:end]=gate_table[l];total_gate+=float(np.sum(weight,dtype=np.float64))
    report.update(applied=bool(changed),noise_sigma_lightness_codes=sigma,changed_pixel_fraction=changed/(h*w),
        gamut_limited_fraction=limited/(h*w),mean_processing_weight=total_gate/(h*w),
        base_filter={'method':'self-guided box filter','radius':radius,'epsilon':max(1.,4*sigma*sigma),'halo':halo},
        change_map='mean absolute RGB code difference x4; not denoising or noise variance',
        noise_attenuation=1-shadow_protect*sigma/(sigma+3),
        processing_gate='requested mix times tonal and global noise attenuation; not confidence',
        gain_evaluation='per-call exact L*8 x signed-CLAHE-difference table (256 x 511 float32)')
    output=(result,impact,report)
    return (*output,gate) if return_gate else output
