"""Noise-aware lucky imaging with real-pixel local translation support.

Independent implementation of derivative ranking, phase correlation and
overlap-add stacking. This does not reconstruct unobserved lunar detail.
"""
from __future__ import annotations

import math
import cv2
import numpy as np

from .task_control import checkpoint


def _detail_profile(image):
    gray=cv2.cvtColor(image,cv2.COLOR_BGR2GRAY).astype(np.float32)/255.
    guide=cv2.GaussianBlur(gray,(0,0),2.)
    roi=cv2.erode(np.uint8((guide>28/255)&(guide<248/255)),np.ones((7,7),np.uint8))>0
    h,w=gray.shape
    stride=max(1,int(np.ceil(np.sqrt(h*w/65536))))
    residual=cv2.sepFilter2D(gray,-1,np.float32([1,-2,1]),np.float32([1,-2,1]))
    sampled=residual[2:h-2:stride,2:w-2:stride]
    selected=roi[2:h-2:stride,2:w-2:stride]
    noise=float(np.median(np.abs(sampled[selected])))/(.67448975*6) if selected.any() else 0.
    del residual,sampled,selected,guide
    signal=cv2.GaussianBlur(gray,(5,5),.55)
    derivative=np.float32([1,-2,1]);unit=np.float32([1])
    dx=cv2.sepFilter2D(signal,-1,derivative,unit)
    dy=cv2.sepFilter2D(signal,-1,unit,derivative)
    energy=cv2.GaussianBlur(dx*dx+dy*dy,(0,0),1.5)
    gaussian=cv2.getGaussianKernel(5,.55).ravel()
    gain=2*np.sum(np.convolve(gaussian,derivative)**2)*np.sum(gaussian**2)
    energy-=np.float32(2*gain*noise*noise)
    np.maximum(energy,0,out=energy)
    energy[~roi]=0
    coverage=float(roi.mean())
    reliable=float(np.mean(energy[roi]>0)) if roi.any() else 0.
    score=float(energy[roi].mean()) if coverage>=.045 and reliable>=.01 else 0.
    regional=[float(part.mean()) for row in np.array_split(energy,4,axis=0)
              for part in np.array_split(row,4,axis=1)]
    return energy,{'score':score,'noise_sigma_gray_codes':noise*255,
        'texture_fraction':coverage,'reliable_detail_fraction':reliable,
        'regional_detail_scores':regional,
        'clipped_fraction':float((gray>=248/255).mean())}


def sharpness_map(image):
    return _detail_profile(image)[0]


def lunar_quality(image):
    return _detail_profile(image)[1]['score']


def _correlation(a,b,valid):
    if np.count_nonzero(valid)<64:return -1.
    av=a[valid].astype(np.float32);bv=b[valid].astype(np.float32)
    av-=av.mean();bv-=bv.mean()
    norm=float(np.sqrt(np.sum(av*av,dtype=np.float64)*np.sum(bv*bv,dtype=np.float64)))
    return float(np.sum(av*bv,dtype=np.float64)/norm) if norm>1e-6 else -1.


def _context_patch(image,mask,x,y,tile,dx,dy):
    # A maximum 5px correction needs real neighbours and one bilinear tap.
    h,w=image.shape[:2];left=max(0,x-6);top=max(0,y-6)
    right=min(w,x+tile+6);bottom=min(h,y+tile+6)
    transform=np.float32([[1,0,-dx-(x-left)],[0,1,-dy-(y-top)]])
    source=image[top:bottom,left:right]
    patch=cv2.warpAffine(source,transform,(tile,tile),flags=cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_CONSTANT,borderValue=0)
    valid=cv2.warpAffine(mask[top:bottom,left:right].astype(np.float32)/255,
        transform,(tile,tile),flags=cv2.INTER_LINEAR,borderMode=cv2.BORDER_CONSTANT,borderValue=0)
    return patch,valid>=1-1e-6


def _check(images,fraction,tile_size,local_keep,reference_index):
    if not 4<=len(images)<=200 or len({im.shape for im in images})!=1:
        raise ValueError('月面堆栈需要 4–200 张同尺寸照片')
    if any(im.dtype!=np.uint8 or im.ndim!=3 or im.shape[2]!=3 or min(im.shape[:2])<48 for im in images):
        raise ValueError('月面堆栈需要边长至少 48 像素的 8-bit BGR 照片')
    if (not np.isfinite([fraction,local_keep]).all() or not .15<=fraction<=1
            or not .25<=local_keep<=1 or type(tile_size) is not int or not 48<=tile_size<=256):
        raise ValueError('月面局部堆栈参数越界')
    if (isinstance(reference_index,bool) or not isinstance(reference_index,(int,np.integer))
            or not -1<=reference_index<len(images)):
        raise ValueError('月面参考帧序号无效；-1 自动，其余从 0 开始')


def lucky_lunar_stack(images, *, fraction=.5,tile_size=96,local_keep=.7,
                      auto_align=True,auto_crop=False,reference_index=-1,
                      local_align=True,return_diagnostics=False):
    _check(images,fraction,tile_size,local_keep,reference_index)
    from .operations import WorkflowError,_estimate_phase_motion,_warp_with_mask,_crop_to_intersection
    profiles=[]
    for i,image in enumerate(images):
        checkpoint(f'月面噪声校正筛帧 {i+1}/{len(images)}')
        profiles.append(_detail_profile(image)[1])
    quality=np.asarray([p['score'] for p in profiles]);ranked=np.argsort(-quality,kind='stable')
    eligible=[int(i) for i in ranked if quality[i]>1e-6]
    if len(eligible)<3:raise ValueError('至少需要三张有可靠月面纹理的照片；请检查对焦、噪声、曝光与主体占比')
    automatic=reference_index==-1
    if automatic:reference_index=eligible[0]
    if reference_index not in eligible:raise ValueError('所选月面参考帧缺少可靠纹理，请重新选择')
    pool_size=min(len(eligible),max(3,math.ceil(len(images)*fraction)))
    # A global scalar can discard every frame which is sharper on the less
    # textured half of the Moon. Rank by complementary coarse detail coverage
    # of frames that actually passed registration; a rejected frame must not
    # consume an observation slot or suppress another frame's detail score.
    regions=np.asarray([p['regional_detail_scores'] for p in profiles])
    normalized=regions/np.maximum(regions[eligible].max(axis=0),1e-12)
    remaining=[i for i in eligible if i!=reference_index]
    best=normalized[reference_index].copy()
    reference=images[reference_index];h,w=reference.shape[:2]
    aligned=[];masks=[];transforms=[];retained=[];rejected=[]
    ref_gray=cv2.GaussianBlur(cv2.cvtColor(reference,cv2.COLOR_BGR2GRAY),(5,5),1.)
    while len(retained)<pool_size and (not retained or remaining):
        if not retained:index=reference_index
        else:
            index=max(remaining,key=lambda i:float(np.maximum(normalized[i]-best,0).sum()))
            remaining.remove(index)
        checkpoint('月面全局平移与有效区域')
        matrix=np.float32([[1,0,0],[0,1,0]])
        info={'index':index,'dx':0.,'dy':0.,'coverage':1.}
        if auto_align and index!=reference_index:
            try:matrix=_estimate_phase_motion(reference,images[index])
            except (WorkflowError,cv2.error):
                rejected.append({'index':index,'reason':'global translation unavailable'});continue
            result,mask=_warp_with_mask(images[index],matrix,(w,h),inverse=False)
            coverage=float((mask>0).mean())
            current=cv2.GaussianBlur(cv2.cvtColor(images[index],cv2.COLOR_BGR2GRAY),(5,5),1.)
            shifted=cv2.GaussianBlur(cv2.cvtColor(result,cv2.COLOR_BGR2GRAY),(5,5),1.)
            valid=(mask>0)&(ref_gray>28)&(ref_gray<248)
            before=_correlation(ref_gray,current,valid);after=_correlation(ref_gray,shifted,valid)
            if coverage<.7 or after<.15 or after+1e-4<before:
                rejected.append({'index':index,'reason':'global translation failed coverage/correlation',
                    'coverage':coverage,'correlation_before':before,'correlation_after':after});continue
            info.update({'dx':float(matrix[0,2]),'dy':float(matrix[1,2]),'coverage':coverage,
                'correlation_before':before,'correlation_after':after})
        else:
            result=images[index];mask=np.full((h,w),255,np.uint8)
        aligned.append(result);masks.append(mask);transforms.append(info);retained.append(index)
        np.maximum(best,normalized[index],out=best)
    if auto_crop and auto_align:
        aligned,rect=_crop_to_intersection(aligned,masks)
        x,y,cw,ch=rect;masks=[m[y:y+ch,x:x+cw] for m in masks]
    else:rect=None
    h,w=aligned[0].shape[:2]
    tile=min(max(tile_size,math.ceil(max(h,w)/14)),h,w);stride=max(24,tile//2)
    ys=list(range(0,max(1,h-tile+1),stride));xs=list(range(0,max(1,w-tile+1),stride))
    if ys[-1]!=h-tile:ys.append(h-tile)
    if xs[-1]!=w-tile:xs.append(w-tile)
    boxes=[(x,y) for y in ys for x in xs]
    local_scores=np.zeros((len(aligned),len(boxes)),np.float32)
    # Retain a small region table, not a float score map for every full frame.
    for k,index in enumerate(retained):
        checkpoint('月面局部质量积分')
        energy,_=_detail_profile(images[index])
        info=transforms[k]
        if info['dx'] or info['dy']:
            energy=cv2.warpAffine(energy,np.float32([[1,0,info['dx']],[0,1,info['dy']]]),
                (images[index].shape[1],images[index].shape[0]),flags=cv2.INTER_LINEAR)
        if rect is not None:
            rx,ry,cw,ch=rect;energy=energy[ry:ry+ch,rx:rx+cw]
        energy[masks[k]==0]=0
        integral=cv2.integral(energy,sdepth=cv2.CV_64F)
        for j,(x,y) in enumerate(boxes):
            local_scores[k,j]=(integral[y+tile,x+tile]-integral[y,x+tile]
                -integral[y+tile,x]+integral[y,x])/(tile*tile)
    variances=np.asarray([profiles[i]['noise_sigma_gray_codes']**2+4 for i in retained])
    frame_weights=variances.min()/variances
    output=np.zeros((h,w,3),np.float32);cover=np.zeros((h,w),np.float32)
    support=np.zeros((h,w),np.float32);windows=np.zeros((h,w),np.float32)
    selections=np.zeros(len(aligned),np.int32);refined=0;attempted=0;declined=0;accepted=0
    regions=[];wy=np.maximum(np.hanning(tile).astype(np.float32),.08);weight=np.outer(wy,wy)
    hann=cv2.createHanningWindow((tile,tile),cv2.CV_32F)
    gray_ref=cv2.cvtColor(aligned[0],cv2.COLOR_BGR2GRAY).astype(np.float32)
    count=min(len(aligned),max(2,math.ceil(len(aligned)*local_keep)))
    for j,(x,y) in enumerate(boxes):
        checkpoint('月面局部筛帧与真实像素精配准')
        local=local_scores[:,j];textured=bool(local.max()>1e-6)
        if textured:
            selected=np.argsort(-local,kind='stable')[:count]
            selected=selected[local[selected]>=max(1e-6,float(local.max())*.2)]
        else:selected=np.arange(count)
        patch_sum=np.zeros((tile,tile,3),np.float32);denom=np.zeros((tile,tile),np.float32)
        counts=np.zeros((tile,tile),np.float32);ref_patch=gray_ref[y:y+tile,x:x+tile]
        shifts=[]
        for index in selected:
            checkpoint('融合月面局部候选')
            index=int(index);selections[index]+=1
            frame=aligned[index][y:y+tile,x:x+tile];valid=masks[index][y:y+tile,x:x+tile]>0
            if local_align and index and textured and local[index]>1e-6:
                attempted+=1
                moving=cv2.cvtColor(frame,cv2.COLOR_BGR2GRAY).astype(np.float32)
                (dx,dy),response=cv2.phaseCorrelate(ref_patch.copy(),moving.copy(),hann)
                limit=min(5.,tile*.065)
                if np.isfinite([dx,dy,response]).all() and response>.12 and max(abs(dx),abs(dy))<=limit:
                    candidate,candidate_valid=_context_patch(aligned[index],masks[index],x,y,tile,dx,dy)
                    common=valid&candidate_valid
                    a=cv2.GaussianBlur(ref_patch,(5,5),.8)
                    b=cv2.GaussianBlur(moving,(5,5),.8)
                    c=cv2.GaussianBlur(cv2.cvtColor(candidate,cv2.COLOR_BGR2GRAY).astype(np.float32),(5,5),.8)
                    before=_correlation(a,b,common);after=_correlation(a,c,common)
                    if after>=.15 and after>=before+1e-4 and max(abs(dx),abs(dy))>=.25:
                        frame=candidate;valid=candidate_valid;refined+=1
                        shifts.append({'index':retained[index],'dx':float(dx),'dy':float(dy),
                            'response':float(response),'correlation_before':before,'correlation_after':after})
                    else:declined+=1
                else:declined+=1
            effective=valid.astype(np.float32)*frame_weights[index]
            patch_sum+=frame.astype(np.float32)*effective[...,None];denom+=effective;counts+=valid
        output[y:y+tile,x:x+tile]+=patch_sum*weight[...,None]
        cover[y:y+tile,x:x+tile]+=denom*weight
        support[y:y+tile,x:x+tile]+=counts*weight;windows[y:y+tile,x:x+tile]+=weight
        accepted+=len(selected)
        regions.append({'rect':[x,y,tile,tile],'selected_frames':[retained[int(i)] for i in selected],
            'best_frame':retained[int(selected[0])],'has_reliable_detail':textured,'local_shifts':shifts})
    result=aligned[0].copy();valid_mask=np.empty((h,w),np.uint8);count_map=np.empty((h,w),np.uint16)
    for y in range(0,h,128):
        checkpoint('保存月面有效融合像素')
        end=min(h,y+128);valid=cover[y:end]>0
        result[y:end][valid]=np.uint8(np.clip(output[y:end][valid]/cover[y:end][valid,None]+.5,0,255))
        count_map[y:end]=np.uint16(np.clip(support[y:end]/np.maximum(windows[y:end],1e-6)*256+.5,0,200*256))
        valid_mask[y:end]=np.uint8(valid)*255
    warnings=[]
    if rejected:warnings.append('部分候选全局平移未通过相关性/有效区域检查，未参与堆栈。')
    if len(aligned)<3:warnings.append('配准后有效帧不足三张，请检查筛帧和参考；当前结果不保证多帧收益。')
    report={'algorithm':'noise-corrected-lunar-local-valid-mean-v2','input_frames':len(images),
        'selected_frames':retained,'reference_index':reference_index,'reference_selection':'automatic' if automatic else 'selected',
        'sharpness_scores':quality.tolist(),'frame_profiles':profiles,'frame_weights':frame_weights.tolist(),
        'global_selection':'reference plus complementary normalized 4x4 native detail coverage; only registered frames consume the quota',
        'requested_pool_size':pool_size,
        'excluded_frames':[i for i in range(len(images)) if i not in eligible],'rejected_alignment':rejected,
        'tile_size':tile,'requested_tile_size':tile_size,'local_keep':local_keep,'local_align':bool(local_align),
        'local_quality_floor_ratio':.2,
        'patches':len(boxes),'selected_patch_contributions':accepted,'refined_local_shifts':refined,
        'local_alignment_attempts':attempted,'declined_local_shifts':declined,
        'contributions_by_frame':{str(retained[i]):int(v) for i,v in enumerate(selections)},
        'global_transforms':transforms,'crop_rect':rect,'regions':regions,'warnings':warnings,
        'quality_model':'mean positive second-derivative energy minus 2x estimated gray noise response, within eroded lunar intensity mask',
        'noise_model':'native masked mixed-derivative MAD; gray code proxy, not camera calibration',
        'blend_model':'inverse (gray noise variance + 4), valid-pixel weighted overlap-add; no mirrored local pixels',
        'support_encoding':'uint16 / 256: window-averaged valid candidate count, not unique sources or independent observations',
        'unsupported_fraction':float((valid_mask==0).mean()),'working_space':'8-bit display BGR',
        'memory_policy':'one quality map and integral at a time; regional tables; uint8 aligned frames',
        'limit':'compressed/correlated noise and low-SNR texture can bias ranking; translation only, not deformable turbulence or RAW reconstruction'}
    if return_diagnostics:return result,report,aligned[0],count_map,valid_mask
    return result,report
