"""Rotation-model panoramas with selectable projection and blender validity.

Uses OpenCV's public camera/seam/exposure/multiband APIs. The sequence follows
OpenCV's stitching tutorial and Stitcher (Apache-2.0), independently orchestrated
here so validity and camera parameters are available instead of inferred from
pixel brightness. See docs/quality/PANORAMA_PROJECTION_20261107.md.
"""
from __future__ import annotations

import cv2
import numpy as np

from .task_control import checkpoint


def _intrinsics(camera, aspect):
    K=np.asarray(camera.K(),np.float64).copy()
    K[0,0]*=aspect;K[0,2]*=aspect;K[1,1]*=aspect;K[1,2]*=aspect
    return K.astype(np.float32)


def estimate_cameras(images, confidence=1.):
    checkpoint('全景相机估计与束调整')
    stitcher=cv2.Stitcher_create(cv2.Stitcher_PANORAMA)
    stitcher.setPanoConfidenceThresh(float(confidence))
    status=stitcher.estimateTransform(images)
    component=[int(i) for i in stitcher.component()] if status==cv2.Stitcher_OK else []
    if status!=cv2.Stitcher_OK or sorted(component)!=list(range(len(images))):
        # The built-in ORB matcher can drop overlapping views with differing
        # scale/rotation. Recover with scale-invariant descriptors, retaining
        # the same rotating-camera model and requiring every source view.
        try:
            cameras,work_scale=_sift_cameras(images,confidence)
            return None,cameras,list(range(len(images))),work_scale
        except (cv2.error,ValueError) as exc:
            if status!=cv2.Stitcher_OK:
                raise ValueError(f'无法拼接全景，OpenCV 相机估计状态码 {status}；SIFT 重试：{exc}') from exc
            missing=sorted(set(range(len(images)))-set(component))
            raise ValueError('全景相机估计未包含全部照片（遗漏序号：'+', '.join(str(i+1) for i in missing)+'）；SIFT 重试：'+str(exc)) from exc
    cameras=list(stitcher.cameras())
    work_scale=float(stitcher.workScale())
    if not cameras or not np.isfinite(work_scale) or work_scale<=0:
        raise ValueError('全景相机参数无效')
    return stitcher,cameras,component,work_scale


def _sift_cameras(images,confidence):
    """Bounded-resolution SIFT recovery using OpenCV's public detail API."""
    scale=min(1.,np.sqrt(600_000/max(im.shape[0]*im.shape[1] for im in images)))
    finder=cv2.SIFT_create(nfeatures=5000)
    features=[]
    for i,image in enumerate(images):
        checkpoint(f'全景精细特征匹配 {i+1}/{len(images)}')
        working=cv2.resize(image,None,fx=scale,fy=scale,interpolation=cv2.INTER_AREA) if scale<1 else image
        feature=cv2.detail.computeImageFeatures2(finder,working)
        if len(feature.keypoints)<12:
            raise ValueError(f'第 {i+1} 张照片纹理不足')
        features.append(feature)
    matcher=cv2.detail.BestOf2NearestMatcher_create(False,.5)
    try:
        matches=matcher.apply2(features)
    finally:
        matcher.collectGarbage()
    component=cv2.detail.leaveBiggestComponent(features,matches,float(confidence))
    if sorted(int(i) for i in component)!=list(range(len(images))):
        missing=sorted(set(range(len(images)))-set(int(i) for i in component))
        raise ValueError('精细匹配未连接全部照片（遗漏序号：'+', '.join(str(i+1) for i in missing)+'）')
    checkpoint('全景精细相机估计')
    success,cameras=cv2.detail_HomographyBasedEstimator().apply(features,matches,None)
    if not success:raise ValueError('精细相机估计失败')
    for camera in cameras:camera.R=camera.R.astype(np.float32)
    adjuster=cv2.detail_BundleAdjusterRay();adjuster.setConfThresh(float(confidence))
    adjuster.setRefinementMask(np.uint8([[1,1,1],[0,1,1],[0,0,0]]))
    success,cameras=adjuster.apply(features,matches,cameras)
    if not success:raise ValueError('精细相机束调整失败')
    rotations=cv2.detail.waveCorrect([c.R for c in cameras],cv2.detail.WAVE_CORRECT_HORIZ)
    for camera,rotation in zip(cameras,rotations):
        camera.R=rotation
        if not np.isfinite(camera.K()).all() or not np.isfinite(rotation).all() or camera.focal<=0:
            raise ValueError('精细相机参数无效')
    return list(cameras),float(scale)


PROJECTIONS={'spherical','cylindrical','plane'}


def _warper(cameras, work_scale, scale, projection='spherical'):
    if projection not in PROJECTIONS:raise ValueError('全景投影必须为spherical/cylindrical/plane')
    focals=sorted(float(c.focal) for c in cameras)
    # Stitcher uses a float median before applying composition/seam scale.
    mid=len(focals)//2
    focal=np.float32(focals[mid]) if len(focals)%2 else np.float32(focals[mid-1]+focals[mid])*.5
    return cv2.PyRotationWarper(projection,float(np.float32(focal*(scale/work_scale))))


def projection_layout(images,cameras,work_scale,*,projection='spherical'):
    warper=_warper(cameras,work_scale,1.,projection)
    rois=[]
    for image,camera in zip(images,cameras):
        checkpoint('全景投影范围检查')
        K=_intrinsics(camera,1/work_scale)
        if not np.isfinite(K).all() or not np.isfinite(camera.R).all() or camera.focal<=0:
            raise ValueError('全景相机参数包含无效数值')
        if projection=='plane':
            h,w=image.shape[:2]
            corners=np.float64([[0,0,1],[w-1,0,1],[0,h-1,1],[w-1,h-1,1]])
            rays=corners@np.linalg.inv(K.astype(np.float64)).T@np.asarray(camera.R,np.float64).T
            if np.any(rays[:,2]<=0):
                raise ValueError('平面投影视角跨越投影平面地平线，请选择圆柱或球面投影')
        roi=warper.warpRoi(image.shape[1::-1],K,np.asarray(camera.R,np.float32))
        if min(roi[2:])<=0:
            raise ValueError('全景投影没有有效范围')
        rois.append(tuple(int(v) for v in roi))
    left=min(r[0] for r in rois);top=min(r[1] for r in rois)
    right=max(r[0]+r[2] for r in rois);bottom=max(r[1]+r[3] for r in rois)
    width,height=right-left,bottom-top
    # The blend pyramid, accumulation and output each need canvas-sized buffers.
    import psutil
    required=width*height*64+max(r[2]*r[3] for r in rois)*24
    if width*height>100_000_000 or required>psutil.virtual_memory().available*.65:
        raise ValueError('全景投影画布或融合内存过大，请降低输入边长或拆分视角')
    return warper,rois,(left,top,width,height),required


def compose_panorama(images,cameras,work_scale,*,layout=None,projection='spherical'):
    """Reuse estimated cameras, match native Stitcher defaults, expose mask.

    Low-resolution seam estimation is separate from full-resolution sequential
    warping/feeding; no list of full-resolution warped RGB frames is retained.
    """
    if len(images)!=len(cameras) or len(images)<2:
        raise ValueError('全景照片与相机参数数量不匹配')
    full_warper,rois,canvas,estimated_bytes=layout or projection_layout(images,cameras,work_scale,projection=projection)
    seam_scale=min(1.,np.sqrt(100_000/(images[0].shape[0]*images[0].shape[1])))
    seam_warper=_warper(cameras,work_scale,seam_scale,projection)
    seam_images=[];seam_masks=[];corners=[]
    for i,(image,camera) in enumerate(zip(images,cameras)):
        checkpoint(f'全景接缝预览 {i+1}/{len(images)}')
        small=cv2.resize(image,None,fx=seam_scale,fy=seam_scale,interpolation=cv2.INTER_LINEAR_EXACT)
        K=_intrinsics(camera,seam_scale/work_scale);R=np.asarray(camera.R,np.float32)
        corner,warped=seam_warper.warp(small,K,R,cv2.INTER_LINEAR,cv2.BORDER_REFLECT)
        _,mask=seam_warper.warp(np.full(small.shape[:2],255,np.uint8),K,R,cv2.INTER_NEAREST,cv2.BORDER_CONSTANT)
        seam_images.append(warped);seam_masks.append(cv2.UMat(mask));corners.append(corner)
    compensator=cv2.detail.BlocksGainCompensator()
    compensator.feed(corners,seam_images,seam_masks)
    for i in range(len(images)):
        compensator.apply(i,corners[i],seam_images[i],seam_masks[i])
    seam_finder=cv2.detail.GraphCutSeamFinder('COST_COLOR')
    checkpoint('全景图割接缝')
    seam_finder.find([cv2.UMat(im.astype(np.float32)) for im in seam_images],corners,seam_masks)
    del seam_images,seam_finder
    blender=cv2.detail.MultiBandBlender()
    blender.prepare(canvas)
    camera_report=[]
    for i,(image,camera,roi) in enumerate(zip(images,cameras,rois)):
        checkpoint(f'全景投影与多频带融合 {i+1}/{len(images)}')
        K=_intrinsics(camera,1/work_scale);R=np.asarray(camera.R,np.float32)
        corner,warped=full_warper.warp(image,K,R,cv2.INTER_LINEAR,cv2.BORDER_REFLECT)
        _,mask=full_warper.warp(np.full(image.shape[:2],255,np.uint8),K,R,cv2.INTER_NEAREST,cv2.BORDER_CONSTANT)
        compensator.apply(i,corner,warped,mask)
        seam=cv2.dilate(seam_masks[i].get(),None)
        seam=cv2.resize(seam,mask.shape[1::-1],interpolation=cv2.INTER_LINEAR_EXACT)
        mask=cv2.bitwise_and(mask,seam)
        blender.feed(warped.astype(np.int16),mask,corner)
        camera_report.append({'input_index':i,'K_full':K.tolist(),'rotation':R.tolist(),
                              'source_size':list(image.shape[1::-1]),'projected_rect':list(roi)})
        del warped,mask,seam
    del seam_masks,compensator
    checkpoint('全景多频带重建')
    merged,valid=blender.blend(None,None)
    result=np.uint8(np.clip(merged,0,255));del merged,blender
    valid=np.uint8(valid>0)*255
    if result.shape[:2]!=valid.shape or result.shape[1::-1]!=canvas[2:]:
        raise ValueError('全景融合结果与有效区域尺寸不一致')
    report={'pipeline':'opencv-rotation-graphcut-multiband-v2','projection':projection,
            'validity':'actual MultiBandBlender result mask; independent of pixel brightness',
            'working_precision':'8-bit sRGB inputs, signed 16-bit blend feed',
            'work_scale':work_scale,'seam_scale':float(seam_scale),'canvas_rect':list(canvas),
            'cameras':camera_report,'valid_fraction':float(np.count_nonzero(valid)/valid.size),
            'estimated_workspace_bytes':estimated_bytes,
            'memory_policy':'low-resolution seam frames; full-resolution warp/feed one frame at a time',
            'limitations':'Rotating-camera model; strong parallax, moving subjects and lens distortion require inspection.'}
    return result,valid,report
