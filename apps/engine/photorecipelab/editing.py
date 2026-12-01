"""Versioned float32 photo development shared by previews and final exports."""
from __future__ import annotations

from functools import lru_cache
import io
import json
import math
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageCms, ImageOps
import tifffile

from .parameters import EDIT_PARAMETERS, get_edit_schema
from .task_control import checkpoint

VERSION = 'develop-linear-v1'
WORKING_DECODE_VERSION = 'working-float32-photometric-hdu-v2'
FITS = {'.fits', '.fit', '.fts'}
CHANNELS = ('luminance', 'rgb', 'red', 'green', 'blue')
LUMA = np.array([.2126, .7152, .0722], np.float32)


def error(message):
    from .operations import WorkflowError
    return WorkflowError(message)


def number(value, low, high, label):
    if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value) or not low <= value <= high:
        raise error(f'{label}需要 {low}–{high} 的数值')
    return float(value)


def adjustments(value):
    if not isinstance(value, dict) or set(value) - {s['key'] for s in EDIT_PARAMETERS}:
        raise error('影调参数包含未知字段')
    return {s['key']: number(value.get(s['key'], 0), s['min'], s['max'], s['label']) for s in EDIT_PARAMETERS}


def validate_recipe(recipe=None):
    recipe = {} if recipe is None else recipe
    if not isinstance(recipe, dict) or set(recipe) - {'version', 'adjustments', 'curves', 'masks', 'input_encoding', 'format'}:
        raise error('编辑记录格式无效')
    if len(json.dumps(recipe,ensure_ascii=False))>2_000_000:
        raise error('编辑记录超过 2 MB，请减少蒙版笔画或局部调整')
    if recipe.get('version', 1) != 1:
        raise error('编辑记录版本不受支持')
    encoding = recipe.get('input_encoding', 'srgb')
    if encoding not in {'srgb', 'linear'}:
        raise error('输入编码需要 sRGB 或线性 RGB')
    fmt = recipe.get('format', 'tiff')
    if fmt not in {'tiff', 'jpeg', 'png'}:
        raise error('输出格式需要 TIFF、JPEG 或 PNG')
    curves = recipe.get('curves', {})
    if not isinstance(curves, dict) or set(curves) - set(CHANNELS):
        raise error('曲线通道无效')
    clean = {}
    for key, points in curves.items():
        if not isinstance(points, list) or not 2 <= len(points) <= 24:
            raise error('每条曲线需要 2–24 个控制点')
        curve = []
        for p in points:
            if not isinstance(p, (list, tuple)) or len(p) != 2:
                raise error('曲线控制点需要横纵坐标')
            curve.append([number(p[0], 0, 1, '曲线横坐标'), number(p[1], 0, 1, '曲线纵坐标')])
        if any(b[0] - a[0] < .0001 for a, b in zip(curve, curve[1:])):
            raise error('曲线输入值需依次递增')
        clean[key] = curve
    masks = recipe.get('masks', [])
    if not isinstance(masks, list) or len(masks) > 24:
        raise error('最多支持 24 个局部调整')
    normalized = []
    for mask in masks:
        if not isinstance(mask, dict) or set(mask) - {'id','name','enabled','components','adjustments','opacity','invert','feather'}:
            raise error('局部调整格式无效')
        parts = mask.get('components', [])
        if not isinstance(parts, list) or not 1 <= len(parts) <= 64:
            raise error('每个蒙版需要 1–64 个选区')
        components = []
        for part in parts:
            if not isinstance(part, dict) or part.get('type') not in get_edit_schema()['mask_types']:
                raise error('蒙版选区类型无效')
            if set(part) - {'type','operation','start','end','center','color','radius','aspect','hardness','low','high','tolerance','strokes','reference'}:
                raise error('蒙版选区包含未知字段')
            if part['type']=='raster':
                from .mask_store import path as mask_path
                try:mask_path(part.get('reference'))
                except ValueError as exc:raise error(str(exc)) from exc
            op = part.get('operation', 'add')
            if op not in {'add','subtract','intersect'}:
                raise error('蒙版组合方式无效')
            p = dict(part, operation=op)
            for key in ('start','end','center','color'):
                if key in p:
                    count = 3 if key == 'color' else 2
                    if not isinstance(p[key], list) or len(p[key]) != count:
                        raise error('选区坐标格式无效')
                    p[key] = [number(v, 0, 1, '选区坐标') for v in p[key]]
            for key, default, low, high in [('radius',.25,.001,2),('aspect',1,.05,20),('hardness',.5,0,1),
                                            ('low',0,0,1),('high',1,0,1),('tolerance',.2,.001,2)]:
                if key in p:
                    p[key] = number(p[key],low,high,key)
            if p.get('low',0) > p.get('high',1):
                raise error('亮度范围起点需小于终点')
            strokes = p.get('strokes', [])
            if not isinstance(strokes, list) or len(strokes) > 512:
                raise error('笔刷笔画数量超出范围')
            if p['type'] == 'brush':
                if sum(len(s) for s in strokes if isinstance(s,list)) > 50_000:
                    raise error('笔刷控制点数量超出范围')
                for stroke in strokes:
                    if not isinstance(stroke,list) or not 1 <= len(stroke) <= 10_000:
                        raise error('笔刷路径无效')
                    for xy in stroke:
                        if not isinstance(xy,list) or len(xy) != 2:
                            raise error('笔刷坐标无效')
                        for v in xy: number(v,0,1,'笔刷坐标')
            components.append(p)
        normalized.append({'id': str(mask.get('id',''))[:80], 'name':str(mask.get('name','局部调整'))[:80],
            'enabled': mask.get('enabled',True) is not False, 'components':components,
            'adjustments':adjustments(mask.get('adjustments',{})),
            'opacity':number(mask.get('opacity',1),0,1,'不透明度'), 'invert':mask.get('invert',False) is True,
            'feather':number(mask.get('feather',0),0,.25,'羽化')})
    return {'version':1, 'adjustments':adjustments(recipe.get('adjustments',{})), 'curves':clean,
            'masks':normalized, 'input_encoding':encoding, 'format':fmt}


def srgb_to_linear(x):
    x = np.asarray(x, np.float32)
    return np.where(x <= .04045, x/12.92, ((np.maximum(x,0)+.055)/1.055)**2.4).astype(np.float32)


def linear_to_srgb(x):
    x = np.asarray(x, np.float32)
    return np.where(x <= .0031308, 12.92*x, 1.055*np.maximum(x,0)**(1/2.4)-.055).astype(np.float32)


@lru_cache(maxsize=1)
def srgb_profile():
    return ImageCms.ImageCmsProfile(ImageCms.createProfile('sRGB')).tobytes()


def convert_icc(pixels, profile, *, colorspace='rgb'):
    if not profile: return pixels
    if colorspace == 'rgb' and profile == srgb_profile(): return np.asarray(pixels,np.float32)
    if len(profile) > 4*1024*1024: raise error('ICC 配置文件超过 4 MB')
    # imagecodecs ships LittleCMS on Windows as well as macOS/Linux. Pillow's
    # private extension does not consistently export the native CMS symbols.
    import imagecodecs
    try:
        return imagecodecs.cms_transform(
            np.ascontiguousarray(pixels, np.float32), profile, srgb_profile(),
            colorspace=colorspace, outcolorspace='rgb', outdtype=np.float32, intent=1)
    except (imagecodecs.CmsError, ValueError) as exc:
        raise error('ICC 配置文件无法转换为 RGB，请检查照片色彩配置') from exc


def _fits_image_hdu(hdus):
    from astropy.io import fits
    for hdu in hdus:
        if isinstance(hdu, (fits.PrimaryHDU, fits.ImageHDU, fits.CompImageHDU)):
            shape = hdu.shape
            if len(shape) >= 2 and all(shape):
                return hdu
    raise error('FITS 没有影像数据')


def _fits_image_metadata(hdu):
    h=hdu.header; shape=hdu.shape
    return {'width':int(shape[-1]),'height':int(shape[-2]),'source_bit_depth':abs(int(h.get('BITPIX',16))),
        'working_space':str(h.get('COLORSPC','linear camera RGB (no profile)')), 'fits_bitpix':int(h.get('BITPIX',16)), 'fits':True,'linear':True,'bayer':str(h.get('BAYERPAT','')),
        'camera':str(h.get('INSTRUME','')), 'exposure_time':float(h.get('EXPTIME',h.get('EXPOSURE'))) if h.get('EXPTIME',h.get('EXPOSURE')) is not None else None,
        'gain':float(h['GAIN']) if 'GAIN' in h else None, 'temperature':float(h['CCD-TEMP']) if 'CCD-TEMP' in h else None,
        'frame_type':str(h.get('IMAGETYP','')), 'iso':h.get('ISOSPEED'),
        'datetime':str(h.get('DATE-OBS',''))}


def fits_metadata(path):
    from astropy.io import fits
    with fits.open(path,memmap=False) as hdus:
        return _fits_image_metadata(_fits_image_hdu(hdus))


def _orient_pixels(pixels, orientation):
    """Apply EXIF/TIFF orientation to native samples before any resize."""
    if orientation == 2:return pixels[:, ::-1]
    if orientation == 3:return pixels[::-1, ::-1]
    if orientation == 4:return pixels[::-1]
    if orientation == 5:return pixels.swapaxes(0, 1)
    if orientation == 6:return np.rot90(pixels, -1)
    if orientation == 7:return pixels.swapaxes(0, 1)[::-1, ::-1]
    if orientation == 8:return np.rot90(pixels, 1)
    return pixels


def _read_working_tiff(path, encoding, dimensions):
    """Decode TIFF samples according to their photometric interpretation."""
    p = tifffile.PHOTOMETRIC
    with tifffile.TiffFile(path) as tiff:
        page = tiff.pages[0]
        dimensions(page.imagewidth, page.imagelength)
        photo = page.photometric
        bits = page.bitspersample
        if not isinstance(bits, int) or not 1 <= bits <= 64:
            raise error('TIFF 样本位深不受支持，请导出同位深的 RGB 或灰度 TIFF')
        profile = page.tags['InterColorProfile'].value if 'InterColorProfile' in page.tags else None
        orientation = int(page.tags['Orientation'].value) if 'Orientation' in page.tags else 1
        # tifffile's contiguous JPEG decoder delivers RGB for YCbCr. Other
        # YCbCr layouts can deliver the stored luma and chroma samples instead.
        jpeg_rgb = (photo == p.YCBCR and page.compression == tifffile.COMPRESSION.JPEG
                    and page.planarconfig == 1 and not page.extrasamples)
        if photo == p.SEPARATED:
            inkset = page.tags.get('InkSet')
            if page.samplesperpixel != 4 or (inkset is not None and inkset.value != 1):
                raise error('TIFF 油墨通道不受支持，请导出 RGB TIFF')
            if not profile or profile[16:20] != b'CMYK':
                raise error('CMYK TIFF 需要嵌入 CMYK 配置文件，或先转换为 RGB TIFF')
        elif photo not in {p.RGB, p.MINISBLACK, p.MINISWHITE, p.PALETTE} and not jpeg_rgb:
            raise error('TIFF 色彩类型不受支持，请导出 RGB 或灰度 TIFF')
        samples = page.asarray()
        if page.planarconfig == 2 and samples.ndim == 3:
            samples = np.moveaxis(samples, 0, -1)
        samples = _orient_pixels(samples, orientation)
        meta = {'source_bit_depth': bits, 'icc': bool(profile), 'decoder': 'tifffile',
                'tiff_photometric': photo.name}
        if photo == p.PALETTE:
            if samples.ndim != 2 or page.colormap is None:
                raise error('TIFF 调色板无效')
            # Transform the palette once and preserve its native 16-bit
            # entries; the sample depth only describes the indices.
            palette = convert_icc(page.colormap.T[None].astype(np.float32) / 65535, profile)[0]
            if profile:
                encoding = 'srgb'
            if encoding != 'linear':
                palette = srgb_to_linear(palette)
            indices = samples.astype(np.uint8) if samples.dtype == np.bool_ else samples
            meta.update(palette_bit_depth=16, input_encoding=encoding)
            return palette[indices], meta

    def normalized(a):
        # Packed 10/12/14-bit integer TIFFs are unpacked into uint16 containers.
        if np.issubdtype(a.dtype, np.unsignedinteger):
            return a.astype(np.float32) / np.float32((1 << bits) - 1)
        divisor = np.iinfo(a.dtype).max if np.issubdtype(a.dtype, np.signedinteger) else 1.
        return a.astype(np.float32) / np.float32(divisor)

    if photo in {p.MINISBLACK, p.MINISWHITE}:
        if samples.ndim == 3 and samples.shape[2] in (1, 2):
            samples = samples[..., 0]
        if samples.ndim != 2:
            raise error('灰度 TIFF 样本无效')
        gray = normalized(samples)
        if photo == p.MINISWHITE:
            gray = 1 - gray
        if profile and profile[16:20] == b'GRAY':
            encoded = convert_icc(gray, profile, colorspace='gray')
        else:
            encoded = convert_icc(np.repeat(gray[..., None], 3, axis=2), profile)
    elif photo == p.SEPARATED:
        if samples.ndim != 3 or samples.shape[2] != 4:
            raise error('CMYK TIFF 样本无效')
        # LittleCMS float CMYK uses percent ink coverage, not fractions.
        encoded = convert_icc(normalized(samples) * 100, profile, colorspace='cmyk')
    else:
        if samples.ndim != 3 or samples.shape[2] not in (3, 4):
            raise error('RGB TIFF 样本无效')
        encoded = convert_icc(normalized(samples[..., :3]), profile)
    if profile:
        encoding = 'srgb'
    meta['input_encoding'] = encoding
    return (encoded if encoding == 'linear' else srgb_to_linear(encoded)), meta


def read_working(path, edge=0, encoding='srgb'):
    from .operations import RAW_EXTENSIONS
    path=Path(path);suffix=path.suffix.lower(); profile=None
    meta={'pipeline':VERSION, 'working_bit_depth':32,'working_space':'linear sRGB'}
    def dimensions(width, height):
        if width <= 0 or height <= 0 or width*height > 100_000_000:
            raise error('图像超过 100 MP 或尺寸无效，请先缩小尺寸')
    if suffix in RAW_EXTENSIONS:
        import rawpy
        with rawpy.imread(str(path)) as raw:
            dimensions(raw.sizes.width,raw.sizes.height)
            rgb=raw.postprocess(half_size=bool(edge and edge<=2400),output_bps=16,gamma=(1,1),no_auto_bright=True,use_camera_wb=True,output_color=rawpy.ColorSpace.sRGB)
            meta.update(source_bit_depth=math.ceil(math.log2(raw.white_level+1)),decoder='LibRaw camera WB',input_encoding='linear')
        rgb=rgb.astype(np.float32)/65535
    elif suffix in FITS:
        from astropy.io import fits
        with fits.open(path,memmap=False) as hdus:
            image_hdu=_fits_image_hdu(hdus)
            meta.update(_fits_image_metadata(image_hdu))
            dimensions(meta['width'],meta['height'])
            a=np.array(image_hdu.data,dtype=np.float32)
        if meta['fits_bitpix'] > 0:
            a /= float(2**meta['fits_bitpix']-1)
        if a.ndim==3 and a.shape[0] in (3,4):a=np.moveaxis(a[:3],0,-1)
        if a.ndim==2:
            if meta['bayer']:
                code={'RGGB':cv2.COLOR_BayerRGGB2RGB,'BGGR':cv2.COLOR_BayerBGGR2RGB,
                      'GRBG':cv2.COLOR_BayerGRBG2RGB,'GBRG':cv2.COLOR_BayerGBRG2RGB}.get(meta['bayer'].upper())
                if code is None:raise error('FITS Bayer 排列不受支持')
                a=cv2.cvtColor(np.uint16(np.clip(a*65535,0,65535)),code).astype(np.float32)/65535
            else:a=np.repeat(a[...,None],3,axis=2)
        if a.ndim!=3 or a.shape[2]!=3:raise error('FITS 需要二维影像或三通道 RGB')
        rgb=a.astype(np.float32)
        meta.update(input_encoding='linear',decoder='astropy')
    elif suffix in {'.tif','.tiff'}:
        rgb, tiff_meta = _read_working_tiff(path, encoding, dimensions)
        meta.update(tiff_meta)
    else:
        with Image.open(path) as im:
            dimensions(*im.size)
            profile=im.info.get('icc_profile')
            profile_space=profile[16:20] if profile else None
            bits=8;colorspace='rgb'
            if suffix=='.png':
                from .image_io import imread
                decoded=imread(path,cv2.IMREAD_UNCHANGED)
                if decoded is not None and decoded.dtype==np.uint16:
                    if profile_space==b'GRAY' and im.mode in {'I;16','I;16B','I','L','LA'}:
                        colorspace='gray'
                        if decoded.ndim==3:decoded=decoded[...,0]
                    elif decoded.ndim==2:decoded=np.repeat(decoded[...,None],3,axis=2)
                    else:decoded=decoded[...,:3][...,::-1]
                    # IMREAD_UNCHANGED preserves PNG16 but ignores eXIf.
                    # Transform those native values, rather than replacing
                    # Pillow's oriented preview with unrotated native pixels.
                    decoded=_orient_pixels(decoded,im.getexif().get(274,1))
                    rgb=decoded.astype(np.float32)/65535;bits=16
            if bits==8:
                oriented=ImageOps.exif_transpose(im)
                if profile_space==b'CMYK' and oriented.mode=='CMYK':
                    colorspace='cmyk'
                    rgb=np.asarray(oriented,np.float32)*(100/255)
                elif profile_space==b'GRAY' and oriented.mode in {'1','L','LA'}:
                    colorspace='gray'
                    rgb=np.asarray(oriented.convert('L'),np.float32)/255
                else:
                    rgb=np.asarray(oriented.convert('RGB'),np.float32)/255
        rgb=srgb_to_linear(convert_icc(rgb,profile,colorspace=colorspace))
        meta.update(source_bit_depth=bits,input_encoding='ICC' if profile else 'assumed sRGB',icc=bool(profile),
                    decoder='OpenCV uint16 + Pillow metadata' if bits==16 else 'Pillow')
    if rgb.shape[0]*rgb.shape[1]>100_000_000:raise error('图像超过 100 MP，请先缩小尺寸')
    if not np.isfinite(rgb).all():raise error('影像包含无效像素，请检查输入文件')
    if edge and max(rgb.shape[:2])>edge:
        scale=edge/max(rgb.shape[:2]);rgb=cv2.resize(rgb,(max(1,round(rgb.shape[1]*scale)),max(1,round(rgb.shape[0]*scale))),interpolation=cv2.INTER_AREA)
    meta.update(width=rgb.shape[1],height=rgb.shape[0])
    return np.ascontiguousarray(rgb,np.float32),meta


def apply_adjustments(rgb, values):
    p=values
    if not any(p.values()):return rgb
    out=rgb.copy()
    if p['exposure']:out*=np.float32(2**p['exposure'])
    if p['temperature'] or p['tint']:
        t=p['temperature']/100;g=p['tint']/100
        gains=np.exp(np.array([t*.35+g*.12,-g*.24,-t*.35+g*.12],np.float32))
        gains/=np.dot(gains,LUMA);out*=gains
    if any(p[k] for k in ['shadows','highlights','whites','blacks']):
        lum=out@LUMA
        ev=np.log2(np.maximum(lum,1e-5)/.18)
        shift=np.zeros_like(lum)
        if p['shadows']:shift+=p['shadows']/100*np.exp(-((ev+2)/2.5)**2)*1.7
        if p['highlights']:shift+=p['highlights']/100*np.exp(-((ev-2)/2.5)**2)*1.7
        if p['whites']:shift+=p['whites']/100*np.clip(lum,0,1)**2
        if p['blacks']:shift+=p['blacks']/100*np.exp(-np.maximum(lum,0)/.04)
        out*=np.exp2(shift)[...,None]
    if p['contrast']:
        lum=out@LUMA;factor=np.power(np.maximum(lum,1e-6)/.18,p['contrast']/200)
        out*=factor[...,None]
    if p['saturation'] or p['vibrance']:
        lum=out@LUMA;mx=np.max(out,axis=2);mn=np.min(out,axis=2)
        sat=(mx-mn)/np.maximum(mx,1e-6)
        gain=np.maximum(0,1+p['saturation']/100+p['vibrance']/100*(1-sat)**2)
        out=lum[...,None]+(out-lum[...,None])*gain[...,None]
    return out.astype(np.float32)


def curve_lut(points, count=65536):
    """Shape-preserving cubic Hermite interpolation, including flat segments."""
    p=np.array(points,np.float64);x,y=p.T;h=np.diff(x);d=np.diff(y)/h
    m=np.zeros(len(x));m[0]=d[0];m[-1]=d[-1]
    for i in range(1,len(x)-1):
        if d[i-1]*d[i]>0:
            w1=2*h[i]+h[i-1];w2=h[i]+2*h[i-1]
            m[i]=(w1+w2)/(w1/d[i-1]+w2/d[i])
    q=np.linspace(0,1,count);idx=np.clip(np.searchsorted(x,q,side='right')-1,0,len(x)-2)
    # Outside the editable input endpoints, hold the endpoint output. This is
    # the black/white input range, not cubic extrapolation into clipped tones.
    t=np.clip((q-x[idx])/h[idx],0,1)
    return np.clip((2*t**3-3*t**2+1)*y[idx]+(t**3-2*t**2+t)*h[idx]*m[idx]+(-2*t**3+3*t**2)*y[idx+1]+(t**3-t**2)*h[idx]*m[idx+1],0,1).astype(np.float32)


def apply_curves(rgb,curves):
    if not curves or all(p==[[0,0],[1,1]] for p in curves.values()):return rgb
    a=np.clip(linear_to_srgb(rgb),0,1)
    for channel in CHANNELS:
        if channel not in curves:continue
        points=curves[channel]
        lut=curve_lut(points)
        if channel=='luminance':
            y=a@LUMA;v=np.interp(y,np.linspace(0,1,len(lut)),lut)
            a=np.where((y>1e-7)[...,None],a*np.divide(v,np.maximum(y,1e-7))[...,None],v[...,None])
        elif channel=='rgb':a=np.interp(a,np.linspace(0,1,len(lut)),lut).astype(np.float32)
        else:
            i={'red':0,'green':1,'blue':2}[channel]
            a[...,i]=np.interp(a[...,i],np.linspace(0,1,len(lut)),lut)
    return srgb_to_linear(a)


def mask_alpha(mask,rgb):
    h,w=rgb.shape[:2];yy,xx=np.mgrid[:h,:w].astype(np.float32);xx/=(max(1,w-1));yy/=(max(1,h-1))
    out=None
    for p in mask['components']:
        kind=p['type'];a=np.zeros((h,w),np.float32)
        if kind=='raster':
            from .mask_store import path as mask_path
            with Image.open(mask_path(p['reference'])) as image:
                a=np.asarray(image.convert('L'),np.float32)/255
            a=cv2.resize(a,(w,h),interpolation=cv2.INTER_LINEAR)
        elif kind=='linear':
            x,y=p.get('start',[.25,.5]);ex,ey=p.get('end',[.75,.5]);dx,dy=ex-x,ey-y
            a=np.clip(((xx-x)*dx+(yy-y)*dy)/max(dx*dx+dy*dy,1e-6),0,1);a=a*a*(3-2*a)
        elif kind=='radial':
            x,y=p.get('center',[.5,.5]);r=p.get('radius',.3);aspect=p.get('aspect',1)
            distance=np.sqrt(((xx-x)/r)**2+((yy-y)*h/w/(r/aspect))**2)
            a=np.clip((1-distance)/max(.01,1-p.get('hardness',.5)),0,1)
        elif kind=='luminance':
            l=np.clip(linear_to_srgb(rgb@LUMA),0,1);low=p.get('low',0);high=p.get('high',1);fall=.05
            a=np.clip((l-low+fall)/fall,0,1)*np.clip((high+fall-l)/fall,0,1)
        elif kind=='color':
            lab=cv2.cvtColor(np.clip(linear_to_srgb(rgb),0,1),cv2.COLOR_RGB2Lab)
            color=np.array([[p.get('color',[.5,.5,.5])]],np.float32)
            target=cv2.cvtColor(color,cv2.COLOR_RGB2Lab)[0,0]
            d=np.linalg.norm((lab-target)*np.array([.5,1,1],np.float32),axis=2)/128
            a=np.clip(1-d/p.get('tolerance',.2),0,1)
        elif kind=='brush':
            r=max(1,round(p.get('radius',.03)*min(h,w)))
            for stroke in p.get('strokes',[]):
                points=np.array([[round(x*(w-1)),round(y*(h-1))] for x,y in stroke],np.int32)
                if len(points)>1:cv2.polylines(a,[points],False,1.,thickness=r*2,lineType=cv2.LINE_AA)
                for x,y in (points[0],points[-1]):cv2.circle(a,(int(x),int(y)),r,1.,-1)
            softness=(1-p.get('hardness',.5))*r*.4
            if softness>.1:a=cv2.GaussianBlur(a,(0,0),softness)
        op=p.get('operation','add')
        if out is None:out=np.zeros_like(a) if op=='subtract' else np.ones_like(a) if op=='intersect' else np.zeros_like(a)
        if op=='add':out=1-(1-out)*(1-a)
        elif op=='subtract':out*=1-a
        else:out*=a
    if mask.get('feather',0)>.0001:out=cv2.GaussianBlur(out,(0,0),max(.2,mask['feather']*min(h,w)))
    if mask.get('invert'):out=1-out
    return np.clip(out*mask.get('opacity',1),0,1)


def render(rgb,recipe):
    out=apply_curves(apply_adjustments(rgb,recipe['adjustments']),recipe['curves'])
    for mask in recipe['masks']:
        checkpoint()
        if not mask['enabled']:continue
        alpha=mask_alpha(mask,out)[...,None]
        local=apply_adjustments(out,mask['adjustments'])
        out=out*(1-alpha)+local*alpha
    return np.asarray(out,np.float32)


def display_bytes(rgb,format='PNG'):
    a=np.uint8(np.clip(linear_to_srgb(rgb)*255+.5,0,255));out=io.BytesIO()
    Image.fromarray(a).save(out,format=format,icc_profile=srgb_profile(),**({'quality':94} if format=='JPEG' else {}))
    return out.getvalue()


def develop(path,destination,recipe=None,edge=0):
    recipe=validate_recipe(recipe);rgb,meta=read_working(path,edge,recipe['input_encoding'])
    checkpoint('调整影调与色彩');result=render(rgb,recipe)
    destination=Path(destination);destination.mkdir(parents=True,exist_ok=True)
    (destination/'develop.png').write_bytes(display_bytes(result))
    if recipe['format']=='tiff':
        name='develop.tiff';encoded=np.uint16(np.clip(linear_to_srgb(result)*65535+.5,0,65535))
        tifffile.imwrite(destination/name,encoded,photometric='rgb',iccprofile=srgb_profile(),metadata=None)
    elif recipe['format']=='jpeg':name='develop.jpg';(destination/name).write_bytes(display_bytes(result,'JPEG'))
    else:name='develop.png'
    manifest={'pipeline':VERSION,'recipe':recipe,'source':meta,'output_encoding':'sRGB IEC61966-2.1',
              'output_bit_depth':16 if recipe['format']=='tiff' else 8,
              'display_clipped_fraction':float(np.mean(np.any((result<0)|(result>1),axis=2))),
              'order':['linear exposure and white balance','tone and saturation','luminance/rgb/red/green/blue curves','ordered local adjustments','sRGB encoding']}
    (destination/'edit_recipe.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf8')
    return {'outputs':list(dict.fromkeys(['develop.png',name,'edit_recipe.json'])), 'edit':manifest,
            'precision':{'source_bit_depth':meta['source_bit_depth'],'working_bit_depth':32,'output_bit_depth':manifest['output_bit_depth']},
            'detail':'影调、曲线与局部调整', 'source_bit_depth':meta['source_bit_depth'],'working_bit_depth':32}
