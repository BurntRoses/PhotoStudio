"""Linear star trails, stellar registration and pinned Siril calibration adapter."""
from __future__ import annotations
from collections import defaultdict
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import time

import cv2
import numpy as np
from .editing import read_working, display_bytes, linear_to_srgb, srgb_profile, LUMA, validate_recipe, mask_alpha
from .task_control import checkpoint

SIRIL_VERSION = '1.4.4'
ROLES = {'auto','light','dark','flat','bias','darkflat'}


def fail(message):
    from .operations import WorkflowError
    raise WorkflowError(message)


def validate_options(options, count):
    options={} if options is None else options
    if not isinstance(options,dict) or set(options)-{'roles','sky_mask'}:fail('天文素材设置格式无效')
    roles=options.get('roles',['auto']*count)
    if not isinstance(roles,list) or len(roles)!=count or any(r not in ROLES for r in roles):fail('请为每张天文素材指定有效的校准角色')
    sky=options.get('sky_mask')
    if sky is not None:
        sky=validate_recipe({'masks':[sky]})['masks'][0]
    return {'roles':roles,'sky_mask':sky}


def save_linear(rgb,dest,prefix,report, *, display_rgb=None):
    from astropy.io import fits
    import tifffile
    dest=Path(dest);dest.mkdir(parents=True,exist_ok=True)
    header=fits.Header({'ORIGIN':'PhotoStudio','PRLPIPE':report.get('pipeline','astro-linear-v1'), 'COLORSPC':report.get('source',{}).get('working_space','linear-sRGB')})
    fits.writeto(dest/(prefix+'.fits'),np.moveaxis(np.asarray(rgb,np.float32),-1,0),header,overwrite=True)
    # Background correction precedes the linked display stretch, while the
    # original calibrated/stacked linear FITS above remains unchanged.
    render_rgb=rgb if display_rgb is None else display_rgb
    if prefix=='startrail':
        out=rgb;stretch={'type':'identity'}
    elif prefix=='deep_sky':
        from .tonal_quality import astro_asinh_linear
        out,_,stretch=astro_asinh_linear(render_rgb,strength=12,normalization='percentile')
    else:
        nonnegative=np.maximum(render_rgb,0);lum=nonnegative@LUMA
        black=max(0,float(np.quantile(lum,.005)));scale=max(.005,float(np.quantile(lum,.998))-black)
        a=np.maximum(nonnegative-black,0)/scale
        l=a@LUMA;stretched=np.arcsinh(l*12)/np.arcsinh(12)
        out=a*(stretched/np.maximum(l,1e-7))[...,None]
        stretch={'type':'linked-asinh','strength':12,'black':black,'scale':scale}
    (dest/(prefix+'.png')).write_bytes(display_bytes(out))
    tifffile.imwrite(dest/(prefix+'.tiff'),np.uint16(np.clip(linear_to_srgb(out)*65535+.5,0,65535)),photometric='rgb',iccprofile=srgb_profile(),metadata=None)
    report.update(working_bit_depth=32,linear_output=prefix+'.fits',display_stretch=stretch)
    (dest/(prefix+'_report.json')).write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    return {'outputs':[prefix+'.png',prefix+'.tiff',prefix+'.fits',prefix+'_report.json'], 'precision':{'working_bit_depth':32,'linear_output_bit_depth':32,'display_output_bit_depth':16},'detail':'线性 FITS 与联动拉伸成品；调整和导出使用同一色彩流程。'}


def star_trails(paths,dest,edge,parameters):
    """Keep camera-fixed linear source values; display mapping happens last."""
    from .startrail_quality import combine,save,display_planes
    from .startrail_review import save_preview
    from PIL import Image
    dest=Path(dest);dest.mkdir(parents=True,exist_ok=True)
    stage=parameters.get('trail_stage','render');strength=parameters.get('trail_highlights',.7)
    def reference(rgb):
        if stage=='preview':Image.fromarray(display_planes(rgb,strength,sixteen=False)[0]).save(dest/'startrail_reference.png',icc_profile=srgb_profile())
    try:
        rgb,indices,report=combine(paths,read_working,edge,parameters,reference=reference)
        data=save(rgb,indices,dest,report,strength=strength,stage=stage)
        if stage=='preview':
            data['startrail_preparation']=save_preview(dest,report)
            data['outputs']+=['startrail_reference.png','startrail_preview.jpg','startrail_exposure.png']
    except ValueError as exc:fail(str(exc))
    return data


def find_stars(rgb,region=None):
    gray=rgb@LUMA
    if region is not None:gray=gray*np.float32(region)
    smooth=cv2.GaussianBlur(gray,(0,0),1)
    residual=smooth-cv2.GaussianBlur(smooth,(0,0),3)
    noise=max(1e-5,float(np.median(np.abs(residual-np.median(residual))))/.6745)
    candidates=np.uint8((residual>max(noise*4,float(np.max(residual))*.008)))
    count,labels,stats,centers=cv2.connectedComponentsWithStats(candidates,8)
    stars=[]
    for k in range(1,count):
        x,y,w,h,area=stats[k]
        if not 2<=area<=150 or max(w,h)>12 or min(w,h)/max(w,h)<.35:continue
        flux=float(np.sum(np.maximum(residual[y:y+h,x:x+w][labels[y:y+h,x:x+w]==k],0)))
        stars.append((flux,centers[k]))
    stars.sort(key=lambda s:s[0],reverse=True)
    return np.array([p for _,p in stars[:100]],np.float32).reshape(-1,2)


def triangles(points):
    # Local nearest-neighbour triangles avoid combinatorial growth.
    features=[];vertices=[];seen=set()
    for i,p in enumerate(points):
        near=np.argsort(np.sum((points-p)**2,axis=1))[1:6]
        for j in range(len(near)):
            for k in range(j+1,len(near)):
                ids=tuple(sorted((i,int(near[j]),int(near[k]))))
                if ids in seen:continue
                seen.add(ids);pts=points[list(ids)]
                lengths=np.array([np.linalg.norm(pts[1]-pts[2]),np.linalg.norm(pts[0]-pts[2]),np.linalg.norm(pts[0]-pts[1])])
                order=np.argsort(lengths);s=lengths[order]
                if s[0]<3 or s[0]+s[1]<s[2]*1.03:continue
                features.append(s[:2]/s[2]);vertices.append(pts[order])
    return np.array(features,np.float32).reshape(-1,2),np.array(vertices,np.float32).reshape(-1,3,2)


def stellar_transform(reference,current):
    if min(len(reference),len(current))<12:fail('至少需要 12 个可靠星点；请调整天空范围或选用更清晰的照片')
    af,av=triangles(reference);bf,bv=triangles(current)
    if not len(af) or not len(bf):fail('星点分布无法建立稳定三角形')
    distances=np.sum((bf[:,None,:]-af[None,:,:])**2,axis=2)
    best=distances.argmin(axis=1);valid=distances[np.arange(len(bf)),best]<.00004
    source=bv[valid].reshape(-1,2);target=av[best[valid]].reshape(-1,2)
    transform,inliers=cv2.estimateAffinePartial2D(source,target,method=cv2.RANSAC,ransacReprojThreshold=1.8,maxIters=5000,confidence=.999)
    if transform is None or inliers is None or int(inliers.sum())<12:fail('星点匹配不足，请排除云层、失焦或构图变化过大的帧')
    warped=cv2.transform(current[None],transform)[0]
    nearest=np.min(np.linalg.norm(warped[:,None]-reference[None],axis=2),axis=1)
    good=nearest<2.;scale=float(np.hypot(transform[0,0],transform[1,0]))
    if np.count_nonzero(good)<12 or not .97<=scale<=1.03:fail('星点变换未通过质量检查，请检查焦距和拍摄顺序')
    return transform.astype(np.float32),{'matched_stars':int(good.sum()),'rms_pixels':float(np.sqrt(np.mean(nearest[good]**2))),'scale':scale}


def stellar_output_transform(matrix, proxy_shape, output_shape):
    """Conjugate the proxy transform through the two pixel-center grids."""
    ph, pw = proxy_shape[:2]
    h, w = output_shape[:2]
    if (ph, pw) == (h, w):
        return matrix.copy()
    sx, sy = pw / w, ph / h
    to_proxy = np.array([[sx, 0, (sx - 1) / 2], [0, sy, (sy - 1) / 2], [0, 0, 1.]])
    proxy_matrix = np.vstack((matrix, [0, 0, 1]))
    return np.linalg.solve(to_proxy, proxy_matrix @ to_proxy)[:2]


def milkyway(paths,dest,edge,parameters,options):
    ref,meta=read_working(paths[0],min(1400,edge) if edge else 1400)
    sky=mask_alpha(options['sky_mask'],ref) if options.get('sky_mask') else np.float32(np.indices(ref.shape[:2])[0]/ref.shape[0]<parameters.get('sky_boundary',1))
    stars=find_stars(ref,sky);transforms=[];reports=[]
    for i,path in enumerate(paths):
        checkpoint(f'星点配准 {i+1}/{len(paths)}')
        small,_=read_working(path,1400 if not edge else min(1400,edge))
        if small.shape!=ref.shape:fail(f'{path.name}：尺寸或方向不一致')
        try:
            matrix,quality=(np.eye(2,3,dtype=np.float32),{'matched_stars':len(stars),'rms_pixels':0}) if i==0 else stellar_transform(stars,find_stars(small,sky))
            transforms.append((i,matrix));reports.append({'file':path.name,'accepted':True,**quality})
        except Exception as exc:
            reports.append({'file':path.name,'accepted':False,'reason':str(exc)})
    if len(transforms)<3:fail('通过星点配准的照片不足 3 张，请检查天空范围和失焦帧')
    full,_=read_working(paths[0],edge);h,w=full.shape[:2]
    transforms=[(index,stellar_output_transform(matrix,ref.shape,full.shape)) for index,matrix in transforms]
    for index,matrix in transforms:
        reports[index]['output_transform']=matrix.tolist()
    sky_full=cv2.resize(sky,(w,h),interpolation=cv2.INTER_LINEAR)
    if options.get('sky_mask'):sky_full=mask_alpha(options['sky_mask'],full)
    else:sky_full=cv2.GaussianBlur(sky_full,(0,0),max(1,h*.012))
    mean=np.zeros_like(full);moment=np.zeros_like(full);weight=np.zeros((h,w),np.float32);ground=np.zeros_like(full)
    def aligned(index,matrix):
        image,_=read_working(paths[index],edge)
        if image.shape!=full.shape:fail(f'{paths[index].name}：尺寸不一致')
        out=cv2.warpAffine(image,matrix,(w,h),flags=cv2.INTER_LINEAR,borderMode=cv2.BORDER_CONSTANT)
        valid=cv2.warpAffine(np.ones((h,w),np.float32),matrix,(w,h),flags=cv2.INTER_LINEAR)> .999
        return image,out,valid
    for j,(index,matrix) in enumerate(transforms):
        checkpoint(f'噪声统计 {j+1}/{len(transforms)}')
        original,a,valid=aligned(index,matrix);ground+=original/len(transforms)
        delta=a-mean;weight+=valid;mean+=delta*(valid/np.maximum(weight,1))[...,None];moment+=delta*(a-mean)*valid[...,None]
    std=np.sqrt(np.maximum(moment/np.maximum(weight-1,1)[...,None],1e-10));total=np.zeros_like(full);count=np.zeros_like(full)
    for j,(index,matrix) in enumerate(transforms):
        checkpoint(f'稳健降噪 {j+1}/{len(transforms)}')
        _,a,valid=aligned(index,matrix)
        keep=(np.abs(a-mean)<=parameters.get('astro_sigma',3)*std)*valid[...,None]
        total+=a*keep;count+=keep
    stack=np.where(count>0,total/np.maximum(count,1),mean)
    result=stack*sky_full[...,None]+ground*(1-sky_full[...,None])
    return save_linear(result,dest,'astro_stack',{'pipeline':'milkyway-stellar-v2','frames':reports,'registration':'stellar-similarity',
        'registration_proxy_size':[ref.shape[1],ref.shape[0]],'output_size':[w,h],
        'reference':paths[0].name,'landscape':'fixed-camera average','sky_selection':'manual mask' if options.get('sky_mask') else 'horizontal boundary',
        'source':meta,'sigma':parameters.get('astro_sigma',3)})


def siril_binary():
    candidates=[os.environ.get('PRL_SIRIL',''),shutil.which('siril-cli'),'/Applications/Siril.app/Contents/MacOS/siril-cli']
    for value in candidates:
        if value and Path(value).is_file():return str(Path(value).resolve())
    fail('未找到 Siril 1.4.4，请在计算设置中配置完整运行时')


def check_siril():
    binary=siril_binary()
    result=subprocess.run([binary,'--version'],capture_output=True,text=True,timeout=15)
    if not re.search(r'(?<!\d)1\.4\.4(?!\d)',result.stdout+result.stderr):fail('深空流程需要 Siril 1.4.4；请安装固定版本以复现校准结果')
    return binary


def calibration_metadata(path):
    from .editing import fits_metadata
    from .operations import RAW_EXTENSIONS
    if path.suffix.lower() in {'.fits','.fit','.fts'}:return fits_metadata(path)
    if path.suffix.lower() not in RAW_EXTENSIONS:fail(f'{path.name}：深空校准需要 RAW 或彩色 FITS')
    import rawpy
    with rawpy.imread(str(path)) as raw:
        pattern=raw.raw_pattern
        if pattern is None or pattern.shape!=(2,2):fail(f'{path.name}：需要 Bayer 彩色 RAW')
        bayer=''.join(chr(raw.color_desc[int(i)]) for i in pattern.flatten())
        meta={'width':raw.sizes.raw_width,'height':raw.sizes.raw_height,'bayer':bayer,'camera':'','exposure_time':None,'gain':None,'temperature':None}
    try:
        import tifffile
        with tifffile.TiffFile(path) as t:
            tags=t.pages[0].tags;exif=tags['ExifTag'].value if 'ExifTag' in tags else {}
            meta.update(camera=str(tags['Model'].value) if 'Model' in tags else '',
                exposure_time=exif.get('ExposureTime'),gain=exif.get('ISOSpeedRatings'),temperature=exif.get('CameraTemperature'))
            if isinstance(meta['exposure_time'],tuple):a,b=meta['exposure_time'];meta['exposure_time']=a/b
    except (ValueError,KeyError,TypeError):pass
    return meta


def calibration_groups(paths,roles):
    groups=defaultdict(list);metadata={}
    for path,role in zip(paths,roles):
        checkpoint(f'校准分组 · {path.name}')
        m=calibration_metadata(path);metadata[path.name]=m
        if role=='auto':
            text=(str(m.get('frame_type',''))+' '+path.stem).lower().replace('_','')
            role=next((r for r in ['darkflat','bias','flat','dark','light'] if r in text),'light')
        groups[role].append(path)
    for role in ['light','dark','flat']:
        if not groups[role]:fail(f'缺少{dict(light="亮场",dark="暗场",flat="平场")[role]}，请在素材角色中指定对应校准组')
    if not groups['bias'] and not groups['darkflat']:fail('平场校准需要偏置场或暗平场，请补充其中一组')
    if len(groups['light'])<3:fail('深空堆栈至少需要 3 张亮场')
    reference=metadata[groups['light'][0].name]
    for name,m in metadata.items():
        for key in ['width','height','camera','bayer','gain']:
            if m.get(key) in (None,''):fail(f'{name}：缺少 {key}，请补充完整相机元数据')
            if m.get(key)!=reference.get(key):fail(f'{name}：{key} 与亮场不一致，请按相机、增益、尺寸和 Bayer 分组')
    for role,items in groups.items():
        if not items:continue
        first=metadata[items[0].name]
        for path in items:
            m=metadata[path.name]
            if m.get('exposure_time') is None:fail(f'{path.name}：缺少曝光时间，无法验证校准组')
            if not math.isclose(float(m['exposure_time']),float(first['exposure_time']),rel_tol=.005,abs_tol=1e-6):fail(f'{path.name}：同组曝光时间不同，请分组运行')
            if m.get('temperature') is not None and first.get('temperature') is not None and abs(m['temperature']-first['temperature'])>2:fail(f'{path.name}：同组温度相差超过 2°C')
    for role,target in [('dark','light'),('darkflat','flat')]:
        if not groups[role]:continue
        a,b=metadata[groups[role][0].name],metadata[groups[target][0].name]
        if not math.isclose(a['exposure_time'],b['exposure_time'],rel_tol=.005,abs_tol=1e-6):fail(f'{role} 曝光与 {target} 不一致；暗场缩放关闭，请补充匹配组')
        if a.get('temperature') is None or b.get('temperature') is None:fail(f'{role} 或 {target} 缺少温度，无法验证暗场匹配')
        if abs(a['temperature']-b['temperature'])>2:fail(f'{role} 与 {target} 温度相差超过 2°C')
    return groups,metadata


def stack_command(parameters,sequence,output):
    mode=parameters.get('siril_normalization','add')
    if mode not in {'add','addscale','none'}:fail('Siril亮场归一化模式无效')
    option='-nonorm' if mode=='none' else '-norm='+mode
    return f'stack {sequence} rej w 3 3 {option} -32b -out={output}'


def calibration_script(groups,parameters=None,*,stack=True):
    parameters=parameters or {}
    roundness=float(parameters.get('siril_star_roundness',.5));sigma=float(parameters.get('siril_star_sigma',1.))
    if not .2<=roundness<=.9 or not .1<=sigma<=5:fail('Siril星点圆度或检测阈值无效')
    commands=['requires 1.4.4','set32bits','setext fit']
    for role in ['bias','dark','darkflat','flat','light']:
        if not groups.get(role):continue
        commands += [f'cd {role}',f'convert {role} -out=../work', 'cd ../work']
        if role in {'bias','dark','darkflat'}:commands += [f'stack {role} rej w 3 3 -nonorm -32b -out=master_{role}']
        if role=='flat':
            correction='-dark=master_darkflat' if groups.get('darkflat') else '-bias=master_bias'
            commands += [f'calibrate flat {correction}', 'stack pp_flat rej w 3 3 -norm=mul -32b -out=master_flat']
        if role=='light':
            commands += ['calibrate light -dark=master_dark -flat=master_flat -cfa -equalize_cfa -debayer',
                         f'setfindstar reset -roundness={roundness:g} -sigma={sigma:g} -relax=off',
                         'register pp_light -2pass -transf=similarity -minpairs=12',
                         'seqapplyreg pp_light -framing=current -interp=lanczos4']
            if stack:commands += [stack_command(parameters,'r_pp_light','../../deep_sky_linear')]
        commands += ['cd ..']
    commands += ['close']
    return '\n'.join(commands)+'\n'


def run_siril(binary,work,script,logfile):
    from .process_control import run_process
    with logfile.open('w',encoding='utf8') as log:
        result=run_process([binary,'-d',str(work),'-s',str(script)],stdout=log,stderr=subprocess.STDOUT,timeout=3600)
    if result.returncode:fail('Siril处理未完成，请查看本次siril日志并检查校准或星点素材')


def calibration_disk_required(paths,groups,metadata,stage):
    reference=metadata[groups['light'][0].name];pixels=reference['width']*reference['height']
    # Retain originals, converted CFA, calibrated RGB, registered RGB, masters
    # and full-size linear/display outputs. This deliberately assumes no compression.
    working=pixels*(4*len(paths)+24*len(groups['light'])+4*len(groups['flat'])+24)
    if stage=='render':working+=pixels*60
    else:working+=pixels*2+len(groups['light'])*240*210*3
    return sum(path.stat().st_size for path in paths)+working+256*1024**2


def deep_sky(paths,dest,options,parameters=None):
    parameters=parameters or {};stage=parameters.get('deep_sky_stage','render')
    if stage not in {'preview','render'}:fail('深空处理阶段无效')
    groups,metadata=calibration_groups(paths,options['roles'])
    if (parameters or {}).get('background_mode')=='region':
        from .astro_background import region_rect
        reference=metadata[groups['light'][0].name]
        region=[parameters.get('background_'+k,v) for k,v in [('left',0.),('top',0.),('right',.2),('bottom',.2)]]
        try:
            region_rect(region,reference['width'],reference['height'])
        except ValueError as exc:
            fail(str(exc))
    dest=Path(dest);dest.mkdir(parents=True,exist_ok=True)
    if shutil.disk_usage(dest).free<calibration_disk_required(paths,groups,metadata,stage):
        fail('深空校准磁盘空间不足以保留原片副本、校准与已配准FITS；请释放空间或减少输入，尚未复制原片或启动Siril')
    binary=check_siril()
    work=dest/'siril-work';work.mkdir(parents=True,exist_ok=True);(work/'work').mkdir(exist_ok=True)
    for role,items in groups.items():
        folder=work/role;folder.mkdir(exist_ok=True)
        for i,path in enumerate(items):
            target=folder/(f'{i:05d}'+path.suffix.lower())
            if not target.exists():shutil.copyfile(path,target)
    script=work/'calibration.ssf';script.write_text(calibration_script(groups,parameters,stack=stage=='render'),encoding='utf8')
    logfile=work/'siril.log'
    run_siril(binary,work,script,logfile)
    from .deep_sky_review import registration_report,save_preview
    registration=registration_report(work/'work',groups['light'])
    report={'pipeline':'siril-1.4.4-calibration-v2','engine':SIRIL_VERSION,
        'calibration_before_debayer':True,'dark_scaling':False,'groups':{r:[p.name for p in v] for r,v in groups.items()},
        'metadata':metadata,'script':'siril-work/calibration.ssf','registration':registration,
        'stack_normalization':parameters.get('siril_normalization','add'),
        'colour_calibration':'source linear camera RGB; no photometric calibration'}
    if stage=='preview':return save_preview(dest,report,parameters)
    output=dest/'deep_sky_linear.fit'
    if not output.is_file():
        fail('Siril 校准未完成，请查看本次运行的 siril-work/siril.log，检查星点数量及校准素材')
    return finish_deep_sky(dest,report,parameters)


def finish_deep_sky(dest,report,parameters):
    from astropy.io import fits
    count=int(fits.getheader(dest/'deep_sky_linear.fit').get('STACKCNT',0))
    if count!=report['registration']['stack_input_count'] or count<3:
        fail('Siril实际堆叠数量与已确认亮场不一致，未发布显示成品')
    report['actual_stacked_frames']=count
    report.setdefault('stack_normalization_reference_light_index',report['registration']['reference_index'])
    output=dest/'deep_sky_linear.fit'
    rgb,meta=read_working(output,0)
    from .astro_background import process_background
    try:
        corrected,background,extras=process_background(rgb,parameters or {},dest,'deep_sky',default='auto')
    except ValueError as exc:
        fail(str(exc))
    from .astro_denoise import linear_multiscale_denoise
    try:
        display_rgb,denoise=linear_multiscale_denoise(
            corrected,strength=float((parameters or {}).get('astro_denoise_strength',.65)))
    except ValueError as exc:
        fail(str(exc))
    denoise['input_stage']='background_corrected' if background['applied'] else 'calibrated_stack'
    denoise['linear_output']='deep_sky_denoised.fits' if denoise['applied'] else None
    report.update(source=meta,background=background,denoise=denoise)
    result=save_linear(rgb,dest,'deep_sky',report,display_rgb=display_rgb)
    if background['applied']:
        from astropy.io import fits
        fits.writeto(dest/'deep_sky_background_corrected.fits',np.moveaxis(corrected,-1,0),
                     fits.Header({'ORIGIN':'PhotoStudio','COLORSPC':meta['working_space'],'PRLPIPE':'linear-background-v1'}),overwrite=True)
        extras.append('deep_sky_background_corrected.fits')
    if denoise.get('applied'):
        from astropy.io import fits
        fits.writeto(dest/'deep_sky_denoised.fits',np.moveaxis(display_rgb,-1,0),
                     fits.Header({'ORIGIN':'PhotoStudio','COLORSPC':meta['working_space'],'PRLPIPE':'linear-denoise-v1'}),overwrite=True)
        extras.append('deep_sky_denoised.fits')
    result['outputs']+=extras
    result['outputs']+=['deep_sky_linear.fit',report['script'],'siril-work/siril.log']
    result['detail']=f'Siril实际堆叠{count}/{report["registration"]["input_light_count"]}张亮场；附注册/剔除名单、线性FITS与显示成品。'
    return result


def astro_stack(paths,dest,edge,parameters,options=None):
    options=validate_options(options,len(paths))
    return deep_sky(paths,dest,options,parameters) if parameters.get('astro_mode','milkyway')=='deep_sky' else milkyway(paths,dest,edge,parameters,options)
