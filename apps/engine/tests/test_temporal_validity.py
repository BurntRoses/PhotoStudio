"""Temporal mixtures use actual observations, independently of black content."""
import importlib
import json
import time
import zipfile

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from photorecipelab import operations
from photorecipelab.temporal_quality import slice_sequence
from photorecipelab.scene_quality import time_gradient
from photorecipelab.time_composite import masked_midtones
from photorecipelab.temporal_review import export_confirmed
from photorecipelab.task_control import task_context, WorkflowCancelled


def scene(kind='border'):
    rng=np.random.default_rng(20261107)
    images=[rng.integers(0,256,(67,99,3),dtype=np.uint8) for _ in range(3)]
    masks=[np.full((67,99),255,np.uint8),None,np.full((67,99),255,np.uint8)]
    if kind=='border':masks[0][:,:25]=0;masks[2][:,-29:]=0
    elif kind=='hole':masks[0][12:54,18:69]=0;masks[2][23:59,30:79]=0
    else:masks[0][:]=0;masks[2][:]=0
    return images,masks


def run(images,masks,kind,**options):
    fn=slice_sequence if kind=='timeslice' else time_gradient
    return fn(images,valid_masks=masks,return_plan=True,return_support=True,**options)


def independent(images,masks,plan,space,factors):
    shape=images[0].shape;out=np.zeros(shape,np.float64);count=np.zeros(shape[:2],np.uint8)
    for p,(lo,hi,alpha) in enumerate(zip(plan['lower'],plan['upper'],plan['alpha'])):
        region=(slice(None),p) if plan['axis']=='x' else (p,slice(None))
        numerator=np.zeros(images[0][region].shape,np.float64);denominator=np.zeros(numerator.shape[:1],np.float64)
        pairs=[(int(lo),1.)] if lo==hi else [(int(lo),1-float(alpha)),(int(hi),float(alpha))]
        for index,weight in pairs:
            observed=np.ones(denominator.shape,bool) if masks[index] is None else masks[index][region]==255
            value=np.clip(images[index][region].astype(np.float64)*factors[index],0,255)/255
            if space=='linear':value=np.where(value<=.04045,value/12.92,((value+.055)/1.055)**2.4)
            numerator+=value*(observed*weight)[:,None];denominator+=observed*weight
            count[region]+=np.uint8(observed & (weight>0))
        value=np.divide(numerator,denominator[:,None],out=np.zeros_like(numerator),where=denominator[:,None]>0)
        if space=='linear':value=np.where(value<=.0031308,value*12.92,1.055*value**(1/2.4)-.055)
        out[region]=value*255
    return np.uint8(np.clip(out+.5,0,255)),count


@pytest.mark.parametrize('kind',['timeslice','gradient_blend'])
@pytest.mark.parametrize('direction',['horizontal','vertical'])
@pytest.mark.parametrize('space',['linear','srgb'])
@pytest.mark.parametrize('mask_kind',['border','hole','empty'])
def test_valid_mixtures_match_independent_double_precision(kind,direction,space,mask_kind):
    images,masks=scene(mask_kind)
    for a in [*images,*[m for m in masks if m is not None]]:a.setflags(write=False)
    options={'direction':direction,'colour_space':space}
    if kind=='timeslice':options['feather']=.5
    values=run(images,masks,kind,**options);actual,plan,support=values[0],values[-2],values[-1]
    report=values[-3];factors=report.get('exposure_factors',[1]*3)
    expected,counts=independent(images,masks,plan,space,factors)
    assert np.max(abs(actual.astype(int)-expected.astype(int)))<=1
    np.testing.assert_array_equal(support,counts)
    assert report['geometry_support']['unsupported_pixels']==int(np.sum(counts==0))
    assert not actual[counts==0].any()


@pytest.mark.parametrize('kind',['timeslice','gradient_blend'])
@pytest.mark.parametrize('mask_kind',['border','hole','empty'])
@pytest.mark.parametrize('space',['linear','srgb'])
def test_unknown_bytes_cannot_change_pixels_metering_or_report(kind,mask_kind,space):
    images,masks=scene(mask_kind);other=[im.copy() for im in images]
    for a,b,m in zip(images,other,masks):
        if m is not None:a[m==0]=0;b[m==0]=255
    options={'colour_space':space}
    if kind=='timeslice':options['feather']=.5
    else:options['exposure_match']='relative'
    a=run(images,masks,kind,**options);b=run(other,masks,kind,**options)
    for x,y in zip(a,b):
        if isinstance(x,np.ndarray):np.testing.assert_array_equal(x,y)
        elif isinstance(x,dict) and 'lower' not in x:assert x==y
    if kind=='gradient_blend' and mask_kind=='empty':assert a[-3]['unmeasurable_exposure_frames']==[0,2]


@pytest.mark.parametrize('kind',['timeslice','gradient_blend'])
@pytest.mark.parametrize('code',[0,17,150,255])
def test_single_observed_source_keeps_exact_black_or_colour(kind,code):
    images,masks=scene('hole');images=[np.full_like(im,code) for im in images]
    options={'feather':.5} if kind=='timeslice' else {}
    values=run(images,masks,kind,**options);out,support=values[0],values[-1]
    assert np.all(out[support>0]==code)
    np.testing.assert_array_equal(out[support==0],0)


@pytest.mark.parametrize('kind',['timeslice','gradient_blend'])
def test_full_masks_keep_exact_default_pixels_report_and_no_extra_support(kind):
    images,_=scene();full=np.full(images[0].shape[:2],255,np.uint8)
    a=run(images,None,kind);b=run(images,[full]*3,kind)
    for x,y in zip(a,b):
        if isinstance(x,np.ndarray):np.testing.assert_array_equal(x,y)
        elif isinstance(x,dict) and 'lower' not in x:assert x==y
    assert a[-1] is None and b[-1] is None


def test_hard_slice_does_not_borrow_from_an_unplanned_time():
    images,masks=scene('empty');out,_,report,plan,support=run(images,masks,'timeslice')
    first=plan['lower']==0
    assert np.all(support[:,first]==0) and not out[:,first].any()
    assert report['geometry_support']['unsupported_pixels']>0


def test_exposure_median_uses_only_observed_values_and_legacy_trimming():
    images,masks=scene('hole');image=images[0];mask=masks[0]
    gray=cv2.cvtColor(image,cv2.COLOR_BGR2GRAY)[mask==255]
    middle=gray[(gray>12)&(gray<243)]
    expected=np.median(middle if len(middle)>len(gray)*.04 else gray)
    assert masked_midtones(image,mask)==expected
    assert masked_midtones(image,np.zeros_like(mask)) is None


@pytest.mark.parametrize('bad',['count','dtype','shape','codes'])
def test_malformed_masks_rejected(bad):
    images,masks=scene()
    if bad=='count':masks=masks[:1]
    elif bad=='dtype':masks[0]=masks[0].astype(bool)
    elif bad=='shape':masks[0]=masks[0][:-1]
    else:masks[0][0,0]=1
    for kind in ['timeslice','gradient_blend']:
        with pytest.raises(ValueError,match='掩膜'):run(images,masks,kind)


def test_gradient_stripes_are_exact_with_missing_observations():
    images,masks=scene('hole')
    a=run(images,masks,'gradient_blend',stripe=7);b=run(images,masks,'gradient_blend',stripe=128)
    np.testing.assert_array_equal(a[0],b[0]);np.testing.assert_array_equal(a[-1],b[-1])


@pytest.fixture(params=['timeslice','gradient_blend'])
def preview(tmp_path,monkeypatch,request):
    images,masks=scene();paths=[]
    for i,image in enumerate(images):
        path=tmp_path/f'{i}.png';assert cv2.imwrite(str(path),image);paths.append(path)
    def load(*args,**kwargs):
        assert kwargs['with_masks'] is True
        return images,{'aligned':True,'cropped':False,'reference_index':1},masks
    monkeypatch.setattr(operations,'_load_all',load)
    folder=tmp_path/'preview';kind=request.param
    parameters={'temporal_stage':'preview'}
    if kind=='timeslice':parameters['feather']=.5
    data=operations.run_workflow(kind,paths,folder,0,auto_align=True,auto_crop=False,parameters=parameters)
    assert data['temporal_preparation']['version']==2
    return paths,folder,data,images,masks,kind


def test_confirmation_freezes_exact_geometry_and_never_reprocesses(preview,tmp_path,monkeypatch):
    paths,folder,data,images,masks,kind=preview
    plan=json.loads((folder/'temporal_sources.json').read_text());assert plan['version']==2
    with zipfile.ZipFile(folder/'temporal_masks.zip') as archive:
        assert archive.namelist()==['0000.png','0002.png']
        for i in [0,2]:np.testing.assert_array_equal(masks[i],cv2.imdecode(np.frombuffer(archive.read(f'{i:04d}.png'),np.uint8),cv2.IMREAD_UNCHANGED))
    def forbidden(*a,**kw):raise AssertionError('confirmation must not decode or mix')
    for path in paths:path.unlink()
    monkeypatch.setattr(operations,'read_image',forbidden)
    monkeypatch.setattr('photorecipelab.time_composite.render_plan',forbidden)
    result=export_confirmed(folder,data['temporal_preparation'],tmp_path/'out','parent')
    name='timeslice.png' if kind=='timeslice' else 'time_gradient.png'
    for original,final in [('temporal_candidate.png',name),('temporal_sources.json','temporal_sources.json'),
                           ('temporal_masks.zip','temporal_masks.zip'),('temporal_support.png','temporal_support.png')]:
        assert (folder/original).read_bytes()==(tmp_path/'out'/final).read_bytes()
    assert result['temporal_confirmation']['temporal_recomputed'] is False


@pytest.mark.parametrize('name',['temporal_masks.zip','temporal_support.png','downgrade'])
def test_confirmation_rejects_changed_or_removed_support(preview,tmp_path,name):
    _,folder,data,_,_,_=preview;receipt=data['temporal_preparation']
    if name=='downgrade':
        receipt={**receipt,'version':1,'hashes':{k:v for k,v in receipt['hashes'].items() if k not in {'temporal_masks.zip','temporal_support.png'}}}
    else:(folder/name).write_bytes(b'changed')
    with pytest.raises(ValueError):export_confirmed(folder,receipt,tmp_path/'bad','parent')


def test_v2_api_restart_retry_and_origin(preview,tmp_path,monkeypatch):
    _,folder,data,_,_,kind=preview;api=importlib.import_module('photorecipelab.app')
    monkeypatch.setattr(api,'OUTPUTS',tmp_path);monkeypatch.setattr(api,'JOBS',{});monkeypatch.setattr(api,'FUTURES',{})
    parent='0123456789abcdef';folder.rename(tmp_path/parent)
    (tmp_path/parent/'job.json').write_text(json.dumps({'id':parent,'method':kind,'status':'finished','result':data}))
    client=TestClient(api.app);url=f'/api/jobs/{parent}/temporal-export'
    assert client.post(url,json={},headers={'Origin':'https://elsewhere.example'}).status_code==403
    def wait(job):
        for _ in range(300):
            state=client.get('/api/jobs/'+job).json()
            if state['status'] in {'finished','failed','cancelled'}:return state
            time.sleep(.01)
        pytest.fail('temporal confirmation timed out')
    response=client.post(url,json={});assert response.status_code==200,response.text
    job=response.json()['job_id'];assert wait(job)['status']=='finished'
    api.JOBS.clear();response=client.post('/api/jobs/'+job+'/retry');assert response.status_code==200,response.text
    assert wait(response.json()['job_id'])['status']=='finished'
    for future in list(api.FUTURES.values()):future.result(timeout=10)


@pytest.mark.parametrize('phase',['检查时域几何有效区域','合成时域片段与归一化权重','测量有效时域曝光'])
def test_masked_stages_can_be_cancelled(phase):
    images,masks=scene()
    def stop(message):
        if message==phase:raise WorkflowCancelled()
    with task_context(stop),pytest.raises(WorkflowCancelled):run(images,masks,'gradient_blend',exposure_match='relative')
