#!/usr/bin/env python3
"""Known nonplanar geometry and occlusion benchmark for the CPU dense stage.

Supplies exact poses and a visible sparse scaffold to isolate stereo/fusion.
Compares with mature OpenCV StereoSGBM plus left/right consistency, using the
same pairs, intrinsics, search range and matcher parameters. The reference
depth comes from the independent ray tracer, never another reconstruction.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import cv2
import numpy as np

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'apps/engine'))
from photorecipelab.reconstruction_dense import (reconstruct_dense,read_dense_cloud,
    select_pairs,stereo_depth)
from photorecipelab.reconstruction_model import read_text_reconstruction

WIDTH,HEIGHT,FOCAL=480,320,360.
SPHERE=np.array([-.32,.12,3.45]);RADIUS=.63
CENTERS=[np.array([x,0.,0.]) for x in [-.24,-.12,0.,.12,.24]]
INTRINSIC=np.array([[FOCAL,0,WIDTH/2],[0,FOCAL,HEIGHT/2],[0,0,1.]])


def render():
    """Analytic ray intersections with a sphere and two finite planar patches."""
    rng=np.random.default_rng(20261116)
    textures=[cv2.GaussianBlur(rng.integers(20,235,(1200,1600,3),dtype=np.uint8),(3,3),.65) for _ in range(3)]
    yy,xx=np.indices((HEIGHT,WIDTH),dtype=np.float64)
    rays=np.stack([(xx-WIDTH/2)/FOCAL,(yy-HEIGHT/2)/FOCAL,np.ones_like(xx)],axis=-1)
    result=[]
    for center in CENTERS:
        depth=np.full((HEIGHT,WIDTH),6.,dtype=np.float64)
        colour=np.full((HEIGHT,WIDTH,3),24.,dtype=np.float64)
        material=np.zeros((HEIGHT,WIDTH),dtype=np.uint8)
        def paint(candidate,inside,texture,mapx,mapy,label):
            valid=inside & (candidate>0) & (candidate<depth)
            sampled=cv2.remap(texture,np.float32(mapx),np.float32(mapy),cv2.INTER_LINEAR,borderMode=cv2.BORDER_WRAP)
            depth[valid]=candidate[valid];colour[valid]=sampled[valid];material[valid]=label
        tilted=(3.95+.3*center[0]-.15*center[1])/(rays[...,2]-.3*rays[...,0]+.15*rays[...,1])
        world=center+rays*tilted[...,None]
        inside=(np.abs(world[...,0])<1.25)&(np.abs(world[...,1])<.85)
        paint(tilted,inside,textures[0],world[...,0]*240+800,world[...,1]*240+600,1)
        origin=center-SPHERE
        a=np.sum(rays*rays,axis=-1);b=2*np.sum(rays*origin,axis=-1)
        discriminant=b*b-4*a*(np.dot(origin,origin)-RADIUS**2)
        spherical=(-b-np.sqrt(np.maximum(discriminant,0)))/(2*a)
        sphere_world=center+rays*spherical[...,None]
        local=(sphere_world-SPHERE)/RADIUS
        paint(spherical,discriminant>0,textures[1],
              (np.arctan2(local[...,0],local[...,2])+np.pi)/(2*np.pi)*1600,
              (np.arcsin(np.clip(local[...,1],-1,1))/np.pi+.5)*1200,2)
        foreground=2.58/rays[...,2]
        world=center+rays*foreground[...,None]
        inside=(world[...,0]>.28)&(world[...,0]<.92)&(world[...,1]>-.62)&(world[...,1]<.05)
        paint(foreground,inside,textures[2],world[...,0]*240+800,world[...,1]*240+600,3)
        # Independent sensor noise; colour/texture is view independent before it.
        image=np.uint8(np.clip(colour+rng.normal(0,.8,colour.shape),0,255))
        result.append({'image':image,'depth':depth,'material':material,'world':center+rays*depth[...,None]})
    return result


def write_scene(folder,views):
    source=folder/'images';model=folder/'model';source.mkdir(parents=True);model.mkdir()
    candidates=np.concatenate([view['world'][::13,::13][view['material'][::13,::13]>0] for view in views])
    _,unique=np.unique(np.round(candidates/.015).astype(np.int32),axis=0,return_index=True)
    candidates=candidates[np.sort(unique)]
    observations=[[] for _ in views];points=[]
    for point in candidates:
        track=[]
        for index,(center,view) in enumerate(zip(CENTERS,views)):
            camera=point-center;pixel=INTRINSIC@camera;u,v=pixel[:2]/pixel[2]
            x,y=round(u),round(v)
            if not (1<=x<WIDTH-1 and 1<=y<HEIGHT-1):continue
            if abs(view['depth'][y,x]-camera[2])>.012:continue
            track.append((index+1,len(observations[index])))
        if len(track)<3:continue
        identifier=len(points)+1
        for index,feature in track:
            p=point-CENTERS[index-1];uv=(INTRINSIC@p)[:2]/p[2]
            observations[index-1].append((uv[0]+.5,uv[1]+.5,identifier))
        points.append((point,track))
    (model/'cameras.txt').write_text(f'1 PINHOLE {WIDTH} {HEIGHT} {FOCAL} {FOCAL} {WIDTH/2+.5} {HEIGHT/2+.5}\n')
    rows=[]
    for index,(center,view,features) in enumerate(zip(CENTERS,views,observations),1):
        cv2.imwrite(str(source/f'{index}.png'),view['image'])
        rows.append(f'{index} 1 0 0 0 {-center[0]} 0 0 1 {index}.png')
        rows.append(' '.join(f'{u} {v} {identifier}' for u,v,identifier in features))
    (model/'images.txt').write_text('\n'.join(rows)+'\n')
    rows=[f'{index} {point[0]} {point[1]} {point[2]} 120 130 140 0 '+
          ' '.join(f'{image} {feature}' for image,feature in track) for index,(point,track) in enumerate(points,1)]
    (model/'points3D.txt').write_text('\n'.join(rows)+'\n')
    return model,source


def mature_sgbm(first,second,first_pose,second_pose,sparse):
    """Parallel, calibrated cameras; official OpenCV SGBM and reproject API."""
    translation=second_pose['translation']-first_pose['translation']
    _,_,p1,p2,q,_,_=cv2.stereoRectify(INTRINSIC,np.zeros(5),INTRINSIC,np.zeros(5),
        (WIDTH,HEIGHT),np.eye(3),translation.reshape(3,1),flags=0,alpha=-1)
    camera=sparse+first_pose['translation']
    disparities=p1[0,2]-p2[0,2]-p2[0,3]/camera[:,2]
    lower,upper=np.percentile(disparities,[1,99]);minimum=math.floor(lower-16)
    number=max(32,min(256,math.ceil((upper+16-minimum)/16)*16))
    options=dict(numDisparities=number,blockSize=5,P1=8*25,P2=32*25,disp12MaxDiff=1,
        uniquenessRatio=10,speckleWindowSize=70,speckleRange=2,preFilterCap=31,mode=cv2.STEREO_SGBM_MODE_SGBM_3WAY)
    gray=[cv2.cvtColor(image,cv2.COLOR_BGR2GRAY) for image in (first,second)]
    left=cv2.StereoSGBM_create(minDisparity=minimum,**options).compute(*gray).astype(np.float32)/16
    rmin=-minimum-number+1
    right=cv2.StereoSGBM_create(minDisparity=rmin,**options).compute(*gray[::-1]).astype(np.float32)/16
    yy,xx=np.indices(left.shape,dtype=np.float32)
    reverse=cv2.remap(right,xx-left,yy,cv2.INTER_NEAREST,borderMode=cv2.BORDER_CONSTANT,borderValue=rmin-1)
    xyz=cv2.reprojectImageTo3D(left,q)
    valid=(left>minimum)&(reverse>rmin)&(np.abs(left+reverse)<=1)&np.isfinite(xyz).all(axis=2)&(xyz[...,2]>0)
    depth=np.zeros(left.shape,dtype=np.float32);depth[valid]=xyz[...,2][valid]
    return depth,xyz[valid]-first_pose['translation']


def metrics(depths,truth):
    total=correct=observable_total=observable_correct=predicted=0;errors=[]
    for depth,reference in zip(depths,truth):
        valid=depth>0;tolerance=np.maximum(.02,reference['depth']*.01)
        difference=np.abs(depth-reference['depth']);good=valid&(difference<=tolerance)
        observable=reference['material']>0
        total+=depth.size;predicted+=int(valid.sum());correct+=int(good.sum())
        observable_total+=int(observable.sum());observable_correct+=int((good&observable).sum())
        errors.extend(difference[valid].tolist())
    errors=np.asarray(errors)
    return {'predicted_pixels':predicted,'precision_at_1_percent_or_2cm':correct/max(predicted,1),
        'textured_surface_recall_at_1_percent_or_2cm':observable_correct/max(observable_total,1),
        'all_pixel_coverage':predicted/total,'median_absolute_depth_error':float(np.median(errors)) if len(errors) else None,
        'p95_absolute_depth_error':float(np.percentile(errors,95)) if len(errors) else None,
        'rmse_all_predicted_depths':float(np.sqrt(np.mean(errors**2))) if len(errors) else None}


def cloud_depths(cloud):
    result=[]
    for center in CENTERS:
        camera=cloud-center;uv=camera@INTRINSIC.T;uv=uv[:,:2]/uv[:,2,None]
        pixel=np.rint(uv).astype(np.int32)
        valid=(camera[:,2]>0)&(pixel[:,0]>=0)&(pixel[:,0]<WIDTH)&(pixel[:,1]>=0)&(pixel[:,1]<HEIGHT)
        indices=pixel[valid,1]*WIDTH+pixel[valid,0]
        depth=np.full(WIDTH*HEIGHT,np.inf,dtype=np.float32)
        np.minimum.at(depth,indices,camera[valid,2]);depth[~np.isfinite(depth)]=0
        result.append(depth.reshape(HEIGHT,WIDTH))
    return result


def surface_precision(cloud):
    distances=[np.abs(np.linalg.norm(cloud-SPHERE,axis=1)-RADIUS),np.abs(cloud[:,2]-6.)]
    tilted=np.abs(cloud[:,2]-3.95-.3*cloud[:,0]+.15*cloud[:,1])/np.sqrt(1+.3**2+.15**2)
    tilted[(np.abs(cloud[:,0])>1.27)|(np.abs(cloud[:,1])>.87)]=np.inf;distances.append(tilted)
    front=np.abs(cloud[:,2]-2.58)
    front[(cloud[:,0]<.26)|(cloud[:,0]>.94)|(cloud[:,1]<-.64)|(cloud[:,1]>.07)]=np.inf;distances.append(front)
    distance=np.min(distances,axis=0)
    return {'points':len(cloud),'precision_within_2cm_of_analytic_surface':float(np.mean(distance<=.02)),
        'median_surface_distance':float(np.median(distance)),'p95_surface_distance':float(np.percentile(distance,95))}


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();args.output.mkdir(parents=True,exist_ok=True)
    from photorecipelab.performance import apply_performance_mode
    apply_performance_mode('balanced');views=render();model_path,source=write_scene(args.output/'scene',views)
    model=read_text_reconstruction(model_path);pairs=select_pairs(model);baseline=[];filtered=[];clouds=[]
    for pair in pairs:
        first,second=pair['reference'],pair['partner'];pose1,pose2=model['images'][first],model['images'][second]
        d,cloud=mature_sgbm(views[first-1]['image'],views[second-1]['image'],pose1,pose2,pair['sparse_xyz'])
        baseline.append(d);clouds.append(cloud)
        filtered.append(stereo_depth(views[first-1]['image'],views[second-1]['image'],model['cameras'][1],model['cameras'][1],pose1,pose2,pair['sparse_xyz'],480)['depth'])
    outputs,report=reconstruct_dense(model_path,source,args.output/'filtered',480,print)
    if report['status']!='completed':raise RuntimeError(report)
    dense=read_dense_cloud(args.output/'filtered/dense_cloud.ply')[:,:3];baseline_cloud=np.concatenate(clouds)
    reference=[views[pair['reference']-1] for pair in pairs]
    record={'result':'PASS','seed':20261116,'opencv':cv2.__version__,'geometry':'ray-traced sphere + slanted finite plane + foreground occluder + untextured background plane',
        'units':'metres in the synthetic scene','input_views':len(views),'sparse_scaffold_points':len(model['points']),
        'ground_truth':'analytic ray intersections, independent of stereo output; exact camera poses and sparse scaffold supplied to isolate MVS',
        'baseline':{'name':'OpenCV StereoSGBM 3WAY with left-right consistency','reference':'https://docs.opencv.org/4.x/d2/d85/classcv_1_1StereoSGBM.html',
            'matching_conditions':'same image pairs, intrinsics, disparity range and SGBM settings; no new texture/NCC/third-view/spatial filters'},
        'definitions':{'depth_precision':'fraction of emitted depth pixels within max(0.02m, 1 percent reference depth)',
            'depth_recall':'correctly recovered visible textured-object pixels divided by all visible textured-object pixels',
            'cloud_projection':'round-to-nearest sensor pixel and nearest-depth z buffer; compared with independently ray-traced depth',
            'surface_precision':'fraction of 3D samples within 0.02m of any analytic scene surface'},
        'stereo_stage':{'mature_baseline':metrics(baseline,reference),'texture_ncc_filtered':metrics(filtered,reference)},
        'fused_cloud':{'mature_baseline':surface_precision(baseline_cloud),'filtered_multiview':surface_precision(dense)},
        'fused_cloud_projection':{'mature_baseline':metrics(cloud_depths(baseline_cloud),views),'filtered_multiview':metrics(cloud_depths(dense),views)},
        'limits':'Controlled Lambertian synthetic geometry; supplied exact poses/scaffold. These metrics do not certify physical-camera calibration or real fossil dimensions.'}
    final=record['fused_cloud']['filtered_multiview'];reference_surface=record['fused_cloud']['mature_baseline']
    projected=record['fused_cloud_projection']['filtered_multiview']
    record['checks']={
        'surface_precision_at_least_80_percent':final['precision_within_2cm_of_analytic_surface']>=.8,
        'surface_precision_improves_baseline_by_30_percentage_points':final['precision_within_2cm_of_analytic_surface']>=reference_surface['precision_within_2cm_of_analytic_surface']+.3,
        'surface_p95_below_5cm':final['p95_surface_distance']<.05,
        'projected_depth_precision_at_least_90_percent':projected['precision_at_1_percent_or_2cm']>=.9,
        'visible_textured_recall_at_least_40_percent':projected['textured_surface_recall_at_1_percent_or_2cm']>=.4}
    record['result']='PASS' if all(record['checks'].values()) else 'FAIL'
    (args.output/'measurement.json').write_text(json.dumps(record,indent=2)+'\n')
    print(json.dumps(record,indent=2))
    if record['result']!='PASS':raise SystemExit(1)


if __name__=='__main__':main()
