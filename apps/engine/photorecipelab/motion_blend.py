"""Shared linear-light trail accumulation for detection and reviewed layers."""
import numpy as np

from .scene_core import srgb_to_linear, linear_to_srgb
from .task_control import checkpoint


class MotionBlend:
    def __init__(self, background, opacity, colour_space):
        self.background=background;self.opacity=opacity;self.colour_space=colour_space
        h,w=background.shape[:2]
        self.accum=np.zeros((h,w,3),np.float32)
        self.total=np.zeros((h,w),np.float32)
        self.lut=(srgb_to_linear(np.arange(256,dtype=np.uint8)) if colour_space=='linear'
                  else np.arange(256,dtype=np.float32))

    def add(self, pixels, mask, rect, weight):
        x0,y0,x1,y1=rect
        for row in range(0,y1-y0,128):
            checkpoint('累积已确认运动像素')
            local=slice(row,min(row+128,y1-y0))
            block=(slice(y0+row,min(y0+row+128,y1)),slice(x0,x1))
            alpha=(mask[local]>0).astype(np.float32)*weight
            self.accum[block]+=self.lut[pixels[local]]*alpha[...,None]
            self.total[block]+=alpha

    def finish(self):
        out=np.empty_like(self.background)
        for y in range(0,out.shape[0],128):
            checkpoint('混合运动轨迹')
            block=slice(y,min(out.shape[0],y+128))
            fraction=np.minimum(self.opacity*self.total[block],self.opacity)[...,None]
            front=self.accum[block]/np.maximum(self.total[block,...,None],1e-6)
            mixed=self.lut[self.background[block]]*(1-fraction)+front*fraction
            if self.colour_space=='linear':mixed=linear_to_srgb(mixed)
            out[block]=np.uint8(np.clip(mixed+.5,0,255))
        return out,np.uint8(self.total>0)*255
