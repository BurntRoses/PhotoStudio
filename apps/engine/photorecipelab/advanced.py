"""Opt-in preprocessing, transparent culling and limited deblurring tools.

An optional learned restoration backend may alter fine detail. Outputs carry
quality metadata so users can inspect registration and editing outcomes.
"""
from __future__ import annotations

import csv
import io
import json
import math
import zipfile
from pathlib import Path

import cv2
import numpy as np


def _get_ops():
    from . import operations as ops
    return ops


def _norm_correlation(a: np.ndarray, b: np.ndarray, valid: np.ndarray) -> float:
    valid = np.uint8((valid > 0) & (a.max(axis=2) < 250) & (b.max(axis=2) < 250)) * 255
    a = cv2.cvtColor(a, cv2.COLOR_BGR2GRAY)
    b = cv2.cvtColor(b, cv2.COLOR_BGR2GRAY)
    if max(a.shape) > 700:
        f = 700 / max(a.shape)
        sz = (max(2, int(a.shape[1]*f)), max(2, int(a.shape[0]*f)))
        a = cv2.resize(a, sz, interpolation=cv2.INTER_AREA)
        b = cv2.resize(b, sz, interpolation=cv2.INTER_AREA)
        # A resized score pixel may mix several native inputs. Nearest masks
        # used to admit warped zero borders into otherwise valid samples,
        # penalizing a geometrically exact alignment. Require full support in
        # the same area footprint used by the analysis images.
        support = cv2.resize(valid.astype(np.float32)/255., sz, interpolation=cv2.INTER_AREA)
        valid = np.uint8(support >= 1-1e-6)*255
    # Clipped highlights and black floors carry no geometric information.
    # A bracket can otherwise fail solely because its brightest frame clips
    # a much larger area, even when its remaining texture is well aligned.
    mask = (valid > 0) & (a > 5) & (a < 250) & (b > 5) & (b < 250)
    if np.count_nonzero(mask) < 200:
        return -1.0
    aa = a[mask].astype(np.float32); bb = b[mask].astype(np.float32)
    aa -= aa.mean(); bb -= bb.mean()
    den = np.linalg.norm(aa) * np.linalg.norm(bb)
    return float(np.dot(aa, bb) / den) if den > 1e-8 else -1.


def _orb_matches(reference: np.ndarray, current: np.ndarray):
    """Measure feature correspondences once for both RANSAC models."""
    ops = _get_ops()
    h, w = reference.shape[:2]
    scale = min(1.0, 1100.0/max(h, w))
    sz = (round(w*scale), round(h*scale))
    gray = lambda im: cv2.resize(cv2.cvtColor(im, cv2.COLOR_BGR2GRAY), sz)
    orb = cv2.ORB_create(nfeatures=2600, fastThreshold=9)
    a, da = orb.detectAndCompute(gray(reference), None)
    b, db = orb.detectAndCompute(gray(current), None)
    if da is None or db is None or len(a) < 15 or len(b) < 15:
        raise ops.WorkflowError('特征点不足，不能可靠对齐')
    matcher = cv2.BFMatcher(cv2.NORM_HAMMING)
    pairs = matcher.knnMatch(db, da, k=2)
    good = [pair[0] for pair in pairs if len(pair) == 2 and pair[0].distance < .73*pair[1].distance]
    if len(good) < 12:
        raise ops.WorkflowError('重叠特征不足，不能可靠对齐')
    src = np.float32([b[m.queryIdx].pt for m in good]).reshape(-1,1,2)
    dst = np.float32([a[m.trainIdx].pt for m in good]).reshape(-1,1,2)
    return src, dst, scale


def _orb_transform(reference: np.ndarray, current: np.ndarray, *, affine: bool = False, matches=None):
    """Return forward affine from current to reference after RANSAC checks."""
    ops = _get_ops()
    h, w = reference.shape[:2]
    src, dst, scale = _orb_matches(reference, current) if matches is None else matches
    estimate = cv2.estimateAffine2D if affine else cv2.estimateAffinePartial2D
    matrix, mask = estimate(src, dst, method=cv2.RANSAC, ransacReprojThreshold=3.5, maxIters=2200)
    if matrix is None or mask is None or mask.sum() < 10 or mask.sum()/len(src) < .35:
        raise ops.WorkflowError('特征配准内点不足')
    matrix = matrix.astype(np.float32)
    singular = np.linalg.svd(matrix[:, :2], compute_uv=False)
    angle = math.degrees(math.atan2(float(matrix[1,0]), float(matrix[0,0])))
    if (not np.isfinite(matrix).all() or np.linalg.det(matrix[:, :2]) <= 0
            or singular.min() <= .85 or singular.max() >= 1.15
            or singular.max()/singular.min() > 1.12 or abs(angle) > 18):
        raise ops.WorkflowError('视角或焦距变化过大，超出平面序列配准范围')
    matrix[:,2] /= scale
    if max(abs(matrix[0,2]) / w, abs(matrix[1,2]) / h) > .42:
        raise ops.WorkflowError('画面重叠过少，无法安全裁剪')
    return matrix, int(mask.sum())


def _align_pair(ref: np.ndarray, cur: np.ndarray, method: str):
    ops = _get_ops()
    h,w = ref.shape[:2]
    full = np.full((h,w), 255, np.uint8)
    before = _norm_correlation(ref,cur,full)
    # A smooth background can conceal several pixels of subject movement in
    # luminance correlation. Exact bytes are the only unmeasured bypass.
    if before >= .995 and cv2.norm(ref,cur,cv2.NORM_INF) == 0:
        return cur.copy(), full, {'method':'identity','similarity_before':round(before,4),
            'similarity_after':round(before,4),'coverage':1.0,'inliers':0,
            'quality':'high','needs_review':False,'transform_inverse':False,'transform':[[1.,0.,0.],[0.,1.,0.]]}
    failures = []
    if before >= .995 and method in {'auto','ecc'}:
        from .registration_identity import estimate
        try:
            matrix, evidence = estimate(ref,cur)
            if evidence['identity_displacement_px'] <= .15:
                return cur.copy(), full, {'method':'identity','similarity_before':round(before,4),
                    'similarity_after':round(before,4),'coverage':1.0,'inliers':0,
                    'quality':'high','needs_review':False,'transform_inverse':False,
                    'transform':[[1.,0.,0.],[0.,1.,0.]],**evidence}
            result,mask = ops._warp_with_mask(cur,matrix,(w,h),inverse=True)
            corr = _norm_correlation(ref,result,mask)
            coverage = float((mask>0).mean())
            if corr < before-.002:
                raise ValueError('高相似度照片的配准结果退步')
            from .registration_quality import assess_registration
            quality = assess_registration(before,corr,coverage)
            return result,mask,{'method':'detail_ecc','similarity_before':round(before,4),
                'similarity_after':round(corr,4),'coverage':round(coverage,4),'inliers':0,
                **quality,'transform_inverse':True,'transform':matrix.astype(float).tolist(),**evidence}
        except (ValueError,cv2.error) as exc:
            failures.append('identity: '+str(exc)[:85])
            result = mask = None
    from .registration_quality import assess_registration
    matches = None
    chosen = None
    chosen_quality = None
    chosen_score = -float('inf')
    has_candidates = False
    quality_failures = []
    for kind in (['ecc','orb','orb_affine'] if method == 'auto' else [method]):
        try:
            if kind == 'ecc':
                matrix = ops._estimate_ecc_motion(ref, cur)
                result,mask = ops._warp_with_mask(cur,matrix,(w,h),inverse=True)
                inliers = 0
            else:
                # A bounded affine candidate covers small skew and focus breathing.
                # Keep the simpler candidate unless its measured score improves.
                if matches is None:
                    matches = _orb_matches(ref,cur)
                matrix,inliers = _orb_transform(ref,cur,affine=kind == 'orb_affine',matches=matches)
                # Clipped brackets may lack a complete blur footprint for the
                # detail fit. A measured RANSAC similarity is also sufficient
                # to preserve a pose whose native corners barely move.
                if before >= .995 and inliers >= 30:
                    from .registration_identity import corner_displacement
                    maximum = corner_displacement(matrix,ref.shape)
                    if maximum <= .15:
                        return cur.copy(),full,{'method':'identity','similarity_before':round(before,4),
                            'similarity_after':round(before,4),'coverage':1.0,'inliers':inliers,
                            'quality':'high','needs_review':False,'transform_inverse':False,
                            'transform':[[1.,0.,0.],[0.,1.,0.]],
                            'geometry_check':'RANSAC >=30 inliers; maximum native corner displacement <=0.15 pixels',
                            'identity_displacement_px':maximum}
                result,mask = ops._warp_with_mask(cur,matrix,(w,h),inverse=False)
            coverage = float((mask>0).mean())
            corr = _norm_correlation(ref,result,mask)
            if before >= .995 and corr < before-.002:
                failures.append(f'{kind}: 高相似度照片的配准结果退步')
                continue
            if coverage < .45 or corr < .1:
                failures.append(f'{kind}: 匹配质量低')
                continue
            has_candidates = True
            try:
                quality = assess_registration(before,corr,coverage)
            except ValueError as exc:
                # A fixed-camera bracket may already align but have low
                # correlation because of clipping/colour response. Preserve
                # the independently measured near-identity RANSAC exception.
                near_identity = (inliers >= 30 and coverage > .95 and corr >= .55
                    and corr >= before-.02
                    and np.max(np.abs(matrix[:, :2]-np.eye(2))) < .01
                    and np.max(np.abs(matrix[:, 2])) < min(h,w)*.01)
                if not near_identity:
                    quality_failures.append(str(exc))
                    continue
                quality = {'quality':'review','improvement':round(corr-before,4),
                           'needs_review':True,'geometry_check':'RANSAC near-identity; exposure response differs'}
            score = corr+.04*coverage-(.003 if kind == 'orb_affine' else 0)
            if chosen is None or score > chosen_score:
                chosen = (corr,coverage,kind,result,mask,matrix,inliers)
                chosen_quality,chosen_score = quality,score
        except (ops.WorkflowError, cv2.error) as exc:
            failures.append(f'{kind}: {str(exc)[:85]}')
        finally:
            # Only the best accepted pixels survive into the next fit, even
            # when a warp or its quality check failed midway.
            result = mask = None
    if not has_candidates:
        raise ops.WorkflowError('无法建立可靠的平面配准：'+'；'.join(failures))
    if chosen is None:
        raise ops.WorkflowError('配准未通过质量检查：'+'；'.join(dict.fromkeys(failures+quality_failures)))
    quality = chosen_quality
    corr,coverage,kind,result,mask,matrix,inliers = chosen
    return result,mask,{'method':kind,'similarity_before':round(before,4), 'similarity_after':round(corr,4),
                        'coverage':round(coverage,4),'inliers':inliers, **quality,
                        'transform_inverse':kind == 'ecc',
                        'transform':matrix.astype(float).tolist()}


def _overlay(a,b):
    return cv2.addWeighted(a,.5,b,.5,0)


def _heatmap(a,b):
    diff=cv2.cvtColor(cv2.absdiff(a,b),cv2.COLOR_BGR2GRAY)
    return cv2.applyColorMap(diff,cv2.COLORMAP_TURBO)


def register_sequence(paths:list[Path], dest:Path, max_edge:int=1600, *, algorithm:str='auto', auto_crop:bool=True, size_match:bool=True, review_artifacts:bool=False, reference_index:int|None=None, local_refine:bool=False):
    ops=_get_ops()
    if len(paths) < 2: raise ops.WorkflowError('配准至少需要两张照片')
    if algorithm not in {'auto','ecc','orb','none'}: raise ops.WorkflowError('未知配准方法')
    if local_refine and algorithm=='none':raise ops.WorkflowError('局部连拍修正需要先启用全局配准')
    if len(paths)>120: raise ops.WorkflowError('独立配准暂限 120 张；请先分批处理')
    ops._enforce_burst_memory_budget(paths,max_edge,limit_pixels=70_000_000)
    images=[]
    for p in paths:
        im=ops.read_image(p,max_edge)
        if np.prod(im.shape[:2])*len(paths)>70_000_000:
            raise ops.WorkflowError('配准照片总像素过大，请选择 1600 px 或分批执行')
        images.append(im)
    if size_match: images,details=ops._normalize_image_sizes(images)
    else: ops._check_same_shape(images);details={}
    center=len(images)//2 if reference_index is None else reference_index
    if isinstance(center,bool) or not isinstance(center,int) or not 0 <= center < len(images):
        raise ops.WorkflowError('参考帧序号超出输入范围')
    details['reference_index']=center
    details['alignment_enabled']=algorithm != 'none'
    details['local_refinement']=bool(local_refine)
    ref=images[center]
    h,w=ref.shape[:2]
    aligned=[]; masks=[]; report=[]
    for i,im in enumerate(images):
        ops.checkpoint(f'配准 {i + 1}/{len(images)}')
        if i==center or algorithm == 'none':
            out,mask=im,np.full((h,w),255,np.uint8)
            r={'method':'reference' if i==center else 'camera-fixed','similarity_before':1.,'similarity_after':1.,'coverage':1.,'inliers':0, 'needs_review':False,'transform_inverse':False,'transform':[[1,0,0],[0,1,0]]}
        else:
            out,mask,r=_align_pair(ref,im,algorithm)
            if local_refine:
                from .burst_registration import refine_pair
                try:out,mask,local=refine_pair(ref,im,out,mask,r)
                except (ValueError,cv2.error) as exc:raise ops.WorkflowError('局部连拍配准失败：'+str(exc)) from exc
                r['local_refinement']=local
                r['transform_scope']='global affine only; local residual baked into frozen pixels and valid mask'
                r['similarity_after_local']=round(_norm_correlation(ref,out,mask),4)
                r['coverage_after_local']=float(np.count_nonzero(mask)/mask.size)
                if local.get('corrected_native_fraction',0)>0:
                    r.update(quality='review',needs_review=True)
        aligned.append(out);masks.append(mask);report.append({'frame':i,'filename':paths[i].name,**r})
    review_outputs = []
    if review_artifacts:
        # Keep full registered frames until the user separately confirms a crop.
        common = np.uint8(np.logical_and.reduce([m > 0 for m in masks])) * 255
        ops._write(dest/'common_valid_mask.png',common)
        if algorithm != 'none':
            # Per-frame support lets a reviewed exclusion recover usable field
            # of view without estimating geometry or sampling RGB a second time.
            (dest/'valid_masks').mkdir(exist_ok=True)
            for i, mask in enumerate(masks):
                ops._write(dest/'valid_masks'/f'{i:04d}.png',mask)
            review_outputs.extend(f'valid_masks/{i:04d}.png' for i in range(len(masks)))
        try:
            _, proposed = ops._crop_to_intersection([ref], [common])
        except ops.WorkflowError:
            proposed = None
        details.update(proposed_crop_rect=proposed, registered_size=[w,h],
                       common_valid_fraction=round(float((common>0).mean()),6))
        review_outputs.append('common_valid_mask.png')
    if auto_crop:
        aligned,crop_rect=ops._crop_to_intersection(aligned,masks)
        x,y,cw,ch=crop_rect
        original=[im[y:y+ch,x:x+cw] for im in images]
        details['crop_rect']=crop_rect
    else:
        original=images
    # Validate that the registered stack yields one common image size.
    target=dest/'aligned';target.mkdir(parents=True,exist_ok=True)
    for i,img in enumerate(aligned): ops._write(target/f'{i:04d}.png',img)
    if review_artifacts:
        review_outputs.extend(f'aligned/{i:04d}.png' for i in range(len(aligned)))
    ops._write(dest/'reference.png',original[center])
    example=next((i for i in range(len(images)) if i!=center),0)
    ops._write(dest/'unaligned_example.png',original[example])
    ops._write(dest/'before_overlay.png',_overlay(original[center],original[example]))
    ops._write(dest/'after_overlay.png',_overlay(aligned[center],aligned[example]))
    ops._write(dest/'difference_heatmap.png',_heatmap(aligned[center],aligned[example]))
    ops._write(dest/'aligned_example.png',aligned[example])
    (dest/'registration_report.json').write_text(json.dumps({'reference_index':center,'source_count':len(paths),'settings':{'algorithm':algorithm,'auto_crop':auto_crop,'size_match':size_match,'local_refine':bool(local_refine)},'geometry':details,'frames':report},ensure_ascii=False,indent=2),encoding='utf8')
    with zipfile.ZipFile(dest/'registered_sequence.zip','w',zipfile.ZIP_DEFLATED) as z:
        for f in sorted(target.glob('*.png')): z.write(f,'aligned/'+f.name)
        z.write(dest/'registration_report.json','registration_report.json')
    return {'outputs':['after_overlay.png','before_overlay.png','difference_heatmap.png','reference.png','aligned_example.png','unaligned_example.png','registration_report.json','registered_sequence.zip',*review_outputs],
            'detail':f'{"已对齐" if algorithm != "none" else "保留固定机位"} {len(paths)} 帧，参考帧 {center+1}；支持透明叠加与差异热图。公共区域裁剪：{"开启" if auto_crop else "关闭"}。',
            'frames':report,'geometry':details,'crop_rect':details.get('crop_rect'),'registration_dir':str(target)}


def _score_frame(img:np.ndarray):
    h,w=img.shape[:2];sz=(min(480,w),min(480,h))
    im=cv2.resize(img,sz,interpolation=cv2.INTER_AREA)
    g=cv2.cvtColor(im,cv2.COLOR_BGR2GRAY)
    # Gradient strength measures detail; noise is penalised by pre-blur.
    sm=cv2.GaussianBlur(g,(3,3),.8)
    sharp=max(0.,float(cv2.Laplacian(sm,cv2.CV_32F).var()))
    exposure=float(np.mean(g)); clip=float(((g<4)|(g>251)).mean())
    thumb=cv2.resize(g,(9,8),interpolation=cv2.INTER_AREA)
    phash=(thumb[:,1:]>thumb[:,:-1]).flatten()
    hist=cv2.calcHist([cv2.cvtColor(im,cv2.COLOR_BGR2HSV)],[0,1],None,[12,8],[0,180,0,256]);cv2.normalize(hist,hist)
    return {'sharpness':sharp,'luma':exposure,'clipped':clip,'hash':phash,'hist':hist}


def cull_images(paths:list[Path], dest:Path, max_edge:int=1600, *, retain:float=.5,
                sensitivity:int=8,region='full',bounds=(.25,.25,.75,.75),stage='export'):
    from .culling_quality import suggest_photo_cull
    try:
        return suggest_photo_cull(paths, dest, retain=retain, sensitivity=sensitivity,
                                  max_edge=max_edge,region=region,bounds=bounds,stage=stage)
    except ValueError as exc:
        from .operations import WorkflowError
        raise WorkflowError(str(exc)) from exc


def deblur_photo(paths:list[Path],dest:Path,max_edge:int=3200,*,mode='conservative',length=7,angle=0.,
                 strength=.65,noise_protect=1.,regularization=.0015,stage='render',
                 restoration_tile=512,restoration_backend='auto',restoration_ensemble='single'):
    """Inspect full-resolution candidates after upstream geometry, then export."""
    from .restoration_quality import restore_luma, motion_psf
    from .restoration_review import save_preview
    ops=_get_ops()
    if stage not in {'render','preview'}:raise ops.WorkflowError('恢复处理阶段无效')
    original=ops.read_image(paths[0],max_edge)
    try:
        if mode=='restormer':
            from .blind_restoration import restore_blind
            result,change,report,gate=restore_blind(original,strength=strength,tile=restoration_tile,
                                                   backend=restoration_backend,ensemble=restoration_ensemble)
        else:
            result,change,report,gate=restore_luma(original,mode=mode,length=length,angle=angle,strength=strength,
                noise_protect=noise_protect,regularization=regularization,return_gate=True)
    except ValueError as exc:raise ops.WorkflowError(str(exc)) from exc
    report.update(phase=stage, dimensions=[original.shape[1],original.shape[0]],max_edge=max_edge,
        decode={'source_extension':paths[0].suffix.lower(),'working_bit_depth':8,'source_bit_depth':'not inferred',
                'raw_settings':'output_bps=8,use_camera_wb=True,no_auto_bright=True' if paths[0].suffix.lower() in ops.RAW_EXTENSIONS else None},
        workflow='single frame; perform compositing and geometry upstream; no alignment, crop or resampling in restoration')
    name='restoration_candidate.png' if stage=='preview' else 'deblurred.png'
    ops._write(dest/name,result)
    ops._write(dest/'change_map.png',change);ops._write(dest/'processing_gate.png',gate)
    (dest/'restoration_report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    preparation=save_preview(dest,original,result,change,gate,
        psf=motion_psf(length,angle) if mode=='motion' and strength else None, review=stage=='preview',
        learned=mode=='restormer')
    files=[name,'before_after.png','change_map.png','processing_gate.png','restoration_report.json','restoration_reference.png']
    if mode=='motion' and strength:files.append('motion_psf.png')
    data={'outputs':files,'detail':'检查原尺寸候选、颜色、细节与边缘伪影；确认后导出相同PNG。'}
    if mode=='restormer':
        data['execution_backend']='PyTorch '+report['backend'] if 'backend' in report else 'source pixel bypass'
    if stage=='preview':
        data['restoration_preparation']=preparation
    return data
