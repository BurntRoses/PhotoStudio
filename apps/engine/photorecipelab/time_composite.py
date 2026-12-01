"""Two-source temporal plans with a partition of unity at every output pixel.

Plans operate in the prepared working image. Mixing uses display sRGB code
values or its approximate linear light; no motion compensation or inpainting.
"""
from __future__ import annotations
from collections import OrderedDict
import math

import numpy as np

from .scene_core import srgb_to_linear, linear_to_srgb, ease_weights
from .task_control import checkpoint


def plan_axis(length,n,*,kind,direction,feather=0.,easing='smooth'):
    if n<2 or n>65535 or length<1:raise ValueError('时域合成需要2–65535帧及非空图像')
    if kind not in {'timeslice','gradient_blend'} or direction not in {'horizontal','vertical'}:
        raise ValueError('时域合成模式或方向无效')
    if n>length:raise ValueError('时域切片数量超过可用像素数，请减少帧数或提高工作尺寸')
    if (not isinstance(feather,(int,float,np.integer,np.floating)) or isinstance(feather,(bool,np.bool_))
            or not math.isfinite(feather) or not 0<=feather<=.5 or easing not in {'linear','smooth'}):
        raise ValueError('时间切片方向或过渡比例无效')
    if kind=='timeslice':
        bounds=np.rint(np.arange(n+1,dtype=np.float64)*length/n).astype(int)
        widths=np.diff(bounds)
        low=np.searchsorted(bounds[1:-1],np.arange(length),side='right')
        high=low.copy();alpha=np.zeros(length,np.float32);radii=[]
        centres=np.arange(length,dtype=np.float64)+.5
        for k in range(n-1):
            # At most half of *each actual neighbour*, including rounded 1px
            # slices. The two bands can touch but never overlap three sources.
            radius=float(min(widths[k],widths[k+1])*feather);radii.append(radius)
            if radius:
                hit=(centres>bounds[k+1]-radius)&(centres<bounds[k+1]+radius)
                low[hit]=k;high[hit]=k+1
                alpha[hit]=(centres[hit]-(bounds[k+1]-radius))/(2*radius)
        metadata={'boundaries':bounds.tolist(),'seam_radii_pixels':radii,
            'feather_fraction':float(feather),'seam_feather_pixels':max(radii,default=0),
            'pixel_coordinates':'centres at x+0.5 / y+0.5; seams at integer boundaries'}
    else:
        t=np.linspace(0,n-1,length,dtype=np.float32)
        low=np.minimum(n-1,np.floor(t).astype(int));high=np.minimum(n-1,low+1)
        alpha=ease_weights(t-low,easing)
        metadata={'easing':easing,'position_rule':'equal spacing between first and last frame; not elapsed capture time'}
    axis=('x' if (kind=='timeslice' and direction=='vertical') or
                   (kind=='gradient_blend' and direction=='horizontal') else 'y')
    return {'version':1,'kind':kind,'axis':axis,'direction':direction,'frames':n,
        'lower':low.astype(np.uint16),'upper':high.astype(np.uint16),'alpha':alpha.astype(np.float32),**metadata}


def valid_masks(images, masks):
    """Full interpolation support only; photographic black is still observed."""
    masks = [None] * len(images) if masks is None else list(masks)
    if len(masks) != len(images):raise ValueError('时域有效掩膜数量与帧数不一致')
    for i, mask in enumerate(masks):
        if mask is None:continue
        if mask.dtype != np.uint8 or mask.shape != images[0].shape[:2]:
            raise ValueError('时域有效掩膜需要同尺寸uint8的0/255图像')
        complete = True
        for y in range(0, mask.shape[0], 128):
            checkpoint('检查时域几何有效区域')
            part = mask[y:y+128]
            if not np.all((part == 0) | (part == 255)):raise ValueError('时域有效掩膜仅允许0/255')
            complete &= bool(np.all(part == 255))
        if complete:masks[i] = None
    return masks


def masked_midtones(image, mask):
    if mask is None:
        from .sequence_quality import _midtones
        return _midtones(image)
    import cv2
    hist = np.zeros(256, np.int64)
    for y in range(0, image.shape[0], 128):
        checkpoint('测量有效时域曝光')
        gray = cv2.cvtColor(image[y:y+128], cv2.COLOR_BGR2GRAY)
        hist += np.bincount(gray[mask[y:y+128] == 255], minlength=256)
    count = int(hist.sum())
    if not count:return None
    trimmed = hist.copy();trimmed[:13] = 0;trimmed[243:] = 0
    if trimmed.sum() > count * .04:hist = trimmed
    count = int(hist.sum());cumulative = hist.cumsum()
    middle = np.searchsorted(cumulative, [(count-1)//2, count//2], side='right')
    return float(middle.mean())


def render_plan(images,plan,*,colour_space='linear',factors=None,stripe=64,
                masks=None,return_support=False):
    if colour_space not in {'linear','srgb'} or type(stripe) is not int or stripe<1:
        raise ValueError('混色空间或处理条带无效')
    h,w=images[0].shape[:2];n=len(images)
    # Callers normalize masks once, including before optional metering.
    masks = [None] * n if masks is None else masks
    masked = [i for i, mask in enumerate(masks) if mask is not None]
    support = np.zeros((h,w),np.uint8) if masked else None
    support_counts = [0,0,0]
    factors=[1.]*n if factors is None else factors
    out=np.empty((h,w,3),np.uint8)
    low,high,alpha=plan['lower'],plan['upper'],plan['alpha']
    changes=(low[1:]!=low[:-1])|(high[1:]!=high[:-1])
    edges=np.r_[0,np.flatnonzero(changes)+1,len(low)]
    for start,end in zip(edges[:-1],edges[1:]):
        i,j=int(low[start]),int(high[start]);a=images[i];b=images[j] if i!=j else a
        for y in range(0,h,stripe) if plan['axis']=='x' else range(start,end,stripe):
            checkpoint('合成时域片段与归一化权重')
            region=((slice(y,min(y+stripe,h)),slice(start,end)) if plan['axis']=='x' else
                    (slice(y,min(y+stripe,end)),slice(None)))
            weights=alpha[start:end][None,:,None] if plan['axis']=='x' else alpha[region[0]][:,None,None]
            am,bm=masks[i],masks[j]
            if support is not None:
                sa = (am[region] == 255) if am is not None else np.ones(out[region].shape[:2],bool)
                if i == j:count = sa.astype(np.uint8)
                else:
                    sb = (bm[region] == 255) if bm is not None else np.ones_like(sa)
                    count = ((weights[...,0] < 1) & sa).astype(np.uint8)
                    count += ((weights[...,0] > 0) & sb).astype(np.uint8)
                support[region] = count
                ones=int(np.count_nonzero(count==1));twos=int(np.count_nonzero(count==2))
                support_counts[0]+=count.size-ones-twos
                support_counts[1]+=ones;support_counts[2]+=twos
            if i==j and factors[i]==1:
                out[region]=a[region]
                if am is not None:out[region][~sa]=0
                continue
            first=np.clip(a[region].astype(np.float32)*factors[i],0,255)
            second=np.clip(b[region].astype(np.float32)*factors[j],0,255)
            if colour_space=='linear':first,second=srgb_to_linear(first),srgb_to_linear(second)
            if am is None and bm is None:
                mixed=first*(1-weights)+second*weights
            else:
                wa=(1-weights)*sa[...,None]
                wb=weights*(sa if i==j else sb)[...,None]
                total=wa+wb
                # Reuse these private stripe buffers; a division expression
                # otherwise retains several extra RGB float intermediates.
                first*=wa;second*=wb;first+=second
                np.maximum(total,np.finfo(np.float32).tiny,out=total)
                first/=total;mixed=first
            if colour_space=='linear':mixed=linear_to_srgb(mixed)
            out[region]=np.uint8(np.clip(mixed+.5,0,255))
    geometry = {} if support is None else {'geometry_support': {
        'masked_frames':masked,'unsupported_pixels':support_counts[0],
        'one_source_pixels':support_counts[1],
        'two_source_pixels':support_counts[2],
        'rule':'normalize nominal temporal weights over valid planned sources only',
        'unsupported_output':'zero with support=0; no borrowing from other times'}}
    return (out,support,geometry) if return_support else out


class PathFrames:
    """Sequential two-frame decode cache; common size is fixed before rendering."""
    def __init__(self,paths,reader,max_edge,size_match):
        from .size_matching import size_plan
        self.paths=paths;self.reader=reader;self.edge=max_edge;self.cache=OrderedDict()
        shapes=[]
        for i,path in enumerate(paths):
            checkpoint(f'检查时域素材 {i+1}/{len(paths)}')
            image=reader(path,max_edge);self._verify(image);shapes.append(image.shape)
        self.size,self.metadata=size_plan(shapes,enabled=size_match)

    @staticmethod
    def _verify(image):
        if image.dtype!=np.uint8 or image.ndim!=3 or image.shape[2]!=3 or min(image.shape[:2])<16:
            raise ValueError('时间序列需要宽高至少16px的8位BGR照片')

    def __len__(self):return len(self.paths)

    def __getitem__(self,index):
        if not 0<=index<len(self):raise IndexError(index)
        if index not in self.cache:
            from .size_matching import match_frame
            image=self.reader(self.paths[index],self.edge);self._verify(image)
            self.cache[index]=match_frame(image,self.size)
            while len(self.cache)>2:self.cache.popitem(last=False)
        self.cache.move_to_end(index)
        return self.cache[index]


def validate_frames(images):
    if len(images)<2:raise ValueError('时间序列至少需要两张同尺寸照片')
    if isinstance(images,PathFrames):return
    first=images[0].shape
    for image in images:
        PathFrames._verify(image)
        if image.shape!=first:raise ValueError('时间序列照片尺寸不一致')


def serializable_plan(plan):
    return {k:v.tolist() if isinstance(v,np.ndarray) else v for k,v in plan.items()}
