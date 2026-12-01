"""Inspect Siril's actual accepted light frames before committing a stack."""
import json
import shlex
import shutil
from pathlib import Path

import cv2
import numpy as np
from astropy.io import fits

from .model_manager import sha256
from .task_control import checkpoint
from .image_io import imwrite

CORE={'deep_sky_registration.json','deep_sky_contact_sheet.jpg','deep_sky_reference.png',
      'deep_sky_valid_mask.png','deep_sky_crop_preview.jpg'}
SUPPORT_GUARD=5  # Lanczos4 radius plus a pixel for rounded .seq coefficients.


def sequence(path):
    """Read the pinned v6 S/I/R1 records; do not infer success from CLI exit."""
    lines=path.read_text(encoding='utf8').splitlines();header=None;images=[];registration=[]
    for line in lines:
        if line.startswith('S '):header=shlex.split(line)
        elif line.startswith('I '):
            values=line.split()
            if len(values)!=3 or values[2] not in {'0','1'}:raise ValueError('Siril亮场选择记录无效')
            images.append((int(values[1]),values[2]=='1'))
        elif line.startswith('R1 '):
            values=line.split()
            if len(values)!=17 or values[7]!='H':raise ValueError('Siril星点变换记录无效')
            numbers=np.float64(values[1:7]+values[8:])
            if not np.isfinite(numbers).all():raise ValueError('Siril星点变换包含无效数值')
            registration.append({'fwhm_px':float(numbers[0]),'weighted_fwhm':float(numbers[1]),
                'roundness':float(numbers[2]),'detected_stars':int(numbers[5]),'transform':numbers[6:].reshape(3,3).tolist()})
    if (header is None or len(header)<9 or header[7]!='6' or len(images)!=int(header[3]) or
            sum(selected for _,selected in images)!=int(header[4]) or len({i for i,_ in images})!=len(images)):
        raise ValueError('Siril亮场序列版本、数量或选择记录无效')
    if registration and len(registration)!=len(images):raise ValueError('Siril星点变换数量不一致')
    return {'name':header[1],'reference_index':int(header[6]),'images':images,'registration':registration}


def registration_report(folder,originals):
    source=sequence(folder/'pp_light_.seq');applied=sequence(folder/'r_pp_light_.seq')
    if len(source['images'])!=len(originals) or len(source['registration'])!=len(originals):raise ValueError('Siril原亮场注册记录不完整')
    accepted=[number for number,selected in source['images'] if selected]
    if accepted!=[number for number,selected in applied['images'] if selected]:raise ValueError('Siril已变换亮场与注册选择不一致')
    if len(accepted)<3:raise ValueError('实际只有少于3张亮场通过星点配准，不能可靠堆叠；请检查星点检测设置与素材')
    frames=[];size=None
    for index,((number,selected),record) in enumerate(zip(source['images'],source['registration'])):
        row={'index':index,'siril_number':number,'filename':originals[index].name,'accepted':selected,**record}
        if selected:
            matrix=np.float64(record['transform']);a=matrix[:2,:2]
            if (not np.allclose(matrix[2],[0,0,1],atol=1e-10) or
                    abs(np.linalg.det(matrix))<1e-8 or np.linalg.det(a)<=0):
                raise ValueError('Siril已选择亮场的相似变换无效')
            name=f'siril-work/work/r_pp_light_{number:05d}.fit';path=folder.parent.parent/name
            header=fits.getheader(path);shape=[int(header['NAXIS1']),int(header['NAXIS2'])]
            if header.get('NAXIS3')!=3 or header.get('BITPIX')!=-32:raise ValueError('Siril配准亮场必须为32位三通道FITS')
            if size is not None and shape!=size:raise ValueError('Siril配准亮场尺寸不同')
            size=shape;row['working_file']=name
        frames.append(row)
    dropped=[r['index'] for r in frames if not r['accepted']]
    return {'version':1,'input_light_count':len(originals),'stack_input_count':len(accepted),'frames':frames,
        'registered_size':size,'reference_index':source['reference_index'],
        'accepted_indices':[r['index'] for r in frames if r['accepted']],'rejected_indices':dropped,
        'minimum_pairs':12,'registration':'Siril1.4.4 two-pass similarity, Lanczos4 clamped, current reference framing',
        'warnings':([f'{len(dropped)} of {len(originals)} lights rejected by registration; review original filenames and actual stack count.'] if dropped else []),
        'limitations':'Detected-star count is not matched-pair count. FWHM/roundness are Siril estimates, not calibrated optical resolution. Full framing can contain invalid transformed edges.'}


def inverse_sampling(row,size):
    """Siril H uses bottom-up coordinates; our FITS array/display uses row zero."""
    _,h=size;flip=np.float64([[1,0,0],[0,-1,h-1],[0,0,1]])
    return np.linalg.inv(flip@np.float64(row['transform'])@flip)


def inside_support(row,size,x,y):
    w,h=size;inverse=inverse_sampling(row,size)
    sx=inverse[0,0]*x+inverse[0,1]*y+inverse[0,2]
    sy=inverse[1,0]*x+inverse[1,1]*y+inverse[1,2]
    return (sx>=SUPPORT_GUARD)&(sx<=w-1-SUPPORT_GUARD)&(sy>=SUPPORT_GUARD)&(sy<=h-1-SUPPORT_GUARD)


def common_support(registration):
    """Conservative interpolation support, independent of star/sky brightness."""
    w,h=registration['registered_size'];mask=np.full((h,w),255,np.uint8)
    x=np.arange(w,dtype=np.float64)[None,:]
    for row in registration['frames']:
        if not row['accepted']:continue
        checkpoint('计算深空配准共同有效区域')
        for top in range(0,h,128):
            checkpoint()
            y=np.arange(top,min(top+128,h),dtype=np.float64)[:,None]
            mask[top:top+len(y)]&=np.uint8(inside_support(row,[w,h],x,y))*255
    return mask


def confirmed_parameters(report,rect):
    parameters=dict(report['postprocess_parameters'])
    if parameters.get('background_mode')=='region':
        from .astro_background import region_rect
        w,h=report['registration']['registered_size'];x,y,cw,ch=rect
        region=[parameters.get('background_'+key,default) for key,default in
                [('left',0.),('top',0.),('right',.2),('bottom',.2)]]
        bx,by,bw,bh=region_rect(region,w,h)
        if bx<x or by<y or bx+bw>x+cw or by+bh>y+ch:
            raise ValueError('原背景采样区域未完整保留在裁切内，请修改裁切或重新预览选择背景区域')
        parameters.update(background_left=(bx-x)/cw,background_top=(by-y)/ch,
                          background_right=(bx+bw-x)/cw,background_bottom=(by+bh-y)/ch)
    return parameters


def _display(path):
    from .editing import read_working,linear_to_srgb
    rgb,_=read_working(path,600);lum=np.maximum(rgb,0)@np.float32([.2126,.7152,.0722])
    white=max(float(np.quantile(lum,.998)),1e-7)
    gain=np.arcsinh(lum/white*12)/np.arcsinh(12)/np.maximum(lum,1e-12)
    return np.uint8(np.clip(linear_to_srgb(np.maximum(rgb,0)*gain[...,None])*255+.5,0,255))[...,::-1].copy()


def save_preview(dest,report,parameters):
    from .panorama_quality import largest_valid_rectangle
    from .panorama_review import crop_preview
    registration=report['registration'];samples=[]
    report.update(stage='registration-preview',postprocess_parameters=parameters,
        preview_display='independently normalized reduced sRGB inspection per frame; compare geometry, not absolute exposure')
    for row in registration['frames']:
        if not row['accepted']:continue
        checkpoint('生成已注册亮场检查图')
        image=_display(dest/row['working_file'])
        if row['index']==registration['reference_index']:
            if not imwrite(dest/'deep_sky_reference.png',image):raise ValueError('深空参考预览保存失败')
        h,w=image.shape[:2];scale=min(240/w,180/h);small=cv2.resize(image,(round(w*scale),round(h*scale)),interpolation=cv2.INTER_AREA)
        tile=np.full((210,240,3),24,np.uint8);y=(180-small.shape[0])//2;x=(240-small.shape[1])//2
        tile[y:y+small.shape[0],x:x+small.shape[1]]=small
        cv2.putText(tile,f"Light {row['index']} / FWHM {row['fwhm_px']:.2f}",(5,199),cv2.FONT_HERSHEY_SIMPLEX,.4,(240,240,240),1,cv2.LINE_AA)
        samples.append(tile)
    if not (dest/'deep_sky_reference.png').exists():raise ValueError('Siril参考亮场未通过注册选择')
    mask=common_support(registration);rect=largest_valid_rectangle(mask)
    registration['crop']={'suggested_rect':rect,'common_valid_fraction':float(np.count_nonzero(mask)/mask.size),
        'coordinates':'integer pixels in stored FITS array / displayed reference; x right, y down',
        'basis':'inverse of serialized Siril similarity; bottom-up H converted to array coordinates',
        'support_guard_px':SUPPORT_GUARD,'brightness_used':False,
        'limitations':'Conservative geometric support only; not a star-match accuracy, hot-pixel or optical-quality mask.'}
    if not imwrite(dest/'deep_sky_valid_mask.png',mask):raise ValueError('深空有效区域保存失败')
    from .image_io import imread
    reference=imread(dest/'deep_sky_reference.png')
    # The inspection image is reduced, so map the full-size mask/rectangle to it.
    h,w=mask.shape;ph,pw=reference.shape[:2]
    small_mask=cv2.resize(mask,(pw,ph),interpolation=cv2.INTER_NEAREST)
    small_rect=None if rect is None else [round(rect[0]*pw/w),round(rect[1]*ph/h),round(rect[2]*pw/w),round(rect[3]*ph/h)]
    if not imwrite(dest/'deep_sky_crop_preview.jpg',crop_preview(reference,small_mask,small_rect)):
        raise ValueError('深空裁切检查图保存失败')
    while len(samples)%4:samples.append(np.full_like(samples[0],24))
    if not imwrite(dest/'deep_sky_contact_sheet.jpg',np.vstack([np.hstack(samples[i:i+4]) for i in range(0,len(samples),4)])):raise ValueError('深空联系表保存失败')
    (dest/'deep_sky_registration.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    names=CORE|{r['working_file'] for r in registration['frames'] if r['accepted']}
    receipt={'version':1,'frame_count':registration['input_light_count'],'hashes':{n:sha256(dest/n) for n in sorted(names)}}
    return {'outputs':sorted(CORE),'deep_sky_preparation':receipt,
        'detail':f"实际{registration['stack_input_count']}/{registration['input_light_count']}张亮场已配准；检查名单和冻结FITS后确认堆叠，未运行最终堆叠或显示后处理。"}


def reviewed(folder,receipt,keep_frames=None,rect=None,*,verify_frames=True):
    n=receipt.get('frame_count')
    if receipt.get('version')!=1 or type(n) is not int or not 3<=n<=600:raise ValueError('深空注册预览收据无效')
    hashes=receipt.get('hashes',{})
    for name in sorted(CORE):
        if sha256(folder/name)!=hashes.get(name):raise ValueError('深空注册检查记录已改变，请重新预览')
    report=json.loads((folder/'deep_sky_registration.json').read_text(encoding='utf8'));registration=report['registration']
    accepted=registration['accepted_indices'];frames=registration['frames']
    names=CORE|{f'siril-work/work/r_pp_light_{r["siril_number"]:05d}.fit' for r in frames if r['accepted']}
    if len(frames)!=n or set(hashes)!=names:raise ValueError('深空冻结帧列表无效')
    if verify_frames:
        for name in sorted(names-CORE):
            checkpoint('核对冻结已配准亮场')
            if sha256(folder/name)!=hashes[name]:raise ValueError('深空已配准亮场已改变，请重新预览')
    keep=accepted if keep_frames is None else keep_frames
    if not isinstance(keep,list) or not 3<=len(keep)<=len(accepted) or any(type(i) is not int or i not in accepted for i in keep) or len(set(keep))!=len(keep):
        raise ValueError('至少选择3个已通过注册的唯一原亮场序号；不可选择已剔除帧')
    w,h=registration['registered_size'];rect=[0,0,w,h] if rect is None else rect
    if not isinstance(rect,list) or len(rect)!=4 or any(type(v) is not int for v in rect):raise ValueError('深空统一裁切必须为四个整数像素')
    x,y,cw,ch=rect
    if min(x,y)<0 or min(cw,ch)<16 or x+cw>w or y+ch>h:raise ValueError('深空裁切越界或小于16像素')
    if rect!=[0,0,w,h]:
        # Affine support is convex: the four corners prove every crop pixel.
        xx=np.float64([x,x+cw-1,x,x+cw-1]);yy=np.float64([y,y,y+ch-1,y+ch-1])
        for index in keep:
            if not np.all(inside_support(frames[index],[w,h],xx,yy)):
                raise ValueError('深空裁切包含已选亮场的配准空边或插值边界，请参考有效区域并缩小裁切')
    confirmed_parameters(report,rect)
    return report,keep,rect


def stack_confirmed(folder,receipt,dest,source_job,keep_frames=None,rect=None):
    from .astronomy import check_siril,run_siril,finish_deep_sky,stack_command
    report,keep,rect=reviewed(folder,receipt,keep_frames,rect);binary=check_siril()
    dest=Path(dest);work=dest/'siril-work';frames=work/'work';frames.mkdir(parents=True,exist_ok=True)
    w,h=report['registration']['registered_size'];x,y,cw,ch=rect
    copies=(sum((folder/report['registration']['frames'][index]['working_file']).stat().st_size for index in keep)
            if rect==[0,0,w,h] else len(keep)*(cw*ch*3*4+1024*1024))
    required=copies+cw*ch*3*4*5
    if shutil.disk_usage(dest).free<required+256*1024**2:raise ValueError('深空确认堆叠磁盘空间不足，请减少亮场或选择更小裁切')
    for i,index in enumerate(keep):
        checkpoint('准备已确认注册像素，不重复几何')
        row=report['registration']['frames'][index];source=folder/row['working_file'];target=frames/f'confirmed_{i+1:05d}.fit'
        if rect==[0,0,w,h]:shutil.copyfile(source,target)
        else:
            with fits.open(source,memmap=True) as hdus:
                data=hdus[0].data
                if data.shape!=(3,h,w):raise ValueError('冻结注册FITS尺寸无效')
                header=hdus[0].header.copy();header['HISTORY']='PhotoStudio integer crop of confirmed registered pixels'
                for key,offset in [('CRPIX1',x),('CRPIX2',y)]:
                    if key in header:header[key]=float(header[key])-offset
                fits.writeto(target,data[:,y:y+ch,x:x+cw],header,overwrite=True)
    geometric_reference=report['registration']['reference_index']
    normalization_reference=geometric_reference if geometric_reference in keep else keep[0]
    sequence_text=f"S 'confirmed_' 1 {len(keep)} {len(keep)} 5 {keep.index(normalization_reference)} 6 0 0 0\nL 3\n"+''.join(f'I {i} 1\n' for i in range(1,len(keep)+1))
    (frames/'confirmed_.seq').write_text(sequence_text,encoding='utf8')
    parameters=confirmed_parameters(report,rect)
    script=work/'confirmed-stack.ssf';script.write_text('requires 1.4.4\nset32bits\ncd work\n'+
        stack_command(parameters,'confirmed','../../deep_sky_linear')+'\nclose\n',encoding='utf8')
    run_siril(binary,work,script,work/'siril.log')
    report.update(stage='confirmed',source_job=source_job,source_receipt=receipt,confirmed_light_indices=keep,
        confirmed_rect=rect,calibration_recomputed=False,registration_recomputed=False,
        confirmed_postprocess_parameters=parameters,stack_normalization=parameters.get('siril_normalization','add'),
        stack_normalization_reference_light_index=normalization_reference,
        normalization_reference_replaced=normalization_reference!=geometric_reference,
        source_registered_fits_bytes_identical=rect==[0,0,w,h],resampling='none; optional integer pixel slice',
        crop_validity=('retained full reference framing; may include invalid transformed edges' if rect==[0,0,w,h]
                       else 'all crop pixels inside conservative interpolation support of every selected frame'),
        script='siril-work/confirmed-stack.ssf')
    report['registration']['stack_input_count']=len(keep)
    return finish_deep_sky(dest,report,report['confirmed_postprocess_parameters'])
