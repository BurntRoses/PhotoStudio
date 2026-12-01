"""Linear/source fidelity, display chromaticity and native-depth review."""
import importlib,json,time
from pathlib import Path
import cv2
import numpy as np
import pytest
from PIL import Image
from astropy.io import fits
import tifffile
from fastapi.testclient import TestClient
from photorecipelab.startrail_quality import combine,display_planes,corrections,capture_timing
from photorecipelab.startrail_review import FILES,export_confirmed
from photorecipelab.operations import run_workflow,WorkflowError
from photorecipelab.task_control import task_context,WorkflowCancelled


def fake(images):
    reads=[]
    def reader(path,edge,encoding='srgb'):
        reads.append((int(path.name),edge,encoding))
        return images[int(path.name)].copy(),{'working_space':'linear sRGB','source_bit_depth':32}
    return [Path(str(i)) for i in range(len(images))],reader,reads


@pytest.mark.parametrize('mode',['luminance','channel'])
def test_fixed_camera_source_indices_match_independent_linear_reference(mode):
    images=list(np.random.default_rng(20261107).uniform(0,3,(7,37,53,3)).astype(np.float32));paths,reader,reads=fake(images)
    result,indices,report=combine(paths,reader,0,{'startrail_pixel_mode':mode},stripe_rows=7)
    stack=np.stack(images);y,x=np.indices(images[0].shape[:2])
    if mode=='luminance':
        lum=stack[:,:,:,0]*np.float32(.2126)+stack[:,:,:,1]*np.float32(.7152)+stack[:,:,:,2]*np.float32(.0722)
        expected=np.argmax(lum,axis=0);oracle=stack[expected,y,x]
        np.testing.assert_array_equal(result,oracle);np.testing.assert_array_equal(indices,expected)
    else:
        # cv2.max is the independent mature primitive; equal-channel ties keep first.
        expected=images[0].copy()
        for image in images[1:]:expected=cv2.max(expected,image)
        np.testing.assert_array_equal(result,expected);np.testing.assert_array_equal(indices,np.argmax(stack,axis=0))
    assert indices.dtype==np.uint16 and len(reads)==len(images) and report['decode_passes']==1


def test_source_indices_do_not_wrap_above_255_and_ties_keep_first():
    images=[np.full((16,16,3),i*.001,np.float32) for i in range(300)]
    images.append(images[-1].copy());paths,reader,_=fake(images)
    _,idx,_=combine(paths,reader,0,{})
    assert np.all(idx==299)


@pytest.mark.parametrize('strength',[0,.7,1])
def test_display_retains_common_rgb_gain_for_saturated_colour(strength):
    rgb=np.array([[[.5,.2,.1],[1.2,.2,.1],[2,1,.5],[4,2,1]]],np.float32)
    before=rgb.copy();eight,high,gate,report=display_planes(rgb,strength,stripe_rows=1)
    def decode(codes):
        v=codes.astype(float)/65535
        return np.where(v<=.04045,v/12.92,((v+.055)/1.055)**2.4)
    linear=decode(high)
    gains=linear/rgb
    assert np.max(gains.max(axis=2)-gains.min(axis=2))<.00012
    assert linear.max()<=1 and gate[0,1]<255 and not report['linear_FITS_tonemapped']
    np.testing.assert_array_equal(rgb,before)
    np.testing.assert_array_equal(eight,np.uint8(np.clip(np.where(linear<=.0031308,linear*12.92,1.055*linear**(1/2.4)-.055)*255+.5,0,255)))


def test_highlight_mapping_is_monotonic_smooth_and_stripe_invariant():
    levels=np.linspace(0,4,4097,dtype=np.float32)
    rgb=np.broadcast_to(levels[None,:,None]*[1.,.4,.1],(17,len(levels),3)).astype(np.float32).copy()
    a=display_planes(rgb,.7,stripe_rows=1);b=display_planes(rgb,.7,stripe_rows=128)
    for i in (0,1,2):np.testing.assert_array_equal(a[i],b[i])
    assert np.all(np.diff(a[1][0,:,0].astype(int))>=0)
    # Below shoulder knee .825, retain input display encoding exactly.
    low=rgb[0,levels<.825];expected=np.uint16(np.clip(np.where(low<=.0031308,low*12.92,1.055*low**(1/2.4)-.055)*65535+.5,0,65535))
    np.testing.assert_array_equal(a[1][0,levels<.825],expected)


def test_corrections_keep_twilight_endpoints_and_skip_unreliable():
    def rows(ev):return [{'log2_luminance':v,'reliable':True} for v in ev]
    assert corrections(rows(np.linspace(-10,-8,21)))==[0.]*21
    x=rows([-8,-8,-8,-7,-8,-8,-8]);out=corrections(x,.3)
    assert out[3]==-.3 and out[:3]==[0.]*3
    x[3]['reliable']=False;assert corrections(x,.3)==[0.]*7


def test_working_size_does_not_change_with_metering_and_tiff_encoding_passed():
    images=[np.full((41,57,3),v,np.float32) for v in [.1,.1,.2,.1,.1]];paths,reader,reads=fake(images)
    _,_,report=combine(paths,reader,1600,{'trail_exposure':'limited','trail_tiff_encoding':'linear','trail_meter_right':.5})
    assert len(reads)==10 and all(edge==1600 and encoding=='linear' for _,edge,encoding in reads)
    assert report['frames'][0]['rect']==[0,0,28,41] and report['frames'][2]['correction_ev']==-.3


def test_capture_gap_uses_metadata_and_does_not_invent_missing_times(tmp_path):
    paths=[]
    for i,start in enumerate(['2025-01-04T21:10:35.357+05:30','2025-01-04T21:11:07.069+05:30',None]):
        path=tmp_path/f'{i}.fits';header=fits.Header({'EXPTIME':30})
        if start:header['DATE-OBS']=start
        fits.writeto(path,np.zeros((16,16),np.float32),header=header);paths.append(path)
    report=capture_timing(paths)
    assert report['known_gap_pairs']==1
    assert abs(report['maximum_known_gap_seconds']-1.712)<1e-6
    assert report['frames'][1]['estimated_unexposed_gap_seconds'] is None
    assert report['frames'][2]['capture_start'] is None


def test_cancel_and_mixed_shape_fail():
    images=[np.ones((37,53,3),np.float32)]*2;paths,reader,_=fake(images)
    def stop(message):
        if message and '处理 1/' in message:raise WorkflowCancelled()
    with task_context(stop),pytest.raises(WorkflowCancelled):combine(paths,reader,0,{})
    paths,reader,_=fake([images[0],np.zeros((37,52,3),np.float32)])
    with pytest.raises(ValueError,match='相同工作尺寸'):combine(paths,reader,0,{})


def test_unprofiled_tiff_requires_explicit_linear_interpretation(tmp_path):
    paths=[]
    for i in range(2):
        path=tmp_path/f'线性{i}.tiff';tifffile.imwrite(path,np.full((24,32,3),32768,np.uint16),photometric='rgb');paths.append(path)
    for encoding in ['srgb','linear']:
        out=tmp_path/encoding
        run_workflow('max',paths,out,0,parameters={'trail_pipeline':'linear','trail_tiff_encoding':encoding})
        expected=.5000076 if encoding=='linear' else .214048
        assert np.max(abs(fits.getdata(out/'startrail.fits')-expected))<.00002


def test_bad_meter_bounds_fail_before_decode(tmp_path,monkeypatch):
    def forbidden(*a,**kw):raise AssertionError('invalid bounds must fail before reads')
    monkeypatch.setattr('photorecipelab.astronomy.read_working',forbidden)
    with pytest.raises(WorkflowError,match='测光区域'):
        run_workflow('max',[tmp_path/'a.fits',tmp_path/'b.fits'],tmp_path/'out',0,
            parameters={'trail_pipeline':'linear','trail_meter_left':.8,'trail_meter_right':.2})


@pytest.fixture
def preview(tmp_path):
    paths=[]
    for i in range(3):
        rgb=np.full((37,53,3),.015,np.float32);rgb[12:15,10+i*4:13+i*4]=[2.,.8,.2]
        path=tmp_path/f'星空{i}.fits';fits.writeto(path,np.moveaxis(rgb,-1,0));paths.append(path)
    folder=tmp_path/'预览';data=run_workflow('max',paths,folder,0,parameters={'trail_pipeline':'linear','trail_stage':'preview'})
    assert data['outputs'][0]=='startrail_candidate.png' and not data['auto_align'] and not data['auto_crop']
    assert np.max(fits.getdata(folder/'startrail_candidate.fits'))==2
    return paths,folder,data


@pytest.mark.parametrize('rect',[None,[2,3,47,31]])
def test_confirm_copies_or_crops_all_saved_precisions(preview,tmp_path,monkeypatch,rect):
    paths,folder,data=preview
    for p in paths:p.unlink()
    def forbidden(*a,**kw):raise AssertionError('confirmation cannot decode sources or recompute')
    monkeypatch.setattr('photorecipelab.astronomy.read_working',forbidden)
    monkeypatch.setattr('photorecipelab.startrail_quality.combine',forbidden)
    monkeypatch.setattr('photorecipelab.startrail_quality.display_planes',forbidden)
    dest=tmp_path/'确认';report=export_confirmed(folder,data['startrail_preparation'],dest,'parent',rect)
    if rect is None:
        for ext in ['png','tiff','fits']:assert (dest/('startrail.'+ext)).read_bytes()==(folder/('startrail_candidate.'+ext)).read_bytes()
    else:
        x,y,w,h=rect
        np.testing.assert_array_equal(fits.getdata(dest/'startrail.fits'),fits.getdata(folder/'startrail_candidate.fits')[:,y:y+h,x:x+w])
        np.testing.assert_array_equal(tifffile.imread(dest/'startrail.tiff'),tifffile.imread(folder/'startrail_candidate.tiff')[y:y+h,x:x+w])
        np.testing.assert_array_equal(np.array(Image.open(dest/'startrail.png')),np.array(Image.open(folder/'startrail_candidate.png'))[y:y+h,x:x+w])
        np.testing.assert_array_equal(tifffile.imread(dest/'startrail_source_indices.tiff'),tifffile.imread(folder/'startrail_source_indices.tiff')[y:y+h,x:x+w])
    assert report['startrail_confirmation']['startrail_recomputed'] is False


@pytest.mark.parametrize('name',sorted(FILES))
def test_all_review_files_are_bound(preview,tmp_path,name):
    _,folder,data=preview;(folder/name).write_bytes(b'changed')
    with pytest.raises(ValueError,match='已改变'):export_confirmed(folder,data['startrail_preparation'],tmp_path/'bad','parent')


def wait(client,job):
    for _ in range(300):
        state=client.get('/api/jobs/'+job).json()
        if state['status'] in {'finished','failed','cancelled'}:return state
        time.sleep(.01)
    pytest.fail('timed out')


def test_api_restart_retry_origin_and_rect_validation(preview,tmp_path,monkeypatch):
    _,folder,data=preview;api=importlib.import_module('photorecipelab.app')
    monkeypatch.setattr(api,'OUTPUTS',tmp_path);monkeypatch.setattr(api,'JOBS',{});monkeypatch.setattr(api,'FUTURES',{})
    parent='0123456789abcdef';folder.rename(tmp_path/parent)
    (tmp_path/parent/'job.json').write_text(json.dumps({'id':parent,'method':'max','status':'finished','result':data}),encoding='utf8')
    client=TestClient(api.app);url=f'/api/jobs/{parent}/startrail-export'
    assert client.post(url,json={},headers={'Origin':'https://elsewhere.example'}).status_code==403
    assert client.post(url,json={'rect':[1.2,0,20,20]}).status_code==422
    assert client.post(url,json={'rect':[0,0,100,20]}).status_code==409
    r=client.post(url,json={'rect':[2,3,47,31]});assert r.status_code==200,r.text
    child=r.json()['job_id'];assert wait(client,child)['status']=='finished'
    api.JOBS.clear();r=client.post('/api/jobs/'+child+'/retry');assert r.status_code==200,r.text
    assert wait(client,r.json()['job_id'])['status']=='finished'
    (tmp_path/parent/'startrail_candidate.fits').write_bytes(b'changed')
    assert client.post(url,json={}).status_code==409
    for future in list(api.FUTURES.values()):future.result(timeout=10)
