"""Panorama overlap diagnostics and mask-based, colour-independent cropping."""
from __future__ import annotations

import cv2
import numpy as np

from .task_control import checkpoint


def panorama_preflight(images: list[np.ndarray], min_matches: int = 12) -> dict:
    """ORB graph, then bounded SIFT recovery across disconnected components.

    The camera estimator can recover differing scales with SIFT. Its preflight
    must allow the same correspondences through rather than reject the sequence
    solely because ORB's descriptor pyramid did not span a scale difference.
    """
    if len(images) < 2:
        raise ValueError('全景至少需要两张不同视角照片')
    if not 8 <= min_matches <= 80:
        raise ValueError('全景重叠匹配阈值应在 8–80')
    features = []
    for index,img in enumerate(images):
        checkpoint(f'全景纹理检查 {index+1}/{len(images)}')
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        scale = min(1., 850/max(gray.shape))
        if scale != 1:
            gray = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        pts, des = cv2.ORB_create(nfeatures=2200,fastThreshold=12).detectAndCompute(gray, None)
        if des is None or len(pts)<12:
            features.append((None,None))
        else:
            features.append((pts,des))
    # Start with neighbouring imports, then bridge disconnected components.
    # Import adjacency cannot prove missing overlap.
    pair_strategy = 'all-pairs' if len(images) <= 18 else 'nearby-ordered-pairs'
    pairs = ((i, j) for i in range(len(images)) for j in range(i+1, len(images))
             if pair_strategy == 'all-pairs' or j-i <= 3)
    edges=[];evaluated=0;sift_evaluated=0;sift_features={}
    parent=list(range(len(images)));components=len(images)
    def sift(index):
        if index not in sift_features:
            checkpoint(f'全景尺度不变纹理检查 {index+1}/{len(images)}')
            gray=cv2.cvtColor(images[index],cv2.COLOR_BGR2GRAY)
            scale=min(1.,850/max(gray.shape))
            if scale<1:gray=cv2.resize(gray,None,fx=scale,fy=scale,interpolation=cv2.INTER_AREA)
            pts,des=cv2.SIFT_create(nfeatures=3000).detectAndCompute(gray,None)
            sift_features[index]=(pts,des) if des is not None and len(pts)>=12 else (None,None)
        return sift_features[index]
    def root(i):
        while parent[i]!=i:
            parent[i]=parent[parent[i]];i=parent[i]
        return i
    def check(i,j,feature='ORB'):
        nonlocal evaluated,sift_evaluated,components
        if feature=='ORB':
            evaluated+=1
            checkpoint(f'全景重叠检查 {i+1}–{j+1}')
            pi,di=features[i];pj,dj=features[j];norm=cv2.NORM_HAMMING
        else:
            sift_evaluated+=1
            checkpoint(f'全景尺度不变重叠检查 {i+1}–{j+1}')
            pi,di=sift(i);pj,dj=sift(j);norm=cv2.NORM_L2
        if di is None or dj is None:
            return
        pair=cv2.BFMatcher(norm).knnMatch(di,dj,k=2)
        # Match the existing SIFT camera estimator's strict 0.5 distance ratio;
        # broad-scale matching otherwise adds many ambiguous repeated details.
        distance_ratio=.75 if feature=='ORB' else .5
        good=[p[0] for p in pair if len(p)==2 and p[0].distance < distance_ratio*p[1].distance]
        if len(good)<min_matches:
            return
        src=np.float32([pi[m.queryIdx].pt for m in good]).reshape(-1,1,2)
        dst=np.float32([pj[m.trainIdx].pt for m in good]).reshape(-1,1,2)
        H,mask=cv2.findHomography(src,dst,cv2.RANSAC,4.)
        inliers=int(mask.sum()) if mask is not None else 0
        ratio=inliers/max(1,len(good))
        if H is None or inliers < min_matches or ratio < .4:
            return
        selected=mask.ravel()>0
        projected=cv2.perspectiveTransform(src[selected],H)
        error=np.linalg.norm(projected-dst[selected],axis=2).ravel()
        edges.append({'a':i,'b':j,'feature':feature,'matches':len(good),'inliers':inliers,
            'inlier_ratio':round(float(ratio),3),
            'reprojection_median_analysis_px':round(float(np.median(error)),4),
            'reprojection_p95_analysis_px':round(float(np.quantile(error,.95)),4)})
        a,b=root(i),root(j)
        if a!=b:parent[b]=a;components-=1
    for i,j in pairs:check(i,j)
    initial_components=components
    if len(images)>18 and components>1:
        pair_strategy='nearby-then-cross-component'
        for distance in range(4,len(images)):
            for i in range(len(images)-distance):
                j=i+distance
                if root(i)!=root(j) and features[i][1] is not None and features[j][1] is not None:check(i,j)
                if components==1:break
            if components==1:break
    orb_components=components
    sift_budget=min(256,max(32,len(images)*6))
    if components>1:
        for distance in range(1,len(images)):
            for i in range(len(images)-distance):
                j=i+distance
                if root(i)!=root(j):check(i,j,'SIFT')
                if components==1 or sift_evaluated>=sift_budget:break
            if components==1 or sift_evaluated>=sift_budget:break
    seen={i for i in range(len(images)) if root(i)==root(0)}
    return {
        'frames':len(images), 'orb_keypoints':[0 if p is None else len(p) for p,_ in features],
        'valid_overlap_edges':edges, 'connected':len(seen)==len(images),
        'unconnected_indices':sorted(set(range(len(images)))-seen),
        'min_matches':min_matches, 'pair_strategy':pair_strategy,
        'feature_analysis_max_edge':850,
        'pairs_evaluated':evaluated,'initial_components':initial_components,'final_components':components,
        'orb_components':orb_components,
        'sift_keypoints':[0 if sift_features.get(i,(None,None))[0] is None else len(sift_features[i][0]) for i in range(len(images))],
        'sift_pairs_evaluated':sift_evaluated,'sift_pair_budget':sift_budget,
        'sift_recovery':'cross-component only; distance ratio <0.5 matches the SIFT camera estimator; RANSAC keeps the same minimum inliers and inlier ratio as ORB',
        'global_search_scope':'Only pairs joining currently disconnected components; stop once connected. This is not an exhaustive overlap graph.',
        'limitations':'ORB/SIFT overlap graph is a diagnostic, not a calibrated projection or proof that parallax-free panorama stitching will succeed',
    }


def largest_valid_rectangle(mask: np.ndarray):
    """Exact largest axis-aligned rectangle using run-compressed histograms.

    Histogram spans with equal height share a stack entry. Smooth panorama
    boundaries therefore require far fewer Python iterations than pixels.
    Holes/disconnected support are retained; ties prefer the image centre.
    """
    if not isinstance(mask,np.ndarray) or mask.ndim!=2 or not mask.size:
        raise ValueError('全景有效区域必须是非空二维掩膜')
    h,w=mask.shape;heights=np.zeros(w,np.int32)
    best=None;best_area=0;best_distance=float('inf')
    for y,row in enumerate(mask):
        if y%128==0:checkpoint(f'全景有效裁切 {y+1}/{h} 行')
        heights=(heights+1)*(row>0)
        starts=np.r_[0,np.flatnonzero(heights[1:]!=heights[:-1])+1,w]
        stack=[]
        for pos in starts:
            x=int(pos);height=int(heights[x]) if x<w else 0;left=x
            while stack and stack[-1][1]>height:
                left,previous=stack.pop()
                area=previous*(x-left)
                if area>=best_area:
                    top=y+1-previous
                    distance=(2*left+x-left-w)**2+(2*top+previous-h)**2
                    if area>best_area or distance<best_distance:
                        best_area,best_distance=area,distance
                        best=[left,top,x-left,previous]
            if height and (not stack or stack[-1][1]<height):stack.append((left,height))
    return best


def validate_panorama_crop(mask, rect):
    if (not isinstance(rect,(list,tuple)) or len(rect)!=4 or
            any(isinstance(v,bool) or not isinstance(v,(int,np.integer)) for v in rect)):
        raise ValueError('全景裁切需要整数像素坐标 [x,y,width,height]')
    x,y,w,h=rect
    if min(x,y)<0 or min(w,h)<16 or x+w>mask.shape[1] or y+h>mask.shape[0]:
        raise ValueError('全景裁切越界或不足 16 像素')
    if not np.all(mask[y:y+h,x:x+w]>0):
        raise ValueError('全景裁切包含投影无效区域，请移动或缩小裁切框')
    return [int(v) for v in rect]


def trim_stitcher_border(image: np.ndarray, valid_mask=None, *, minimum_retained: float = .70) -> tuple[np.ndarray,dict]:
    """Use actual blender support; without a mask, retain every pixel."""
    h,w=image.shape[:2]
    if valid_mask is None:
        return image,{'cropped':False,'reason':'缺少投影有效区域；不依据照片亮度裁切'}
    if valid_mask.shape!=(h,w) or not 0<=minimum_retained<=1:
        raise ValueError('全景有效区域尺寸或裁切保留比例无效')
    rect=largest_valid_rectangle(valid_mask)
    if rect is None:
        raise ValueError('全景没有可用的有效区域')
    x,y,cw,ch=rect;area=cw*ch/(w*h)
    report={'cropped':False,'proposed_rect':rect,'retained_area':area,
            'basis':'actual blender validity mask; no image-brightness threshold'}
    if rect==[0,0,w,h]:
        report['reason']='全部画面有效'
    elif area<minimum_retained or min(cw,ch)<16:
        report['reason']='自动裁切损失过多面积，请检查建议区域后手动确认'
    else:
        report.update(cropped=True,rect=rect)
        return image[y:y+ch,x:x+cw],report
    return image,report
