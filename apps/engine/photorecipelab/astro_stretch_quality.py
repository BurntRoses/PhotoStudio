"""Monotone luminance asinh and nonnegative-slope Hermite highlight shoulder."""
from __future__ import annotations
import numpy as np
from .task_control import checkpoint

LUMA=np.array([.2126,.7152,.0722],np.float64)


def tone_curve(values,strength,black_point,highlight_protect):
    """Asinh below .7, convex blend with a monotone cubic shoulder above it.

    Cubic derivative Bernstein controls d0,3*secant-d0-d1,d1 are nonnegative.
    This suffices for monotonicity; it does not promise absolute photometry.
    """
    values=np.asarray(values,np.float64);denom=np.arcsinh(strength*(1-black_point))
    mapped=np.asarray(np.arcsinh(np.maximum(0,values-black_point)*strength)/denom)
    start=.7;span=1-start
    f0=np.arcsinh((start-black_point)*strength)/denom
    d0=strength/(np.sqrt(1+((start-black_point)*strength)**2)*denom)
    secant=(1-f0)/span;d1=min(1.,max(0.,3*secant-d0))
    selected=values>start
    if highlight_protect and np.any(selected):
        highlights=values[selected];t=np.clip((highlights-start)/span,0,1)
        # Bezier controls avoid subtractive polynomial evaluation; only
        # evaluate the high-tone subset, often tiny in astronomical images.
        shoulder=(1-t)**3*f0+3*(1-t)**2*t*(f0+span*d0/3)+3*(1-t)*t*t*(1-span*d1/3)+t**3
        shoulder=np.where(highlights>1,1+(highlights-1)*d1,shoulder)
        mapped[selected]=(1-highlight_protect)*mapped[selected]+highlight_protect*shoulder
    return mapped,{'start':start,'value_at_start':float(f0),'start_slope':float(d0),'end_slope':float(d1),
        'derivative_bernstein_controls':[float(d0),float(3*secant-d0-d1),float(d1)],
        'model':'convex blend of asinh and monotone cubic Bezier shoulder'}


def stretch_linear(rgb,*,strength=8.,black_point=0.,highlight_protect=.7,normalization='off'):
    if not isinstance(rgb,np.ndarray) or rgb.ndim!=3 or rgb.shape[2]!=3 or not np.issubdtype(rgb.dtype,np.floating):
        raise ValueError('线性拉伸需要有效的浮点 RGB 数据')
    if not 1<=strength<=40 or not 0<=black_point<=.2 or not 0<=highlight_protect<=1:raise ValueError('天文拉伸参数越界')
    if normalization not in {'off','percentile'}:raise ValueError('天文归一化方式无效')
    h,w=rgb.shape[:2]
    if not h or not w:raise ValueError('线性拉伸图像为空')
    endpoints={'mode':normalization,'applied':False};raw_luma=np.empty((h,w),np.float32) if normalization=='percentile' else None
    negatives=0
    for y in range(0,h,128):
        checkpoint('检查天文线性输入和显示范围');part=rgb[y:y+128]
        if not np.isfinite(part).all():raise ValueError('线性拉伸需要有效的浮点 RGB 数据')
        negatives+=int(np.count_nonzero(part<0))
        if raw_luma is not None:raw_luma[y:y+128]=np.maximum(part,0).astype(np.float64)@LUMA
    low=0.;scale=1.
    if raw_luma is not None:
        low,high=np.quantile(raw_luma,[.001,.9998]);span=float(high-low)
        endpoints.update(black=float(low),white=float(high),quantiles=[.001,.9998],estimator='exact full working-luminance quantiles')
        if span>1e-6:
            scale=span;endpoints.update(applied=True,below_black_fraction=float(np.count_nonzero(raw_luma<low)/(h*w)))
        else:low=0.;endpoints['reason']='flat field; insufficient signal range'
        del raw_luma
    out=np.empty((h,w,3),np.float32);gain_map=np.empty((h,w),np.uint8)
    luma_sum=output_sum=0.;rescaled=0
    for y in range(0,h,128):
        checkpoint('按条带执行单调天文拉伸')
        source=np.maximum(rgb[y:y+128],0).astype(np.float64);original_luma=source@LUMA
        luma=np.maximum(original_luma-low,0)/scale
        mapped,shoulder=tone_curve(luma,strength,black_point,highlight_protect)
        # Collapse normalization and tonal gain; source is never transformed twice.
        gain=np.divide(mapped,original_luma,out=np.zeros_like(mapped),where=original_luma>0)
        brightest=source.max(axis=2)*gain;gamut=np.maximum(1,brightest)
        actual_gain=gain/gamut;result=source*actual_gain[...,None]
        out[y:y+128]=result
        gain_map[y:y+128]=np.uint8(np.clip(128+16*np.log2(np.maximum(actual_gain,2**-8))+.5,0,255))
        rescaled+=int(np.count_nonzero(brightest>1));luma_sum+=float(luma.sum());output_sum+=float((result@LUMA).sum())
    curve_x=np.linspace(0,1,257);curve_y,_=tone_curve(curve_x,strength,black_point,highlight_protect)
    report={'algorithm':'linear-float-luminance-coupled-asinh','strength':float(strength),'normalization':endpoints,
        'black_point':float(black_point),'highlight_protect':float(highlight_protect),'highlight_shoulder':shoulder,
        'input_mean_luminance':luma_sum/(h*w),'output_mean_luminance':output_sum/(h*w),
        'clipping_rescale_fraction':rescaled/(h*w),'negative_input_channel_fraction':negatives/(h*w*3),
        'memory_strategy':'128-row float64 computation, float32 output; exact normalization uses one full scalar array',
        'luminance_definition':'relative RGB dot [0.2126,0.7152,0.0722]; physical colour/photometry depends on source calibration, especially camera RGB FITS',
        'gain_map_semantics':'actual total common RGB gain including normalization and gamut; 128=1x,16 codes per log2 stop,clamped[-8,+7.9375]',
        'curve':{'input_luminance':curve_x.tolist(),'mapped_before_gamut':curve_y.tolist()},
        'limitations':'Display stretch only; shared gamut compression preserves ratios but may flatten saturated colour ramps; normalization/black point can erase faint signal; no calibration or recovery of saturated signal'}
    return out,gain_map,report
