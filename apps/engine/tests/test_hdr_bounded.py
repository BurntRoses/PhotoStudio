"""Exact differential checks for bounded HDR preparation (no new quality claim)."""
import cv2
import numpy as np
import pytest

from photorecipelab import hdr_quality as hdr
from photorecipelab.task_control import WorkflowCancelled, task_context


def sorted_curve(source, target, valid):
    """Pre-optimization sorting estimator, independent of the new histograms."""
    stride=max(1,int(np.ceil(max(source.shape)/512)))
    a=source[::stride,::stride];b=target[::stride,::stride]
    good=(a>3)&(a<252)&(b>3)&(b<252)
    if valid is not None:good &= valid[::stride,::stride]
    a=a[good];b=b[good]
    if a.size<32:return None,{'status':'insufficient_overlap','samples':int(a.size)}
    bins=(a.astype(np.uint16)*96)//256
    order=np.argsort(bins);bins=bins[order];a=a[order];b=b[order]
    limits=np.r_[0,np.flatnonzero(np.diff(bins))+1,len(bins)]
    xs=[];ys=[];weights=[]
    for start,end in zip(limits[:-1],limits[1:]):
        if end-start<8:continue
        xs.append(float(np.median(a[start:end])));ys.append(float(np.median(b[start:end]))/255)
        weights.append(end-start)
    if len(xs)<4:
        ratio=float(np.median(b/np.maximum(a,1)))
        return (np.clip(np.arange(256,dtype=np.float32)*ratio/255,0,1),3,252),{
            'status':'limited_levels','samples':int(a.size),'levels':len(xs),
            'normalization':'median-ratio-fallback'}
    lut=np.interp(np.arange(256),xs,hdr._monotone(ys,weights)).astype(np.float32)
    return (lut,xs[0],xs[-1]),{'status':'fitted','samples':int(a.size),'levels':len(xs),
                             'source_domain':[xs[0],xs[-1]]}


@pytest.mark.parametrize('seed',range(8))
@pytest.mark.parametrize('kind',['random','limited','sparse','clipped'])
def test_response_matches_sorting_estimator(seed,kind):
    rng=np.random.default_rng(seed)
    shape=[(17,19),(129,97),(513,1025),(1,256)][seed%4]
    a=rng.integers(0,256,shape,dtype=np.uint8);b=rng.integers(0,256,shape,dtype=np.uint8)
    valid=rng.random(shape)>.21 if seed%2 else None
    if kind=='limited':a[:]=np.where(a<128,80,160)
    if kind=='sparse':valid=rng.random(shape)<.01
    if kind=='clipped':b[:]=np.where(b<128,0,255)
    expected,report=sorted_curve(a,b,valid)
    actual,actual_report=hdr.response_curve(a,b,valid)
    assert report==actual_report
    if expected is None:assert actual is None
    else:
        np.testing.assert_array_equal(expected[0],actual[0])
        assert expected[1:]==actual[1:]


@pytest.mark.parametrize('shape',[(1,1),(1,257),(129,7),(257,1025)])
@pytest.mark.parametrize('kind',['random','clipped'])
def test_reference_histogram_retains_full_image_median(shape,kind):
    image=np.random.default_rng(23).integers(0,256,(*shape,3),dtype=np.uint8)
    if kind=='clipped':image[:]=np.where(image<128,0,255)
    gray=cv2.cvtColor(image,cv2.COLOR_BGR2GRAY)
    good=gray[(gray>20)&(gray<235)]
    assert hdr._reference_median(image)==float(np.median(good if good.size else gray))


def test_selected_reference_skips_automatic_metering(monkeypatch):
    image=np.full((130,64,3),80,np.uint8)
    def forbidden(*args):raise AssertionError('selected reference must not be metered')
    monkeypatch.setattr(hdr,'_reference_median',forbidden)
    monkeypatch.setattr(hdr,'_reference_uncertainty',forbidden)
    prepared,mask,report=hdr.prepare_exposure([image,image.copy()],reference_index=0)
    assert not mask.any() and report['reference_index']==0
    assert prepared[0] is image


@pytest.mark.parametrize('shape',[(1,1),(2,3),(257,1),(257,7),(259,321)])
@pytest.mark.parametrize('rows',[17,128,1000])
def test_stripe_residual_has_identical_blur_and_threshold(shape,rows):
    rng=np.random.default_rng(104)
    source=rng.integers(0,256,shape,dtype=np.uint8)
    target=rng.integers(0,256,shape,dtype=np.uint8)
    lut=np.linspace(.03,.97,256,dtype=np.float32);low=31.5;high=223.5
    residual=lut[source]-target.astype(np.float32)/255
    below=source<low;above=source>high
    residual[below]=np.minimum(residual[below],0)
    residual[above]=np.maximum(residual[above],0)
    expected=cv2.GaussianBlur(np.abs(residual),(0,0),.8)
    actual=np.zeros(shape,np.float32)
    hdr._motion_residual(source,target,(lut,low,high),actual,rows=rows)
    np.testing.assert_array_equal(actual,expected)
    for threshold in [0,.1,.5,float(expected.flat[expected.size//2])]:
        np.testing.assert_array_equal(actual>threshold,expected>threshold)


def test_uncertainty_indexing_is_lossless_for_every_extrema_pair():
    a,b=np.meshgrid(np.arange(256,dtype=np.uint8),np.arange(256,dtype=np.uint8))
    reference=np.stack([a,b,a],axis=2)
    expected=np.maximum(np.clip((reference.max(axis=2).astype(np.float32)-235)/17,0,1),
                        np.clip((12-reference.min(axis=2).astype(np.float32))/9,0,1))
    moving=(a%3)==0
    codes,count=hdr._reference_uncertainty(reference,moving)
    np.testing.assert_array_equal(hdr._CLIP_LEVELS[codes],expected)
    assert codes.nbytes==expected.nbytes//4
    clipped=np.any((reference<=3)|(reference>=252),axis=2)
    assert count==np.count_nonzero(clipped&moving)


@pytest.mark.parametrize('phase',['测量参考曝光','检查曝光通道差异','检查参考帧剪裁'])
def test_bounded_passes_are_cancellable(phase):
    image=np.full((260,7,3),80,np.uint8);seen=[]
    def cancel(message):
        if message==phase:
            seen.append(message)
            if len(seen)==2:raise WorkflowCancelled()
    with task_context(cancel),pytest.raises(WorkflowCancelled):
        if phase=='测量参考曝光':hdr._reference_median(image)
        elif phase=='检查参考帧剪裁':hdr._reference_uncertainty(image,np.ones(image.shape[:2],bool))
        else:hdr._motion_residual(image[...,0],image[...,1],(np.arange(256,dtype=np.float32)/255,3,252),
                                 np.zeros(image.shape[:2],np.float32))
