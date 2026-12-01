"""The panorama overlap gate must admit actual SIFT-recoverable geometry."""
import cv2
import numpy as np
import pytest

from photorecipelab.panorama_quality import panorama_preflight
from photorecipelab.panorama_geometry import estimate_cameras
from photorecipelab.task_control import task_context, WorkflowCancelled


def views():
    rng=np.random.default_rng(237)
    photo=np.full((600,800,3),70,np.uint8)
    for _ in range(1800):
        x,y=rng.integers([0,0],[800,600]);radius=int(rng.integers(1,7))
        color=tuple(int(c) for c in rng.integers(20,235,3))
        cv2.circle(photo,(int(x),int(y)),radius,color,-1,cv2.LINE_AA)
    K=np.float64([[600,0,400],[0,600,300],[0,0,1]])
    zoom=K.copy();zoom[0,0]*=4;zoom[1,1]*=4
    rotation=cv2.Rodrigues(np.float64([0,.04,0]))[0]
    homography=zoom@rotation@np.linalg.inv(K)
    return [photo,cv2.warpPerspective(photo,homography,(800,600))]


def test_scale_invariant_recovery_is_reachable_before_camera_estimation():
    images=views();cv2.setRNGSeed(237)
    report=panorama_preflight(images)
    assert report['orb_components']==2
    assert report['connected'] and report['final_components']==1
    assert report['sift_pairs_evaluated']==1
    assert len(report['valid_overlap_edges'])==1
    edge=report['valid_overlap_edges'][0]
    assert edge['feature']=='SIFT' and edge['inliers']>=12 and edge['inlier_ratio']>=.4
    # This is the real estimator, with no monkeypatched features or transforms.
    _,cameras,component,_=estimate_cameras(images,.5)
    assert len(cameras)==2 and component==[0,1]


def test_connected_orb_graph_does_not_allocate_sift_features():
    image=views()[0]
    report=panorama_preflight([image[:,:600],image[:,200:]])
    assert report['connected'] and report['orb_components']==1
    assert report['sift_pairs_evaluated']==0 and report['sift_keypoints']==[0,0]


def test_scale_recovery_respects_requested_minimum_geometric_evidence():
    report=panorama_preflight(views(),min_matches=80)
    assert not report['connected']


def test_scale_matching_remains_cancellable():
    def cancel(message):
        if message.startswith('全景尺度不变重叠检查'):raise WorkflowCancelled()
    with task_context(cancel),pytest.raises(WorkflowCancelled):panorama_preflight(views())
