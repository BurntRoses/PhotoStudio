import cv2
import numpy as np
import pytest

from photorecipelab import burst_registration as registration
from photorecipelab.denoise_quality import denoise_burst
from photorecipelab.task_control import task_context,WorkflowCancelled


@pytest.mark.parametrize('inverse',[False,True])
@pytest.mark.parametrize('rows',[17,128,1000])
def test_composed_sampling_matches_original_source_and_exact_bilinear_support(monkeypatch,inverse,rows):
    rng=np.random.default_rng(51);source=rng.integers(0,256,(149,217,3),dtype=np.uint8)
    reference=rng.integers(0,256,source.shape,dtype=np.uint8)
    matrix=cv2.getRotationMatrix2D((108,74),1.1,.99);matrix[:,2]+=[2.2,-1.4]
    transform=matrix if inverse else cv2.invertAffineTransform(matrix)
    aligned=cv2.warpAffine(source,matrix,(217,149),flags=cv2.INTER_LINEAR|cv2.WARP_INVERSE_MAP)
    old_support=cv2.warpAffine(np.ones((149,217),np.float32),matrix,(217,149),flags=cv2.INTER_LINEAR|cv2.WARP_INVERSE_MAP)>=1-1e-6
    def known(*args):return np.full((61,97,2),[.75,-.4],np.float32),{'method':'known'}
    monkeypatch.setattr(registration,'_field',known);monkeypatch.setattr(registration,'STRIPE_ROWS',rows)
    out,valid,info=registration.refine_pair(reference,source,aligned,np.uint8(old_support)*255,
                                         {'transform':transform.tolist(),'transform_inverse':inverse})
    y,x=np.mgrid[:149,:217].astype(np.float32)
    rx=x+.75/(97/217);ry=y-.4/(61/149)
    mx=np.float32(matrix[0,0]*rx+matrix[0,1]*ry+matrix[0,2]);my=np.float32(matrix[1,0]*rx+matrix[1,1]*ry+matrix[1,2])
    fixed,fraction=cv2.convertMaps(mx,my,cv2.CV_16SC2)
    expected=cv2.remap(source,fixed,fraction,cv2.INTER_LINEAR)
    measured=cv2.remap(np.ones((149,217),np.float32),fixed,fraction,cv2.INTER_LINEAR)>=1-1e-6
    np.testing.assert_array_equal(out,expected)
    np.testing.assert_array_equal(valid,np.uint8(measured)*255)
    assert info['corrected_native_fraction']==1


def test_zero_field_keeps_exact_global_pixels_and_no_extra_sampling(monkeypatch):
    a=np.zeros((96,128,3),np.uint8);b=np.full_like(a,100);mask=np.full(a.shape[:2],255,np.uint8)
    monkeypatch.setattr(registration,'_field',lambda *args:(np.zeros((48,64,2),np.float32),{'method':'none'}))
    out,support,report=registration.refine_pair(a,b,b,mask,{})
    assert out is b and support is mask and report['corrected_native_fraction']==0


def test_unmodified_regions_keep_exact_global_pixels(monkeypatch):
    rng=np.random.default_rng(74);source=rng.integers(0,256,(96,128,3),dtype=np.uint8)
    aligned=source.copy();aligned[:,:64]=13;ref=np.zeros_like(source);mask=np.full(source.shape[:2],255,np.uint8)
    field=np.zeros((96,128,2),np.float32);field[:,80:,0]=1
    monkeypatch.setattr(registration,'_field',lambda *args:(field,{'method':'known'}))
    out,_,_=registration.refine_pair(ref,source,aligned,mask,{'transform':[[1,0,0],[0,1,0]],'transform_inverse':False})
    np.testing.assert_array_equal(out[:,:79],aligned[:,:79])


def scene():
    y,x=np.mgrid[:192,:288].astype(np.float32)
    truth=np.stack([100+25*np.sin(x*.57)+20*np.cos(y*.11),
                    120+30*np.sin(x*.2+y*.19),95+25*np.cos(y*.3+x*.27)],axis=2)
    return np.uint8(np.clip(truth+.5,0,255)),x,y


def test_actual_dis_corrects_known_local_warp_and_improves_noisy_fusion():
    truth,x,y=scene();rng=np.random.default_rng(20261107);images=[];corrected=[]
    for i in range(7):
        clean=cv2.remap(truth,x-(i-3)/3*3*np.sin(y/39),y,cv2.INTER_LINEAR,borderMode=cv2.BORDER_REFLECT_101)
        images.append(np.uint8(np.clip(clean.astype(float)+rng.normal(0,10,clean.shape)+.5,0,255)))
    before=[im.copy() for im in images];mask=np.full(truth.shape[:2],255,np.uint8)
    for i,im in enumerate(images):
        out,support,report=registration.refine_pair(images[3],im,im,mask,
            {'transform':[[1,0,0],[0,1,0]],'transform_inverse':False})
        assert np.all(support==255)
        corrected.append(out)
    region=np.s_[12:-12,12:-12]
    old=denoise_burst(images)[0];new=denoise_burst(corrected)[0]
    old_mse=np.mean((old[region].astype(float)-truth[region])**2)
    new_mse=np.mean((new[region].astype(float)-truth[region])**2)
    assert new_mse<old_mse*.5
    for a,b in zip(images,before):np.testing.assert_array_equal(a,b)
    assert corrected[3] is images[3]


def test_featureless_clean_identity_and_narrow_analysis_do_not_invent_motion(monkeypatch):
    a=np.full((96,128,3),90,np.uint8);mask=np.full(a.shape[:2],255,np.uint8)
    def forbidden(*args):raise AssertionError('must bypass')
    monkeypatch.setattr(registration,'_flow',forbidden)
    out,_,report=registration.refine_pair(a,a.copy(),a.copy(),mask,{})
    np.testing.assert_array_equal(out,a);assert report['method']=='identity'
    b=np.full((32,4000,3),100,np.uint8);a=np.zeros_like(b)
    out,_,report=registration.refine_pair(a,b,b,np.full(a.shape[:2],255,np.uint8),{})
    assert out is b and report['method']=='skipped'


@pytest.mark.parametrize('stage',['估计局部正向位移','核对局部反向一致性','从原工作帧一次采样局部配准'])
def test_cancel_between_native_flow_and_sampling(stage):
    truth,_,_=scene();other=np.roll(truth,2,axis=1)
    def cancel(message):
        if message==stage:raise WorkflowCancelled()
    with task_context(cancel),pytest.raises(WorkflowCancelled):
        registration.refine_pair(truth,other,other,np.full(truth.shape[:2],255,np.uint8),
            {'transform':[[1,0,0],[0,1,0]],'transform_inverse':False})
