"""Missing warp pixels must never become focus evidence or editable sources."""
import cv2
import numpy as np
import pytest

from photorecipelab.quality_fusion import focus_fusion,_focus_blend
from photorecipelab.operations import run_workflow
from photorecipelab.focus_review import export_confirmed


def scene(kind='border',seed=91):
    rng=np.random.default_rng(seed);h,w=160,240
    sharp=cv2.GaussianBlur(rng.integers(30,220,(h,w,3),dtype=np.uint8),(0,0),.6)
    blurred=cv2.GaussianBlur(sharp,(0,0),2.5)
    images=[blurred.copy(),sharp.copy(),blurred.copy()]
    images[0][:,:120]=sharp[:,:120]
    images[2][:,120:]=sharp[:,120:]
    masks=[np.full((h,w),255,np.uint8),None,np.full((h,w),255,np.uint8)]
    if kind=='border':masks[0][:,:28]=0;masks[2][:,-31:]=0
    elif kind=='hole':masks[0][40:110,50:110]=0;masks[2][70:130,150:210]=0
    else:masks[0][:]=0;masks[2][:]=0
    return images,masks,sharp


@pytest.mark.parametrize('kind',['border','hole','empty'])
@pytest.mark.parametrize('smoothing',[1.,3.,8.])
def test_missing_values_are_irrelevant_to_scores_pyramids_and_provenance(kind,smoothing):
    images,masks,_=scene(kind);rng=np.random.default_rng(79)
    black=[im.copy() for im in images];random=[im.copy() for im in images]
    for a,b,mask in zip(black,random,masks):
        if mask is not None:
            a[mask==0]=0;b[mask==0]=rng.integers(0,256,(np.count_nonzero(mask==0),3),dtype=np.uint8)
    first=focus_fusion(black,smoothing=smoothing,valid_masks=masks,source_indices=True)
    second=focus_fusion(random,smoothing=smoothing,valid_masks=masks,source_indices=True)
    for a,b in zip(first[:3],second[:3]):np.testing.assert_array_equal(a,b)
    assert first[3]==second[3]
    for index,mask in enumerate(masks):
        if mask is not None:assert not np.any((first[1]==index)&(mask==0))


@pytest.mark.parametrize('code',[0,17,150,255])
def test_constant_reference_has_no_false_black_border_or_halo(code):
    reference=np.full((160,240,3),code,np.uint8);bad=reference.copy();bad[:,:32]=255-code
    mask=np.full(reference.shape[:2],255,np.uint8);mask[:,:32]=0
    result,source,confidence,_=focus_fusion([reference,bad],valid_masks=[None,mask],reference_index=0,source_indices=True)
    np.testing.assert_array_equal(result,reference)
    assert not np.any(source==1) and not confidence.any()


def test_normalized_pyramids_remove_unknown_values_with_both_sources_active():
    h,w=129,193;rng=np.random.default_rng(89)
    images=[np.full((h,w,3),125,np.uint8) for _ in range(2)]
    mask=np.full((h,w),255,np.uint8);mask[:,:29]=0;mask[40:70,70:90]=0
    images[1][mask==0]=rng.integers(0,256,(np.sum(mask==0),3),dtype=np.uint8)
    winner=np.uint16(np.indices((h,w))[1]>95);winner[mask==0]=0
    counts=np.bincount(winner.ravel(),minlength=2)
    result=_focus_blend(images,winner,counts,5,[None,mask])
    np.testing.assert_array_equal(result,np.full_like(result,125))


def test_complete_masks_and_legacy_path_are_identical():
    images,_,_=scene();full=np.full(images[0].shape[:2],255,np.uint8)
    previous=focus_fusion(images,source_indices=True)
    current=focus_fusion(images,source_indices=True,valid_masks=[full]*len(images),reference_index=1)
    for a,b in zip(previous[:3],current[:3]):np.testing.assert_array_equal(a,b)
    assert previous[3]==current[3]


def test_shared_dense_detail_rescue_excludes_missing_derivative_neighborhood():
    rng=np.random.default_rng(23)
    sharp=rng.integers(30,220,(160,240,3),dtype=np.uint8)
    reference=cv2.GaussianBlur(sharp,(0,0),2)
    mask=np.full(reference.shape[:2],255,np.uint8);mask[:,:31]=0;mask[70:100,90:120]=0
    bad=sharp.copy();bad[mask==0]=0
    changed=bad.copy();changed[mask==0]=rng.integers(0,256,(np.sum(mask==0),3),dtype=np.uint8)
    a=focus_fusion([reference,bad],valid_masks=[None,mask],reference_index=0,source_indices=True)
    b=focus_fusion([reference,changed],valid_masks=[None,mask],reference_index=0,source_indices=True)
    assert a[3]['shared_detail_rescue_frames']==[1]
    for x,y in zip(a[:3],b[:3]):np.testing.assert_array_equal(x,y)


def test_neighborhood_cleanup_cannot_reintroduce_invalid_source(monkeypatch):
    images,masks,_=scene()
    monkeypatch.setattr('photorecipelab.quality_fusion._focus_consistency',lambda winner,frames:np.zeros_like(winner))
    _,source,_,_=focus_fusion(images,valid_masks=masks,source_indices=True)
    assert not np.any((source==0)&(masks[0]==0))


@pytest.mark.parametrize('index',[-2,3,True,.5,float('nan')])
def test_invalid_geometry_reference(index):
    images,_,_=scene()
    with pytest.raises(ValueError,match='参考帧'):focus_fusion(images,reference_index=index)


@pytest.mark.parametrize('kind',['count','shape','dtype','codes','reference'])
def test_invalid_masks(kind):
    images,masks,_=scene()
    if kind=='count':masks=masks[:1]
    elif kind=='shape':masks[0]=masks[0][:-1]
    elif kind=='dtype':masks[0]=masks[0].astype(bool)
    elif kind=='codes':masks[0][1,1]=1
    else:masks[1]=masks[0]
    with pytest.raises(ValueError):focus_fusion(images,valid_masks=masks)


@pytest.fixture
def masked_preview(tmp_path,monkeypatch):
    from photorecipelab import operations as ops
    images,masks,_=scene();paths=[]
    for i,image in enumerate(images):
        path=tmp_path/f'{i}.png';assert cv2.imwrite(str(path),image);paths.append(path)
    seen=[]
    def load(*args,**kwargs):
        assert kwargs['with_masks'] is True;seen.append(kwargs)
        return images,{'aligned':True,'cropped':False,'reference_index':1},masks
    monkeypatch.setattr(ops,'_load_all',load)
    folder=tmp_path/'preview'
    result=run_workflow('focus',paths,folder,max_edge=0,auto_crop=False,parameters={'focus_stage':'preview'})
    assert seen
    receipt=result['focus_preparation'];assert receipt['version']==2 and receipt['masked_frames']==[0,2]
    coverage=cv2.imread(str(folder/'focus_coverage.tiff'),cv2.IMREAD_UNCHANGED)
    expected=np.full(images[0].shape[:2],3,np.uint16)
    for mask in masks:
        if mask is not None:expected-=np.uint16(mask==0)
    np.testing.assert_array_equal(coverage,expected)
    return folder,result,paths


def test_masked_confirmation_copies_candidate_and_coverage(masked_preview,tmp_path,monkeypatch):
    folder,data,paths=masked_preview
    for path in paths:path.unlink()
    def forbidden(*args,**kwargs):raise AssertionError('must not repeat original decode or fusion')
    monkeypatch.setattr('photorecipelab.operations.read_image',forbidden)
    monkeypatch.setattr('photorecipelab.quality_fusion.focus_fusion',forbidden)
    dest=tmp_path/'confirmed';result=export_confirmed(folder,data['focus_preparation'],dest,'parent')
    assert (dest/'focus_stack.png').read_bytes()==(folder/'focus_candidate.png').read_bytes()
    assert (dest/'focus_coverage.tiff').read_bytes()==(folder/'focus_coverage.tiff').read_bytes()
    assert 'focus_coverage.tiff' in result['outputs']


@pytest.mark.parametrize('name',['focus_valid/0000.png','focus_valid/0002.png','focus_coverage.tiff'])
def test_mask_or_coverage_changes_reject_confirmation(masked_preview,tmp_path,name):
    folder,data,_=masked_preview;(folder/name).write_bytes(b'changed')
    with pytest.raises(ValueError,match='已改变'):export_confirmed(folder,data['focus_preparation'],tmp_path/'bad','parent')


def test_manual_patch_cannot_copy_missing_source_pixels(masked_preview,tmp_path):
    folder,data,_=masked_preview
    with pytest.raises(ValueError,match='无效像素'):
        export_confirmed(folder,data['focus_preparation'],tmp_path/'bad','parent',[{'frame':0,'rect':[0,20,50,50]}])
    dest=tmp_path/'good'
    export_confirmed(folder,data['focus_preparation'],dest,'parent',[{'frame':0,'rect':[40,20,50,50]}])
    source=cv2.imread(str(folder/'focus_frames/0000.png'));result=cv2.imread(str(dest/'focus_stack.png'))
    np.testing.assert_array_equal(source[20:70,40:90],result[20:70,40:90])
