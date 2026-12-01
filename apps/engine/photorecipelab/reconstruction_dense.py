"""CPU multi-view stereo preview from recovered COLMAP camera geometry.

Uses OpenCV's calibrated rectification and SGBM. Samples survive left/right
matching and an independent third-view depth check; no surfaces are invented
between samples. The sparse reconstruction remains the source of poses/scale.
"""
from __future__ import annotations

import json
import math
from collections import OrderedDict
from pathlib import Path

import cv2
import numpy as np

from .reconstruction_model import read_text_reconstruction, point_geometry
from .reconstruction_view_selection import select_pairs
from .task_control import checkpoint


class DenseUnsupported(ValueError):
    pass


# FLANN_INDEX_KDTREE_SINGLE performs exact nearest lookup in XYZ. The older
# randomized forest with a bounded check count can assign an unrelated
# neighbour (and thus a different local support radius).
_FLANN_SINGLE_KD_TREE = 4
_FREE_SPACE_SUBPIXEL_MARGIN = .35
_FREE_SPACE_RELATIVE_FLOOR = .003


def texture_observability(gray):
    """Require local variation in two directions, independently of brightness.

    A constant dark or bright surface has no stereo correspondence evidence.
    The smaller structure-tensor eigenvalue also rejects the aperture problem
    of a lone straight edge, which SGBM regularisation alone can fill in.
    """
    image=gray.astype(np.float32)
    mean=cv2.boxFilter(image,-1,(9,9),normalize=True)
    variance=np.maximum(0.,cv2.boxFilter(image*image,-1,(9,9),normalize=True)-mean*mean)
    dx=cv2.Sobel(image,cv2.CV_32F,1,0,ksize=3,scale=1/8)
    dy=cv2.Sobel(image,cv2.CV_32F,0,1,ksize=3,scale=1/8)
    xx=cv2.boxFilter(dx*dx,-1,(9,9),normalize=True);yy=cv2.boxFilter(dy*dy,-1,(9,9),normalize=True)
    xy=cv2.boxFilter(dx*dy,-1,(9,9),normalize=True)
    minimum=(xx+yy-np.sqrt(np.maximum(0.,(xx-yy)**2+4*xy*xy)))*.5
    return (variance>=9.) & (minimum>=1.)


def photometric_agreement(left,warped_right):
    first,second=left.astype(np.float32),warped_right.astype(np.float32)
    box=lambda image:cv2.boxFilter(image,-1,(7,7),normalize=True)
    mean1,mean2=box(first),box(second)
    variance1=np.maximum(0.,box(first*first)-mean1*mean1)
    variance2=np.maximum(0.,box(second*second)-mean2*mean2)
    numerator=box(first*second)-mean1*mean2
    ncc=numerator/np.sqrt(np.maximum(variance1*variance2,1e-8))
    return (variance1>=9.) & (variance2>=9.) & (ncc>=.8),np.clip(ncc,-1.,1.)


def refine_disparity(left,right,disparity):
    """Refine a measured SGBM match at a distinct local photometric peak.

    The regularised SGBM disparity can bridge a boundary or retain a biased
    fractional pixel. Five actual resamplings around that estimate establish
    a local NCC maximum; endpoints and flat peaks provide no refinement
    evidence. The parabola uses only its two neighbouring measured scores.
    """
    yy,xx=np.indices(disparity.shape,dtype=np.float32)
    offsets=np.array([-1.,-.5,0.,.5,1.],dtype=np.float32)
    scores=[];supported=[]
    for offset in offsets:
        warped=cv2.remap(right,xx-disparity-offset,yy,cv2.INTER_LINEAR,borderMode=cv2.BORDER_CONSTANT)
        agreement,score=photometric_agreement(left,warped);scores.append(score);supported.append(agreement)
    scores=np.stack(scores);peak=np.argmax(scores,axis=0)
    index=np.clip(peak,1,3)[None]
    middle=np.take_along_axis(scores,index,axis=0)[0]
    before=np.take_along_axis(scores,index-1,axis=0)[0]
    after=np.take_along_axis(scores,index+1,axis=0)[0]
    curvature=middle-(before+after)*.5
    measured=np.take_along_axis(np.stack(supported),index,axis=0)[0]
    distinct=(peak>0)&(peak<4)&measured&(middle>=.8)&(curvature>=.003)&(middle>=before)&(middle>=after)
    correction=.25*(before-after)/np.minimum(before-2*middle+after,-1e-8)
    refined=disparity+offsets[peak]+np.clip(correction,-.25,.25)
    return refined,distinct,middle,curvature


def opencv_camera(camera, size=None):
    """Convert supported lens models; a raster size requests sampled pixel coordinates.

    Without a size, retain COLMAP's image boundary coordinates for source
    projection (the center of its first pixel is .5). Stereo remaps onto
    OpenCV rasters, which place the center of that pixel at zero.
    """
    model, values = camera['model'], camera['params']
    lengths = {'SIMPLE_PINHOLE': 3, 'PINHOLE': 4, 'SIMPLE_RADIAL': 4,
               'RADIAL': 5, 'OPENCV': 8, 'FULL_OPENCV': 12}
    if model not in lengths or len(values) != lengths[model]:
        raise DenseUnsupported(f'CPU 稠密预览暂不支持 {model} 相机模型')
    if model in {'SIMPLE_PINHOLE', 'SIMPLE_RADIAL', 'RADIAL'}:
        focal, cx, cy = values[:3]; fx = fy = focal
        distortion = np.zeros(5, dtype=np.float64)
        if model != 'SIMPLE_PINHOLE': distortion[0] = values[3]
        if model == 'RADIAL': distortion[1] = values[4]
    else:
        fx, fy, cx, cy = values[:4]
        distortion = np.zeros(8 if model == 'FULL_OPENCV' else 5, dtype=np.float64)
        if model != 'PINHOLE': distortion[:4] = values[4:8]
        if model == 'FULL_OPENCV': distortion[4:] = values[8:12]
    if not np.isfinite((fx, fy, cx, cy)).all() or min(fx, fy) <= 0 or not np.isfinite(distortion).all():
        raise DenseUnsupported('相机焦距或畸变无效，不能计算稠密预览')
    intrinsic = np.array([[fx, 0., cx], [0., fy, cy], [0., 0., 1.]], dtype=np.float64)
    if size is not None:
        intrinsic[0] *= size[0]/camera['width']; intrinsic[1] *= size[1]/camera['height']
        intrinsic[:2, 2] -= .5
    return intrinsic, distortion


def stereo_depth(first_image, second_image, first_camera, second_camera, first_pose, second_pose, sparse_xyz, max_edge):
    """Calibrated, left/right-consistent depth in the rectified first camera."""
    scale = min(1., max_edge/max(first_camera['width'], first_camera['height']))
    size = (max(1, round(first_camera['width']*scale)), max(1, round(first_camera['height']*scale)))
    intrinsic1, distortion1 = opencv_camera(first_camera, size)
    intrinsic2, distortion2 = opencv_camera(second_camera, size)
    relative_rotation = second_pose['rotation'] @ first_pose['rotation'].T
    relative_translation = second_pose['translation']-relative_rotation @ first_pose['translation']
    if np.linalg.norm(relative_translation) < 1e-10:
        raise DenseUnsupported('相机基线为零，不能三角化稠密深度')
    rect1, rect2, projection1, projection2, _, _, _ = cv2.stereoRectify(
        intrinsic1, distortion1, intrinsic2, distortion2, size, relative_rotation, relative_translation.reshape(3,1),
        # Preserve each image's rectified principal point. For convergent
        # telephoto views, forcing equal principal points moves the common
        # subject thousands of pixels outside both output images.
        flags=0, alpha=-1)
    vertical = bool(abs(projection2[1, 3]) > abs(projection2[0, 3]))
    axis = 1 if vertical else 0
    baseline_term = projection2[axis, 3]
    if abs(baseline_term) < 1e-10 or not np.isfinite(projection1).all() or not np.isfinite(projection2).all():
        raise DenseUnsupported('相机基线或极线校正无效')
    maps = [cv2.initUndistortRectifyMap(k, d, r, p, size, cv2.CV_32FC1)
            for k, d, r, p in [(intrinsic1, distortion1, rect1, projection1), (intrinsic2, distortion2, rect2, projection2)]]
    prepared = [cv2.resize(image, size, interpolation=cv2.INTER_AREA) for image in (first_image, second_image)]
    colors = [cv2.remap(image, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT)
              for image, (mx, my) in zip(prepared, maps)]
    masks = [cv2.erode(((mx >= 1) & (my >= 1) & (mx < size[0]-2) & (my < size[1]-2)).astype(np.uint8), np.ones((5,5), np.uint8)) != 0
             for mx, my in maps]
    gray = [cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) for image in colors]
    if vertical: gray, masks = [image.T.copy() for image in gray], [mask.T.copy() for mask in masks]
    rotation = rect1 @ first_pose['rotation']; translation = rect1 @ first_pose['translation']
    camera_points = sparse_xyz @ rotation.T+translation
    useful = camera_points[:, 2] > 1e-10
    principal_offset = projection1[axis,2]-projection2[axis,2]
    disparities = principal_offset-baseline_term/camera_points[useful, 2]
    if not len(disparities) or not np.isfinite(disparities).all():
        raise DenseUnsupported('共享稀疏点没有有效的正深度')
    lower, upper = np.percentile(disparities, [1, 99])
    minimum = int(math.floor(lower-16))
    number = int(math.ceil((upper+16-minimum)/16)*16)
    if number>256:minimum=int(math.floor(float(np.median(disparities))-128))
    number = max(32, min(256, number))
    if number >= gray[0].shape[1]-8:
        raise DenseUnsupported('校正后的有效图像过窄')
    if minimum >= gray[0].shape[1]-8 or minimum+number <= -gray[0].shape[1]+8:
        raise DenseUnsupported('校正视角缺少可匹配的共同视野')
    options = dict(numDisparities=number, blockSize=5, P1=8*25, P2=32*25, disp12MaxDiff=1,
                   uniquenessRatio=10, speckleWindowSize=70, speckleRange=2, preFilterCap=31, mode=cv2.STEREO_SGBM_MODE_SGBM_3WAY)
    left = cv2.StereoSGBM_create(minDisparity=minimum, **options).compute(gray[0], gray[1]).astype(np.float32)/16
    right_minimum = -minimum-number+1
    right = cv2.StereoSGBM_create(minDisparity=right_minimum, **options).compute(gray[1], gray[0]).astype(np.float32)/16
    initial_left=left
    left,distinct_peak,peak_ncc,peak_curvature=refine_disparity(gray[0],gray[1],left)
    yy, xx = np.indices(left.shape, dtype=np.float32)
    other_x = xx-left
    other = cv2.remap(right, other_x, yy, cv2.INTER_NEAREST, borderMode=cv2.BORDER_CONSTANT, borderValue=right_minimum-1)
    other_mask = cv2.remap(masks[1].astype(np.uint8), other_x, yy, cv2.INTER_NEAREST, borderMode=cv2.BORDER_CONSTANT) != 0
    initial = (initial_left > minimum) & masks[0] & other_mask
    left_right = initial & (other > right_minimum) & (np.abs(left+other) <= 1.)
    # The entire NCC footprint needs texture support. A flat background pixel
    # cannot borrow all its matching evidence from the object beside it.
    footprint=np.ones((7,7),np.uint8)
    observable=cv2.erode(texture_observability(gray[0]).astype(np.uint8),footprint)!=0
    right_texture=cv2.erode(texture_observability(gray[1]).astype(np.uint8),footprint)
    observable_right=cv2.remap(right_texture,other_x,yy,cv2.INTER_NEAREST,borderMode=cv2.BORDER_CONSTANT)!=0
    warped_right=cv2.remap(gray[1],other_x,yy,cv2.INTER_LINEAR,borderMode=cv2.BORDER_CONSTANT)
    photometric,ncc=photometric_agreement(gray[0],warped_right)
    valid=left_right & observable & observable_right & photometric & distinct_peak
    if vertical: left, valid = left.T.copy(), valid.T.copy()
    y, x = np.nonzero(valid)
    # The rectified cameras have parallel axes, common focal length and a
    # baseline on one raster axis. Invert d = principal_offset - P2[axis,3]/Z
    # directly instead of allocating observations and solving an SVD per pixel.
    denominator = left[y, x].astype(np.float64) - principal_offset
    z = np.divide(-baseline_term, denominator, out=np.full(len(x), np.nan),
                  where=np.abs(denominator) > 1e-12)
    positive = np.isfinite(z) & (z > 1e-10)
    # The shared sparse model defines a broad observed depth interval, excluding
    # accidental near-zero disparities without clipping the scene to a silhouette.
    depths = camera_points[useful,2]
    near, far = np.percentile(depths, [1,99])
    positive &= (z >= near*.5) & (z <= far*2.)
    depth = np.zeros(valid.shape, dtype=np.float32)
    accepted_depth = z[positive]
    depth[y[positive],x[positive]] = accepted_depth
    statistics = {'rectified_size': list(size), 'vertical_epipolar': vertical,
                  'rectified_principal_offset_px':float(principal_offset),
                  'disparity_range': [minimum,minimum+number], 'matched_pixels': int(initial.sum()),
                  'sparse_disparities_inside_search_fraction':float(np.mean((disparities>=minimum)&(disparities<minimum+number))),
                  'left_right_consistent_pixels': int(left_right.sum()),
                  'distinct_ncc_peak_pixels':int((left_right&distinct_peak).sum()),
                  'ncc_refinement_half_window_px':1.,'ncc_peak_curvature_min':.003,
                  'median_distinct_ncc_peak_score':float(np.median(peak_ncc[left_right&distinct_peak])) if (left_right&distinct_peak).any() else None,
                  'median_distinct_ncc_peak_curvature':float(np.median(peak_curvature[left_right&distinct_peak])) if (left_right&distinct_peak).any() else None,
                  'texture_supported_patch_size':7,
                  'observable_photometric_pixels':int(valid.sum()),
                  'positive_bounded_depth_pixels': int(positive.sum()),
                  'local_texture_std_min_rgb_codes':3.,'structure_tensor_min_eigenvalue':1.,'patch_ncc_min':.8,
                  'left_right_threshold_px': 1., 'median_positive_depth': float(np.median(accepted_depth)) if accepted_depth.size else None,
                  'median_depth_change_per_disparity_pixel_world_units':float(np.median(accepted_depth**2/abs(baseline_term))) if accepted_depth.size else None,
                  'median_relative_depth_change_per_disparity_pixel':float(np.median(accepted_depth/abs(baseline_term))) if accepted_depth.size else None,
                  'valid_depth_fraction':float(positive.sum()/depth.size)}
    return {'depth': depth, 'rotation': rotation, 'translation': translation, 'intrinsic': projection1[:,:3],
            'focal_baseline_world_pixels': abs(float(baseline_term)),
            'color': colors[0], 'statistics': statistics}


def _candidate_samples(view, maximum=40000):
    depth = view['depth']; y, x = np.nonzero(depth > 0)
    if len(x) > maximum:
        indices = np.linspace(0,len(x)-1,maximum,dtype=int);x,y = x[indices],y[indices]
    pixels = np.column_stack([x,y,np.ones(len(x))])
    rectified = (pixels @ np.linalg.inv(view['intrinsic']).T)*depth[y,x,None]
    world = (rectified-view['translation']) @ view['rotation']
    color = view['color'][y,x,::-1]
    return world, color, (y,x)


def depth_contact_sheet(views,path):
    """Aligned source, calibrated depth and independently accepted samples."""
    selected=list(views.items())
    if len(selected)>6:selected=[selected[i] for i in np.linspace(0,len(selected)-1,6,dtype=int)]
    tile_width,tile_height=300,200
    canvas=np.full((len(selected)*(tile_height+32),tile_width*3,3),22,dtype=np.uint8)
    for row,(identifier,view) in enumerate(selected):
        color=view['color'];depth=view['depth'];valid=depth>0
        normalized=np.zeros(depth.shape,dtype=np.uint8)
        if valid.any():
            near,far=np.percentile(depth[valid],[2,98]);span=max(float(far-near),1e-9)
            normalized[valid]=np.uint8(np.clip((depth[valid]-near)/span*254+1,1,255))
        heat=cv2.applyColorMap(normalized,cv2.COLORMAP_TURBO);heat[~valid]=0
        accepted=view.get('accepted_mask',np.zeros(depth.shape,dtype=bool))
        overlay=np.uint8(color.astype(np.float32)*.15);overlay[accepted]=color[accepted]
        panels=[color,heat,overlay]
        for column,panel in enumerate(panels):
            height,width=panel.shape[:2];scale=min(tile_width/width,tile_height/height)
            thumb=cv2.resize(panel,(round(width*scale),round(height*scale)),interpolation=cv2.INTER_AREA)
            top=row*(tile_height+32)+32+(tile_height-thumb.shape[0])//2;left=column*tile_width+(tile_width-thumb.shape[1])//2
            canvas[top:top+thumb.shape[0],left:left+thumb.shape[1]]=thumb
        labels=[f'View {identifier} / rectified source',f'Depth / {int(valid.sum()):,} valid pixels',f'Independent / {int(accepted.sum()):,} samples']
        for column,label in enumerate(labels):cv2.putText(canvas,label,(column*tile_width+8,row*(tile_height+32)+21),cv2.FONT_HERSHEY_SIMPLEX,.43,(225,230,233),1,cv2.LINE_AA)
    if len(selected):cv2.imwrite(str(path),canvas,[cv2.IMWRITE_JPEG_QUALITY,92])


def consistent_samples(world, references, exclude=(), relative_tolerance=.025, *, source=None):
    """Count independent depth agreement; occluded pixels supply no evidence."""
    support = np.zeros(len(world),dtype=np.uint8)
    conflicts = np.zeros(len(world),dtype=np.uint8)
    best_error = np.full(len(world),np.inf,dtype=np.float32)
    source_baseline = source.get('focal_baseline_world_pixels') if source is not None else None
    if source_baseline:
        dissent = np.zeros(len(world),dtype=np.uint8)
        reverse_votes = {}
        source_z = (world @ source['rotation'][2] + source['translation'][2])
        source_margin = _FREE_SPACE_SUBPIXEL_MARGIN * source_z / source_baseline
    for identifier, view in references.items():
        if identifier in exclude:
            continue
        points = world @ view['rotation'].T+view['translation']
        positive = points[:,2] > 1e-10
        projection = points @ view['intrinsic'].T
        uv = np.full((len(world),2),-1.,dtype=np.float64)
        uv[positive] = projection[positive,:2]/projection[positive,2,None]
        height,width = view['depth'].shape
        valid = positive & np.isfinite(uv).all(axis=1) & (uv[:,0] >= 1) & (uv[:,1] >= 1) & (uv[:,0] < width-1) & (uv[:,1] < height-1)
        indices = np.flatnonzero(valid)
        if not len(indices):
            continue
        coords = np.rint(uv[indices]).astype(int)
        observed = view['depth'][coords[:,1],coords[:,0]]
        measured = observed > 0
        indices,observed = indices[measured],observed[measured]
        predicted = points[indices,2]
        relative = (predicted-observed)/np.maximum(predicted,1e-12)
        agreed = np.abs(relative) <= relative_tolerance
        support[indices[agreed]] += 1
        best_error[indices[agreed]] = np.minimum(best_error[indices[agreed]],np.abs(relative[agreed]))
        # Predicted points in front of a measured surface violate free space.
        # Points behind it may be occluded and are ignored, rather than erased.
        conflicts[indices[relative < -relative_tolerance*2]] += 1
        target_baseline = view.get('focal_baseline_world_pixels')
        if source_baseline and target_baseline:
            # z / |f*b| is the local relative depth change per disparity pixel.
            # A broad support band still admits a noisy camera pair; remove an
            # ambiguous foreground candidate only when two or more independent
            # rectified views see significantly farther, with more dissent
            # than support. One extreme free-space conflict still vetoes.
            target_margin = _FREE_SPACE_SUBPIXEL_MARGIN * observed / target_baseline
            margin = np.minimum(relative_tolerance, np.hypot(source_margin[indices],target_margin)
                                + _FREE_SPACE_RELATIVE_FLOOR)
            votes = indices[(relative < -margin) & (relative >= -relative_tolerance*2)]
            partner = view.get('partner')
            if partner != identifier and partner not in exclude and references.get(partner, {}).get('partner') == identifier:
                # Reversing the same two photographs is one source of
                # evidence, even when both provide a rectified depth map.
                if partner in reverse_votes:
                    votes = np.setdiff1d(votes,reverse_votes.pop(partner),assume_unique=True)
                else:
                    reverse_votes[identifier] = votes
            dissent[votes] += 1
    if source_baseline:
        conflicts[dissent>=np.maximum(2,support+1)] += 1
    return support,conflicts,best_error


def sparse_support_index(model):
    """A bounded observed neighbourhood, never a guessed enclosing surface."""
    supported=[]
    for point in model['points'].values():
        if point['error']>2. or len({identifier for identifier,_ in point['track']})<3:continue
        angle,positive=point_geometry(point,model['images'])
        if positive and angle>=1.5:supported.append(point['xyz'])
    if len(supported)<24:raise DenseUnsupported('具有可靠视差和至少三视角的稀疏支撑点不足')
    xyz=np.asarray(supported);center=np.median(xyz,axis=0)
    radius=float(np.percentile(np.linalg.norm(xyz-center,axis=1),90))
    if radius<1e-10:raise DenseUnsupported('稀疏支撑点的空间范围无效')
    normalized=np.float32((xyz-center)/radius)
    tree=cv2.flann_Index(normalized,dict(algorithm=_FLANN_SINGLE_KD_TREE,leaf_max_size=16))
    _,distance=tree.knnSearch(normalized,min(7,len(normalized)),params={'checks':-1})
    # Extend only a few observed point spacings, with a hard bound relative to
    # the recovered scene size. A new background plane cannot gain support just
    # because its smooth depth agrees across cameras.
    tolerances=np.clip(np.sqrt(distance[:,-1])*3.,.005,.07)
    return {'tree':tree,'center':center,'radius':radius,'tolerances':tolerances,'points':len(xyz)}


def within_sparse_support(world,index):
    if not len(world):return np.zeros(0,dtype=bool)
    normalized=np.float32((world-index['center'])/index['radius'])
    nearest,distance=index['tree'].knnSearch(normalized,1,params={'checks':-1})
    return distance[:,0]<=index['tolerances'][nearest[:,0]]**2


def write_ply(path, xyz, rgb):
    header = ('ply\nformat binary_little_endian 1.0\ncomment PhotoStudio CPU multi-view stereo; original COLMAP world units\n'
              f'element vertex {len(xyz)}\nproperty float x\nproperty float y\nproperty float z\n'
              'property uchar red\nproperty uchar green\nproperty uchar blue\nend_header\n')
    values = np.empty(len(xyz),dtype=[('xyz','<f4',(3,)),('rgb','u1',(3,))]); values['xyz']=xyz;values['rgb']=rgb
    with Path(path).open('wb') as output:output.write(header.encode('ascii'));output.write(values.tobytes())


def read_dense_cloud(path):
    """Read PhotoStudio's own bounded XYZ/RGB binary artifact for its viewer."""
    with Path(path).open('rb') as stream:
        header=[]
        for _ in range(32):
            line=stream.readline().decode('ascii').strip();header.append(line)
            if line=='end_header':break
        else:raise ValueError('稠密点云文件头无效')
        if header[:2]!=['ply','format binary_little_endian 1.0']:raise ValueError('稠密点云编码无效')
        counts=[int(line.split()[-1]) for line in header if line.startswith('element vertex ')]
        if len(counts)!=1 or not 0<=counts[0]<=300000:raise ValueError('稠密点云数量无效')
        records=np.frombuffer(stream.read(),dtype=[('xyz','<f4',(3,)),('rgb','u1',(3,))])
        if len(records)!=counts[0]:raise ValueError('稠密点云内容不完整')
    return np.column_stack([records['xyz'],records['rgb']])


def reconstruct_dense(model_folder, images_folder, destination, max_edge=960, log=lambda message:None, *, surface_builder=None):
    """Write a measured dense preview or a reasoned sparse-only result report."""
    if type(max_edge) is not int or not 480 <= max_edge <= 1600:
        raise ValueError('CPU 稠密预览边长须为480–1600像素')
    destination=Path(destination);destination.mkdir(parents=True,exist_ok=True)
    report={'version':2,'status':'insufficient','backend':'OpenCV calibrated StereoSGBM CPU + independent third-view depth consistency',
            'input_model':'COLMAP sparse poses and original prepared image pixels','max_edge':max_edge,
            'geometry_units':'original COLMAP units; absolute scale is uncalibrated','accepted_points':0,'pairs':[],
            'criteria':{'left_right_disparity_error_px':1.,'independent_depth_relative_error':.025,
                        'minimum_independent_third_views':1,'minimum_shared_sparse_tracks':24,
                        'single_view_free_space_conflict_relative_error':.05,
                        'moderate_free_space_conflict':{
                            'minimum_view_count':2,'must_exceed_supporting_view_count':True,
                            'disparity_margin_px_per_pair':_FREE_SPACE_SUBPIXEL_MARGIN,
                            'added_relative_depth_margin':_FREE_SPACE_RELATIVE_FLOOR},
                        'local_texture_std_min_rgb_codes':3.,'structure_tensor_min_eigenvalue':1.,'patch_ncc_min':.8,
                        'texture_supported_patch_size':7,'ncc_refinement_half_window_px':1.,'ncc_peak_curvature_min':.003,
                        'sparse_support':'exact 3D nearest neighbour, within 3 local sparse-neighbour spacings, capped at 7% of observed scene radius'},
            'view_selection':'shared-track coverage with diminishing gains and camera-center separation',
            'output_kind':'sampled-coloured-point-cloud','surface_generated':False}
    outputs=['dense_reconstruction_report.json']
    try:
        model=read_text_reconstruction(Path(model_folder));images,cameras=model['images'],model['cameras']
        if not cameras:raise DenseUnsupported('模型缺少相机内参，不能计算稠密预览')
        for camera in cameras.values():opencv_camera(camera)
        report['camera_models']=sorted({camera['model'] for camera in cameras.values()})
        pairs=select_pairs(model)
        if len(pairs) < 3:raise DenseUnsupported('至少需要三个具有共享轨迹、有效视差的参考视角')
        cache=OrderedDict();views={}
        def read(identifier):
            if identifier in cache:cache.move_to_end(identifier);return cache[identifier]
            name=images[identifier]['name'];path=(Path(images_folder)/name).resolve()
            if not path.is_relative_to(Path(images_folder).resolve()):raise DenseUnsupported('重建视角路径无效')
            image=cv2.imread(str(path),cv2.IMREAD_COLOR)
            camera=cameras[images[identifier]['camera_id']]
            if image is None or image.shape[1::-1] != (camera['width'],camera['height']):raise DenseUnsupported('准备图像缺失或尺寸与相机内参不一致')
            cache[identifier]=image
            if len(cache)>3:cache.popitem(last=False)
            return image
        for index,pair in enumerate(pairs):
            checkpoint(f'CPU 稠密深度 {index+1}/{len(pairs)}');log(f'CPU 稠密深度 {index+1}/{len(pairs)}')
            reference,partner=pair['reference'],pair['partner']
            record={key:value for key,value in pair.items() if key!='sparse_xyz'}
            record.update(reference_name=images[reference]['name'],partner_name=images[partner]['name'])
            try:
                view=stereo_depth(read(reference),read(partner),cameras[images[reference]['camera_id']],cameras[images[partner]['camera_id']],
                                  images[reference],images[partner],pair['sparse_xyz'],max_edge)
                view['partner']=partner;views[reference]=view;record.update(view['statistics'],status='computed')
            except (DenseUnsupported,cv2.error) as exc:record.update(status='skipped',reason=str(exc)[:400])
            report['pairs'].append(record)
        cache.clear();clouds=[];colors=[];weights=[];errors=[];normals=[];surface_cameras=[];tested=0
        spatial=sparse_support_index(model)
        report['reliable_sparse_support_points']=spatial['points']
        for reference,view in views.items():
            checkpoint('核对独立第三视角深度')
            world,color,coords=_candidate_samples(view)
            support,conflicts,error=consistent_samples(world,views,exclude=(reference,view['partner']),source=view)
            bounded=within_sparse_support(world,spatial)
            accepted=(support>=1)&(conflicts==0)&bounded;tested+=len(world)
            view['accepted_mask']=np.zeros(view['depth'].shape,dtype=bool)
            view['accepted_mask'][coords[0][accepted],coords[1][accepted]]=True
            for pair in report['pairs']:
                if pair['reference']==reference:
                    pair.update(tested_candidate_samples=len(world),spatially_supported_samples=int(bounded.sum()),independent_accepted_samples=int(accepted.sum()))
            clouds.append(world[accepted]);colors.append(color[accepted]);weights.append(support[accepted]);errors.append(error[accepted])
            if surface_builder:
                from .surface_mesh import depth_normals
                direction=depth_normals(view,coords[0][accepted],coords[1][accepted])
                normals.append(direction)
                if np.count_nonzero(np.linalg.norm(direction,axis=1)>.9)>=100:
                    surface_cameras.append(-view['translation'] @ view['rotation'])
        report.update(computed_reference_views=len(views),tested_samples=tested,
                      three_view_consistent_samples=sum(len(cloud) for cloud in clouds))
        if views:
            depth_contact_sheet(views,destination/'dense_depth_contact_sheet.jpg')
            report['depth_contact_sheet']='dense_depth_contact_sheet.jpg';outputs.append('dense_depth_contact_sheet.jpg')
        if not clouds or sum(len(cloud) for cloud in clouds) < 100:
            report['reason']='通过左右匹配和独立第三视角核对的点不足；保留原稀疏重建'
        else:
            cloud=np.concatenate(clouds);color=np.concatenate(colors);weight=np.concatenate(weights);error=np.concatenate(errors)
            center=np.median(cloud,axis=0);radius=float(np.percentile(np.linalg.norm(cloud-center,axis=1),90))
            voxel=max(radius/max_edge,1e-10)
            cells=np.floor((cloud-center)/voxel).astype(np.int64)
            # Keep the strongest actual observation per voxel, without creating
            # averaged positions across occlusion boundaries or separate surfaces.
            order=np.lexsort((error,-weight.astype(np.int16)))
            _,unique=np.unique(cells[order],axis=0,return_index=True);selected=order[unique]
            if len(selected)>300000:selected=selected[np.linspace(0,len(selected)-1,300000,dtype=int)]
            cloud,color=cloud[selected],color[selected]
            write_ply(destination/'dense_cloud.ply',cloud,color)
            report.update(status='completed',accepted_points=len(cloud),voxel_width_world_units=voxel,
                          independent_support_median=float(np.median(weight[selected])),
                          median_independent_relative_depth_error=float(np.median(error[selected])),
                          output_file='dense_cloud.ply')
            outputs.insert(0,'dense_cloud.ply')
            if surface_builder:
                from .surface_mesh import build_surface
                log('以多视角深度拟合表面')
                report['surface']=build_surface(destination/'surface_mesh.ply',cloud,np.concatenate(normals)[selected],
                                                color,surface_cameras,surface_builder)
                if report['surface']['status']=='completed':
                    report['surface_generated']=True
                    outputs.insert(0,'surface_mesh.ply')
    except DenseUnsupported as exc:report.update(status='unsupported',reason=str(exc))
    except cv2.error as exc:report.update(status='failed',reason=str(exc)[:600])
    (destination/'dense_reconstruction_report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    return outputs,report
