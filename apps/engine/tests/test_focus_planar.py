"""Planar memory optimization versus the previous interleaved RGB formulas."""
import cv2
import numpy as np
import pytest

from photorecipelab.quality_fusion import _focus_blend
from photorecipelab.task_control import WorkflowCancelled,task_context


def rgb_blend(images,winner,counts,levels):
    results=[];denominators=[]
    for index,image in enumerate(images):
        if counts[index]==0:continue
        g=[image.astype(np.float32)/255.]
        weights=[(winner==index).astype(np.float32)]
        for _ in range(levels):
            g.append(cv2.pyrDown(g[-1]));weights.append(cv2.pyrDown(weights[-1]))
        for level in range(levels+1):
            lap=g[level]
            if level<levels:
                cv2.subtract(lap,cv2.pyrUp(g[level+1],dstsize=(lap.shape[1],lap.shape[0])),dst=lap)
            lap*=weights[level][...,None]
            if len(results)<=level:results.append(lap);denominators.append(weights[level])
            else:results[level]+=lap;denominators[level]+=weights[level]
    for layer,denom in zip(results,denominators):layer/=np.maximum(denom[...,None],1e-7)
    result=results.pop()
    while results:
        layer=results.pop();result=cv2.pyrUp(result,dstsize=(layer.shape[1],layer.shape[0]))+layer
    result*=255.;result+=.5;np.clip(result,0,255,out=result)
    return result.astype(np.uint8)


@pytest.mark.parametrize('shape',[(1,1),(2,3),(31,47),(129,193)])
@pytest.mark.parametrize('levels',[1,3,5])
@pytest.mark.parametrize('selection',['single','split','mixed'])
def test_planar_blend_preserves_rgb_result_and_inputs(shape,levels,selection):
    rng=np.random.default_rng(601)
    images=[rng.integers(0,256,(*shape,3),dtype=np.uint8)[:,::-1] for _ in range(4)]
    originals=[im.copy() for im in images]
    for image in images:image.setflags(write=False)
    if selection=='single':winner=np.full(shape,2,np.uint16)
    elif selection=='split':winner=np.uint16(np.indices(shape)[1]>=shape[1]//2)
    else:winner=rng.integers(0,4,shape,dtype=np.uint16)
    counts=np.bincount(winner.ravel(),minlength=len(images))
    actual=_focus_blend(images,winner,counts,levels)
    expected=rgb_blend(images,winner,counts,levels)
    difference=np.abs(actual.astype(np.int16)-expected.astype(np.int16))
    # OpenCV's C1/C3 float kernels can straddle a final half-code boundary.
    assert difference.max()<=1
    assert difference.mean()<.001
    for before,after in zip(originals,images):np.testing.assert_array_equal(before,after)
    if selection=='single':np.testing.assert_array_equal(actual,images[2])


@pytest.mark.parametrize('phase',['融合焦点颜色通道 2/3','重建焦点颜色通道 2/3'])
def test_planar_colour_pass_is_cancellable(phase):
    images=[np.full((129,193,3),code,np.uint8) for code in [30,170]]
    winner=np.uint16(np.indices(images[0].shape[:2])[1]>96)
    counts=np.bincount(winner.ravel(),minlength=2)
    def cancel(message):
        if message==phase:raise WorkflowCancelled()
    with task_context(cancel),pytest.raises(WorkflowCancelled):_focus_blend(images,winner,counts,3)


def test_single_complete_source_uses_bounded_reads_without_pyramids(monkeypatch):
    class Frame:
        shape=(513,257,3)
        def __init__(self):self.reads=[]
        def __getitem__(self,rows):
            assert isinstance(rows,slice) and rows.start%128==0
            assert rows.stop-rows.start<=128
            end=min(rows.stop,self.shape[0]);self.reads.append((rows.start,end))
            return np.broadcast_to(np.uint8(np.arange(rows.start,end)%256)[:,None,None],
                                   (end-rows.start,*self.shape[1:]))
    def forbidden(*args,**kwargs):raise AssertionError('Single-source output must not construct a pyramid')
    monkeypatch.setattr(cv2,'pyrDown',forbidden);monkeypatch.setattr(cv2,'pyrUp',forbidden)
    frame=Frame();winner=np.ones(frame.shape[:2],np.uint16)
    result=_focus_blend([None,frame],winner,[0,winner.size],5,[None,None])
    assert frame.reads==[(0,128),(128,256),(256,384),(384,512),(512,513)]
    np.testing.assert_array_equal(result[:,0,0],np.uint8(np.arange(513)%256))
    assert result.dtype==np.uint8 and result.shape==frame.shape


def test_single_source_copy_preserves_exact_lazy_lut_and_owns_output():
    from photorecipelab.focus_photometry import _MappedFrame
    image=np.repeat(np.arange(256,dtype=np.uint8).reshape(16,16,1),3,axis=2)
    image.setflags(write=False)
    table=np.uint8(np.clip(np.arange(256,dtype=np.float64)/.9+.5,0,255))
    mapped=_MappedFrame(image,table);winner=np.zeros(image.shape[:2],np.uint16)
    output=_focus_blend([mapped,None],winner,[winner.size,0],5)
    np.testing.assert_array_equal(output,table[image])
    output[:]=0
    np.testing.assert_array_equal(image[...,0],np.arange(256).reshape(16,16))


def test_single_source_copy_is_cancellable_between_rows():
    image=np.full((257,17,3),120,np.uint8);winner=np.zeros(image.shape[:2],np.uint16)
    calls=0
    def cancel(message):
        nonlocal calls
        if message=='复制唯一获选的完整焦点源':
            calls+=1
            if calls==2:raise WorkflowCancelled()
    with task_context(cancel),pytest.raises(WorkflowCancelled):
        _focus_blend([image,image],winner,[winner.size,0],3)
    assert calls==2
