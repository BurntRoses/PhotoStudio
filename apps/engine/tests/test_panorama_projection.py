"""Order-independent overlap and independent projection geometry truth."""
import cv2
import numpy as np
import pytest

from photorecipelab.panorama_geometry import compose_panorama,projection_layout,_warper,_intrinsics
from photorecipelab.panorama_quality import panorama_preflight
from photorecipelab.task_control import task_context,WorkflowCancelled


@pytest.mark.parametrize('permutation_seed',[147,892,17])
def test_global_component_bridging_recovers_unordered_overlap_chain(permutation_seed):
    world=np.random.default_rng(20261107).integers(20,235,(320,4900,3),dtype=np.uint8)
    order=np.random.default_rng(permutation_seed).permutation(19)
    frames=[world[:,int(i)*250:int(i)*250+400].copy() for i in order]
    cv2.setRNGSeed(772);report=panorama_preflight(frames)
    assert report['connected'] and report['final_components']==1
    assert report['initial_components']>1 and report['pair_strategy']=='nearby-then-cross-component'
    assert 51<report['pairs_evaluated']<=171
    # Every accepted correspondence must belong to a real adjacent source crop.
    assert all(abs(int(order[e['a']])-int(order[e['b']]))==1 for e in report['valid_overlap_edges'])


def test_ordered_chain_keeps_linear_initial_search_and_disconnected_noise_is_rejected():
    rng=np.random.default_rng(20261107);world=rng.integers(20,235,(320,4900,3),dtype=np.uint8)
    frames=[world[:,i*250:i*250+400].copy() for i in range(19)]
    report=panorama_preflight(frames);assert report['connected'] and report['pairs_evaluated']==51
    disconnected=[rng.integers(20,235,(120,180,3),dtype=np.uint8) for _ in range(19)]
    report=panorama_preflight(disconnected)
    assert not report['connected'] and report['final_components']==19 and not report['valid_overlap_edges']
    assert report['pairs_evaluated']==171


def cameras():
    result=[]
    for yaw in [-.27,0,.27]:
        camera=cv2.detail.CameraParams();camera.focal=280.;camera.ppx=160.;camera.ppy=120.;camera.aspect=1.
        camera.R=cv2.Rodrigues(np.float64([0,yaw,.055]))[0].astype(np.float32);result.append(camera)
    return result


@pytest.mark.parametrize('projection',['plane','cylindrical','spherical'])
def test_full_mask_lies_inside_independent_inverse_projection(projection):
    cams=cameras();images=[np.zeros((240,320,3),np.uint8)]*3
    image,mask,report=compose_panorama(images,cams,1.,projection=projection)
    x0,y0,w,h=report['canvas_rect'];yy,xx=np.mgrid[y0:y0+h,x0:x0+w].astype(np.float64)
    if projection=='plane':rays=np.stack([xx/280,yy/280,np.ones_like(xx)],axis=-1)
    elif projection=='cylindrical':rays=np.stack([np.sin(xx/280),yy/280,np.cos(xx/280)],axis=-1)
    else:
        theta=xx/280;phi=yy/280-np.pi/2
        rays=np.stack([np.sin(theta)*np.cos(phi),np.sin(phi),np.cos(theta)*np.cos(phi)],axis=-1)
    expected=np.zeros(mask.shape,bool)
    for camera in cams:
        local=rays@camera.R.astype(np.float64);xy=local@camera.K().T
        u=xy[...,0]/xy[...,2];v=xy[...,1]/xy[...,2]
        expected|=(local[...,2]>0)&(u>=-.5)&(u<319.5)&(v>=-.5)&(v<239.5)
    assert report['projection']==projection and not image.any()
    assert not np.count_nonzero((mask>0)&~expected)
    assert np.count_nonzero(mask)>.99*np.count_nonzero(expected)


def test_rectilinear_projection_preserves_an_oblique_source_line():
    cams=cameras();warper=_warper(cams,1.,1.,'plane');K=_intrinsics(cams[0],1.)
    points=np.float64([warper.warpPoint((float(x),float(40+.35*x)),K,cams[0].R) for x in np.linspace(5,310,80)])
    direction=points[-1]-points[0]
    distance=np.abs((points[:,0]-points[0,0])*direction[1]-(points[:,1]-points[0,1])*direction[0])/np.linalg.norm(direction)
    assert distance.max()<3e-5


def test_plane_crossing_horizon_is_rejected_before_allocation():
    cams=cameras();cams[0].R=cv2.Rodrigues(np.float64([0,np.deg2rad(82),0]))[0].astype(np.float32)
    with pytest.raises(ValueError,match='地平线'):
        projection_layout([np.zeros((240,320,3),np.uint8)]*3,cams,1.,projection='plane')
    with pytest.raises(ValueError,match='全景投影'):
        projection_layout([np.zeros((240,320,3),np.uint8)]*3,cams,1.,projection='unknown')


def test_cross_component_matching_remains_cancellable():
    world=np.random.default_rng(20261107).integers(20,235,(320,4900,3),dtype=np.uint8)
    order=np.random.default_rng(147).permutation(19)
    frames=[world[:,int(i)*250:int(i)*250+400].copy() for i in order]
    def stop(message):
        if message=='全景重叠检查 1–5':raise WorkflowCancelled()
    with task_context(stop),pytest.raises(WorkflowCancelled):panorama_preflight(frames)
