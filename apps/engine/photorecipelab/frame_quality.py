"""Native-pixel, bounded-region technical ranking; no aesthetic/eye model.

Independent noise-corrected second-derivative focus measure. RGB derivatives
retain isoluminant detail. Thumbnails never determine focus or noise scores.
"""
from __future__ import annotations
import math
import cv2
import numpy as np

from .quality_fusion import _focus_noise_variance
from .task_control import checkpoint


def quality_rect(shape,region='center',bounds=(.25,.25,.75,.75)):
    if region not in ('center','full','custom'):raise ValueError('未知评分区域')
    h,w=shape[:2]
    if region=='center':bounds=(.25,.25,.75,.75)
    elif region=='full':bounds=(0,0,1,1)
    if (len(bounds)!=4 or not np.isfinite(bounds).all()
            or not 0<=bounds[0]<bounds[2]<=1 or not 0<=bounds[1]<bounds[3]<=1):
        raise ValueError('评分区域左/上边界必须小于右/下边界，并位于画面内')
    left,top,right,bottom=[round(v*n) for v,n in zip(bounds,(w,h,w,h))]
    if right-left<16 or bottom-top<16:raise ValueError('评分区域每边至少16像素')
    return left,top,right,bottom


def _native_detail(image,x,y,w,h):
    # Keep true neighbours for filters; do not mirror a sampled tile edge.
    ih,iw=image.shape[:2];left=max(0,x-8);top=max(0,y-8)
    patch=image[top:min(ih,y+h+8),left:min(iw,x+w+8)]
    core=image[y:y+h,x:x+w]
    noise=_focus_noise_variance(core)*255**2
    energy=np.zeros(patch.shape[:2],np.float32)
    d=np.float32([1,-2,1]);unit=np.float32([1])
    for channel in range(3):
        signal=cv2.GaussianBlur(patch[...,channel].astype(np.float32),(5,5),.55)
        dx=cv2.sepFilter2D(signal,-1,d,unit);dy=cv2.sepFilter2D(signal,-1,unit,d)
        energy += (dx*dx+dy*dy)/3
    energy=cv2.GaussianBlur(energy,(0,0),1.5)[y-top:y-top+h,x-left:x-left+w]
    gaussian=cv2.getGaussianKernel(5,.55).ravel()
    gain=2*np.sum(np.convolve(gaussian,d)**2)*np.sum(gaussian**2)
    np.maximum(energy-2*gain*float(noise.mean()),0,out=energy)
    gray=cv2.cvtColor(core,cv2.COLOR_BGR2GRAY)
    return float(energy.mean()),float(np.sqrt(noise.mean())),float(gray.mean()),float(((gray<4)|(gray>251)).mean())


def evaluate_frame(image:np.ndarray, *, region='center',bounds=(.25,.25,.75,.75),heatmap_edge=0):
    if image.dtype!=np.uint8 or image.ndim!=3 or image.shape[2]!=3:
        raise ValueError('帧评估仅支持 8-bit BGR')
    h,w=image.shape[:2]
    if min(h,w)<40:raise ValueError('图片过小，无法评估清晰度')
    x0,y0,x1,y1=quality_rect(image.shape,region,bounds)
    # At most 8x8 native 128px patches (~1 MP), even for 24/45MP inputs.
    nx=min(8,max(1,(x1-x0)//16));ny=min(8,max(1,(y1-y0)//16))
    samples=[]
    for iy in range(ny):
        for ix in range(nx):
            checkpoint('评估原像素局部细节与噪声')
            left=x0+ix*(x1-x0)//nx;right=x0+(ix+1)*(x1-x0)//nx
            top=y0+iy*(y1-y0)//ny;bottom=y0+(iy+1)*(y1-y0)//ny
            pw=min(128,right-left);ph=min(128,bottom-top)
            x=(left+right-pw)//2;y=(top+bottom-ph)//2
            detail,noise,luma,clipping=_native_detail(image,x,y,pw,ph)
            samples.append({'rect':[x,y,pw,ph],'detail':detail,'noise_sigma_rgb_codes':noise,
                            'luma':luma,'clipped':clipping})
    detail=sorted((s['detail'] for s in samples),reverse=True)
    q=float(np.mean(detail[:max(1,math.ceil(len(detail)*.25))]))
    noise=float(np.median([s['noise_sigma_rgb_codes'] for s in samples]))
    luma=float(np.mean([s['luma'] for s in samples]));clipping=float(np.mean([s['clipped'] for s in samples]))
    exposure_factor=float(np.clip(1-max(0,abs(luma-125)-65)/110,.3,1))
    score=math.log1p(q)*exposure_factor/(1+(noise/16)**2)*(1-.75*clipping)
    flags=[]
    if clipping>.22:flags.append('高比例曝光裁切')
    if noise>6:flags.append('平坦区域疑似噪声较高')
    if luma<38 or luma>222:flags.append('整体亮度偏离正常范围')
    if q<.01:flags.append('所选区域缺少可靠细节')
    if not flags:flags.append('未发现明显技术异常')
    scale=min(1,heatmap_edge/max(h,w)) if heatmap_edge else 1
    heat=np.zeros((max(1,round(h*scale)),max(1,round(w*scale))),np.uint8)
    denominator=max(1e-6,math.log1p(max(detail)))
    for s in samples:
        x,y,pw,ph=s['rect'];left=round(x*scale);right=round((x+pw)*scale)
        top=round(y*scale);bottom=round((y+ph)*scale)
        heat[top:bottom,left:right]=round(255*math.log1p(s['detail'])/denominator)
    return {'score':round(score,6),'sharpness':round(q,6),'noise_proxy':round(noise,4),
        'mean_luminance':round(luma,3),'clipped_fraction':round(clipping,5),'region':region,'flags':flags,
        'analysis_size':[w,h],'assessment_rect':[x0,y0,x1,y1],
        'sampled_fraction_of_region':sum(s['rect'][2]*s['rect'][3] for s in samples)/((x1-x0)*(y1-y0)),
        'samples':samples,'model':'native-RGB-noise-corrected-second-derivative-v1',
        'sharpness_units':'mean positive RGB derivative energy after 2x estimated white-noise response, code^2',
        'noise_units':'median native patch RMS RGB mixed-derivative MAD sigma, display code proxy',
        'limit':'bounded native patches can miss small detail between samples; texture/correlated noise can bias noise estimates; use subject ROI and inspect originals'},heat


def rank_frames(images, *, region='center',bounds=(.25,.25,.75,.75)):
    if not images:raise ValueError('没有帧可评估')
    records=[];heatmaps=[]
    for im in images:
        quality,heat=evaluate_frame(im,region=region,bounds=bounds)
        records.append(quality);heatmaps.append(heat)
    ranks=sorted(range(len(images)),key=lambda i:(-records[i]['score'],i))
    return ranks,records,heatmaps
