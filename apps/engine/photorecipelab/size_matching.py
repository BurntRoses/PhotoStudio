"""Shared, bounded size matching for in-memory and sequential 8-bit workflows."""
import cv2
import numpy as np


def crop_rect(shape, size):
    h,w=shape[:2];rw,rh=size
    if w/h > rw/rh:
        cw=min(w,max(1,int(round(h*rw/rh))))
        return [(w-cw)//2,0,cw,h]
    ch=min(h,max(1,int(round(w*rh/rw))))
    return [0,(h-ch)//2,w,ch]


def size_plan(shapes, *, enabled=True):
    shapes=[tuple(s[:2]) for s in shapes]
    if not shapes:raise ValueError('没有可匹配的照片')
    h,w=min(shapes,key=lambda s:s[0]*s[1])
    if len(set(shapes))==1:return (w,h),{'size_matched':False,'upsampled':False}
    if not enabled:raise ValueError('照片尺寸不一致，请开启尺寸匹配')
    ratios=[s[1]/s[0] for s in shapes]
    if any(abs(r/float(np.median(ratios))-1)>.04 for r in ratios):
        raise ValueError('照片长宽比差异超过 4%，不能可靠匹配；请先统一视角和裁切')
    rects=[crop_rect(s,(w,h)) for s in shapes]
    factor=min(1.,*(min(r[2]/w,r[3]/h) for r in rects))
    w,h=max(1,int(w*factor)),max(1,int(h*factor))
    return (w,h),{'size_matched':True,'size_rect':[w,h],
                 'source_crop_rects':[crop_rect(s,(w,h)) for s in shapes],'upsampled':False}


def match_frame(image, size):
    if image.shape[:2]==(size[1],size[0]):return image
    x,y,w,h=crop_rect(image.shape,size)
    if w<size[0] or h<size[1]:raise ValueError('尺寸匹配不能放大较小原片，请按公共尺寸重新准备')
    return cv2.resize(image[y:y+h,x:x+w],size,interpolation=cv2.INTER_AREA)
