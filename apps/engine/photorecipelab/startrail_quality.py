"""Camera-fixed linear source selection and separate, colour-linked display."""
import json
import math
from pathlib import Path
import cv2
import numpy as np
from .editing import LUMA,linear_to_srgb,srgb_profile
from .task_control import checkpoint


def capture_timing(paths):
    """Read capture starts/exposures when present; never infer missing gaps."""
    from datetime import datetime
    from PIL import Image
    import tifffile
    frames=[];starts=[]
    for path in paths:
        checkpoint('检查星轨拍摄间隔')
        tags={}
        try:
            if path.suffix.lower() in {'.fits','.fit','.fts'}:
                from astropy.io import fits
                header=fits.getheader(path)
                tags={'ISOStart':header.get('DATE-OBS'),'ExposureTime':header.get('EXPTIME',header.get('EXPOSURE'))}
            elif path.suffix.lower() in {'.dng','.tif','.tiff','.nef','.arw'}:
                with tifffile.TiffFile(path) as t:
                    page=t.pages[0];tags=page.tags['ExifTag'].value if 'ExifTag' in page.tags else {}
            else:
                with Image.open(path) as image:
                    exif=image.getexif();e=exif.get_ifd(34665) if exif.get(34665) else exif
                    tags={name:e.get(key) for key,name in [(36867,'DateTimeOriginal'),(37521,'SubsecTimeOriginal'),
                        (36881,'OffsetTimeOriginal'),(33434,'ExposureTime')]}
        except (OSError,ValueError,KeyError):pass
        stamp=tags.get('DateTimeOriginal');start=None;exposure=None
        try:
            text=tags.get('ISOStart')
            if text:text=str(text).replace('Z','+00:00')
            else:
                text=datetime.strptime(str(stamp),'%Y:%m:%d %H:%M:%S').isoformat()
                sub=str(tags.get('SubsecTimeOriginal','')).strip()
                if sub.isdecimal():text+='.'+sub[:6]
                offset=tags.get('OffsetTimeOriginal')
                if offset:text+=str(offset)
            start=datetime.fromisoformat(text)
        except ValueError:pass
        try:
            value=tags.get('ExposureTime');exposure=float(value[0]/value[1]) if isinstance(value,tuple) else float(value)
            if not math.isfinite(exposure) or exposure<=0:exposure=None
        except (ValueError,TypeError,ZeroDivisionError):pass
        starts.append(start);frames.append({'capture_start':start.isoformat() if start else None,'exposure_seconds':exposure})
    gaps=[]
    for i in range(len(frames)-1):
        interval=None;gap=None
        if starts[i] and starts[i+1]:
            try:interval=(starts[i+1]-starts[i]).total_seconds()
            except TypeError:pass
        if interval is not None and interval>0 and frames[i]['exposure_seconds'] is not None:
            gap=max(0.,interval-frames[i]['exposure_seconds']);gaps.append(gap)
        frames[i].update(next_start_interval_seconds=interval,estimated_unexposed_gap_seconds=gap)
    return {'frames':frames,'known_gap_pairs':len(gaps),'maximum_known_gap_seconds':max(gaps) if gaps else None,
        'interpretation':'metadata estimates only; missing timestamps/exposure remain unknown; no trail gap reconstruction'}


def measure(rgb,region=(0.,0.,1.,1.)):
    left,top,right,bottom=region;h,w=rgb.shape[:2]
    if not 0<=left<right<=1 or not 0<=top<bottom<=1:raise ValueError('星轨测光区域边界无效')
    x,y,x2,y2=int(w*left),int(h*top),int(w*right),int(h*bottom)
    if min(x2-x,y2-y)<min(8,h,w):raise ValueError('星轨测光区域每边至少8像素')
    sample=rgb[y:y2,x:x2];scale=min(1,480/max(sample.shape[:2]))
    if scale<1:sample=cv2.resize(sample,(max(1,round(sample.shape[1]*scale)),max(1,round(sample.shape[0]*scale))),interpolation=cv2.INTER_AREA)
    lum=sample@LUMA;good=(lum>1e-8)&(sample.max(axis=2)<.999)
    reliable=int(good.sum())>=max(1,math.ceil(good.size*.04))
    selected=lum[good] if reliable else lum.ravel();median=float(np.median(selected))
    return {'median':median,'log2_luminance':float(np.log2(max(1e-8,median))),
        'reliable':reliable,'usable_fraction':float(good.mean()),'rect':[x,y,x2-x,y2-y],
        'clipped_fraction':float(np.mean(sample.max(axis=2)>=.999)),
        'background_rgb_30':np.quantile(sample,.3,axis=(0,1)).astype(float).tolist()}


def corrections(measurements,max_ev=.3):
    ev=np.array([m['log2_luminance'] for m in measurements]);valid=np.array([m['reliable'] for m in measurements])
    # Replicate endpoints: a monotonic twilight ramp is not a boundary flash.
    padded=np.pad(ev,2,mode='edge');reliable=np.pad(valid,2,mode='edge');result=[]
    for i,m in enumerate(measurements):
        window=padded[i:i+5][reliable[i:i+5]]
        target=float(np.median(window)) if window.size else ev[i]
        result.append(float(np.clip(target-ev[i],-max_ev,max_ev)) if m['reliable'] else 0.)
    return result


def combine(paths,reader,edge,parameters,*,reference=None,stripe_rows=128):
    if not 2<=len(paths)<=65536:raise ValueError('星轨需要2–65536帧固定机位照片')
    if type(stripe_rows) is not int or stripe_rows<1:raise ValueError('星轨条带高度无效')
    mode=parameters.get('startrail_pixel_mode','luminance')
    if mode not in {'luminance','channel'}:raise ValueError('星轨亮值选择方式无效')
    region=tuple(parameters.get('trail_meter_'+k,d) for k,d in [('left',0.),('top',0.),('right',1.),('bottom',1.)])
    encoding=parameters.get('trail_tiff_encoding','srgb');limited=parameters.get('trail_exposure','off')=='limited'
    diagnostics=[]
    if limited:
        for i,path in enumerate(paths):
            checkpoint(f'星轨稳定区域测光 {i+1}/{len(paths)}')
            rgb,meta=reader(path,edge,encoding);m=measure(rgb,region)
            diagnostics.append({**m,'file':path.name,'source':meta});del rgb
    ev=corrections(diagnostics,parameters.get('trail_max_ev',.3)) if limited else [0.]*len(paths)
    result=None;best=None;indices=None;shape=None;first_background=None
    for i,path in enumerate(paths):
        checkpoint(f'线性星轨 {i+1}/{len(paths)}')
        rgb,meta=reader(path,edge,encoding)
        if rgb.dtype!=np.float32 or rgb.ndim!=3 or rgb.shape[2]!=3:raise ValueError('星轨需要float32线性RGB工作像素')
        if shape is None:shape=rgb.shape
        if rgb.shape!=shape:raise ValueError(f'{path.name}：星轨需要固定构图与相同工作尺寸')
        if not limited:diagnostics.append({**measure(rgb,region),'file':path.name,'source':meta})
        gain=np.float32(2**ev[i]);background=np.float32(diagnostics[i]['background_rgb_30'])*gain
        if first_background is None:first_background=background
        subtract=np.maximum(background-first_background,0)*parameters.get('trail_background',0)
        for y in range(0,shape[0],stripe_rows):
            checkpoint(f'线性星轨处理 {i+1}/{len(paths)} · {min(y+stripe_rows,shape[0])}/{shape[0]}')
            row=rgb[y:y+stripe_rows];row*=gain
            if np.any(subtract):row-=subtract;np.maximum(row,0,out=row)
            if not np.isfinite(row).all():raise ValueError('星轨线性运算超出有限数值范围')
        if i==0:
            if reference is not None:reference(rgb)
            result=rgb
            indices=np.zeros(shape if mode=='channel' else shape[:2],np.uint16)
            best=np.empty(shape[:2],np.float32) if mode=='luminance' else None
        for y in range(0,shape[0],stripe_rows):
            checkpoint('更新星轨来源像素')
            row=rgb[y:y+stripe_rows];out=result[y:y+stripe_rows]
            if mode=='channel':
                if i:changed=row>out;np.maximum(out,row,out=out);indices[y:y+stripe_rows][changed]=i
            else:
                lum=row[:,:,0]*LUMA[0]+row[:,:,1]*LUMA[1]+row[:,:,2]*LUMA[2]
                if i==0:best[y:y+stripe_rows]=lum
                else:
                    changed=lum>best[y:y+stripe_rows]
                    cv2.copyTo(row,np.uint8(changed)*255,out);np.maximum(best[y:y+stripe_rows],lum,out=best[y:y+stripe_rows])
                    indices[y:y+stripe_rows][changed]=i
        diagnostics[i]['correction_ev']=ev[i]
        diagnostics[i]['subtracted_background_rgb']=subtract.astype(float).tolist()
        del rgb
    report={'pipeline':'startrail-linear-v2','frames':diagnostics,'registration':'fixed-camera','order':[p.name for p in paths],
        'pixel_mode':mode,'exposure_policy':parameters.get('trail_exposure','off'),'background_control':parameters.get('trail_background',0),
        'source_index':'uint16, zero-based input order; one plane for luminance, RGB planes for channel mode; not confidence',
        'source':diagnostics[0]['source'],'decode_passes':2 if limited else 1,'stripe_rows':stripe_rows,
        'capture_timing':capture_timing(paths),
        'memory_policy':'one linear result, one decoded frame, optional luminance, uint16 source indices, stripe scratch',
        'limitations':['No stellar alignment or gap invention; capture timing determines continuity',
            'Channel mode can combine colours from different frames','Background subtraction may remove faint signal; not calibration',
            'Region statistics cannot identify exposure changes separately from real lighting; thermal pixels are not automatically removed']}
    return result,indices,report


def display_planes(rgb,strength=.7,*,sixteen=True,stripe_rows=128):
    strength=float(strength)
    if not math.isfinite(strength) or not 0<=strength<=1:raise ValueError('星轨高光柔肩必须在0–1内')
    h,w=rgb.shape[:2];eight=np.empty((h,w,3),np.uint8);high=np.empty((h,w,3),np.uint16) if sixteen else None
    gate=np.empty((h,w),np.uint8);headroom=.25*strength;knee=1-headroom;over=0;shouldered=0;negative=0;maximum=0.
    for y in range(0,h,stripe_rows):
        checkpoint('编码星轨显示副本；保留线性FITS')
        source=rgb[y:y+stripe_rows];negative+=int(np.count_nonzero(np.any(source<0,axis=2)));row=np.maximum(source,0)
        peak=np.maximum(np.maximum(row[:,:,0],row[:,:,1]),row[:,:,2]);maximum=max(maximum,float(peak.max()))
        over+=int(np.count_nonzero(peak>1));shouldered+=int(np.count_nonzero(peak>knee))
        if headroom:
            delta=np.maximum(peak-knee,0);mapped=np.where(peak>knee,knee+headroom*delta/(headroom+delta),peak)
        else:mapped=np.minimum(peak,1)
        gain=np.divide(mapped,peak,out=np.ones_like(peak),where=peak>0)
        encoded=linear_to_srgb(cv2.multiply(row,cv2.merge([gain,gain,gain])))
        eight[y:y+stripe_rows]=np.uint8(np.clip(encoded*255+.5,0,255))
        if sixteen:high[y:y+stripe_rows]=np.uint16(np.clip(encoded*65535+.5,0,65535))
        gate[y:y+stripe_rows]=np.uint8(np.clip(gain*255+.5,0,255))
    return eight,high,gate,{'type':'maximum-channel-linked-rational-shoulder','strength':strength,'knee':knee,
        'maximum_input_channel':maximum,'overrange_fraction':over/(h*w),'shouldered_fraction':shouldered/(h*w),
        'negative_display_clipped_fraction':negative/(h*w),'linear_FITS_tonemapped':False,
        'gain_map':'common display-only RGB gain x255; not confidence','zero_strength':'common gamut cap, no soft shoulder'}


def save(rgb,indices,dest,report,*,strength=.7,stage='render'):
    from astropy.io import fits
    from PIL import Image
    import tifffile
    from .operations import _write
    dest=Path(dest);dest.mkdir(parents=True,exist_ok=True)
    prefix='startrail_candidate' if stage=='preview' else 'startrail'
    checkpoint('保存未经显示映射的星轨FITS')
    fits.writeto(dest/(prefix+'.fits'),np.moveaxis(rgb,-1,0),header=fits.Header({'ORIGIN':'PhotoStudio','PRLPIPE':'startrail-linear-v2',
        'COLORSPC':report.get('source',{}).get('working_space','linear-sRGB')}),overwrite=True)
    eight,high,gate,display=display_planes(rgb,strength)
    Image.fromarray(eight).save(dest/(prefix+'.png'),icc_profile=srgb_profile())
    tifffile.imwrite(dest/(prefix+'.tiff'),high,photometric='rgb',iccprofile=srgb_profile(),metadata=None)
    _write(dest/'startrail_highlight_gain.png',gate)
    tifffile.imwrite(dest/'startrail_source_indices.tiff',indices,photometric='rgb' if indices.ndim==3 else 'minisblack',metadata=None)
    report.update(phase=stage,working_bit_depth=32,linear_output=prefix+'.fits',display_stretch=display,
        output_size=list(rgb.shape[1::-1]),display_encoding='sRGB D65 ICC, PNG8 and TIFF16; one common linear RGB gain')
    (dest/'startrail_report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    return {'outputs':[prefix+'.png',prefix+'.tiff',prefix+'.fits','startrail_report.json','startrail_highlight_gain.png','startrail_source_indices.tiff'],
        'precision':{'working_bit_depth':32,'linear_output_bit_depth':32,'display_output_bit_depth':16},
        'detail':'线性星轨FITS保留原始选择值；PNG/TIFF使用共同RGB显示柔肩，附精确来源索引'}
