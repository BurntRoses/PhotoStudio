#!/usr/bin/env python3
"""Run native Siril registration truth and optional frozen real-light confirmation.

Siril 1.4.4 is installed separately (GPL-3.0-or-later). Inputs stay read-only;
all photos, EXIF and full logs stay in the caller's external output directory.
"""
import argparse
import importlib
import json
import os
from pathlib import Path
import platform
import shutil
import sys
import time

import cv2
import numpy as np
from astropy.io import fits

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'apps/engine'))
from photorecipelab.astronomy import check_siril,run_siril,stack_command
from photorecipelab.deep_sky_review import registration_report,save_preview,stack_confirmed
from photorecipelab.image_io import imread
from photorecipelab.model_manager import sha256


def truth(root,binary,rotate=False):
    work=root/'siril-work/work';work.mkdir(parents=True,exist_ok=False)
    rng=np.random.default_rng(20261107);h,w=256,320;y,x=np.mgrid[:h,:w]
    clean=np.full((h,w,3),[.003,.005,.002],np.float32)
    for _ in range(45):
        xx,yy=rng.uniform(18,w-18),rng.uniform(18,h-18)
        clean+=np.exp(-((x-xx)**2/3+(y-yy)**2/6))[...,None]*rng.uniform(.02,.12,3)
    matrices=[]
    for i,(dx,dy) in enumerate([[-3,-1],[-2,2],[0,0],[2,-2],[3,1],[1,3],[-1,-3],[0,2]]):
        M=cv2.getRotationMatrix2D((w/2,h/2),(i-3)*.12 if rotate else 0,1.);M[:,2]+=[dx,dy];matrices.append(M)
        frame=cv2.warpAffine(clean,M,(w,h),borderMode=cv2.BORDER_REFLECT)
        frame+=rng.normal(0,.001,frame.shape).astype(np.float32)
        fits.writeto(work/f'pp_light_{i+1:05d}.fit',np.moveaxis(frame,-1,0))
    script=root/'siril-work/register.ssf'
    script.write_text('requires 1.4.4\nset32bits\nsetcpu 4\ncd work\nsetfindstar reset -roundness=0.4 -sigma=1 -relax=off\nregister pp_light -2pass -transf=similarity -minpairs=12\nseqapplyreg pp_light -framing=current -interp=lanczos4\nclose\n')
    run_siril(binary,script.parent,script,script.parent/'siril.log')
    reg=registration_report(work,[Path(f'original-{i}.fit') for i in range(8)])
    preview=save_preview(root,{'pipeline':'controlled','registration':reg},{'background_mode':'off','astro_denoise_strength':0.})
    rect=reg['crop']['suggested_rect'];stack_confirmed(root,preview['deep_sky_preparation'],root/'confirmed','control',rect=rect)
    rx,ry,cw,ch=rect;ref=reg['reference_index'];expected=cv2.warpAffine(clean,matrices[ref],(w,h),borderMode=cv2.BORDER_REFLECT)[ry:ry+ch,rx:rx+cw]
    stack=np.moveaxis(fits.getdata(root/'confirmed/deep_sky_linear.fit'),0,-1)
    source=np.moveaxis(fits.getdata(work/f'pp_light_{ref+1:05d}.fit'),0,-1)[ry:ry+ch,rx:rx+cw]
    legacy_work=root/'confirmed/siril-work';legacy_script=legacy_work/'addscale-reference.ssf'
    legacy_script.write_text('requires 1.4.4\nset32bits\nsetcpu 4\ncd work\n'+
        stack_command({'siril_normalization':'addscale'},'confirmed','../../native_addscale')+'\nclose\n')
    run_siril(binary,legacy_work,legacy_script,legacy_work/'addscale.log')
    legacy=np.moveaxis(fits.getdata(root/'confirmed/native_addscale.fit'),0,-1)
    native_errors=[];mask=imread(root/'deep_sky_valid_mask.png',cv2.IMREAD_GRAYSCALE)>0
    for row in reg['frames']:
        if not row['accepted']:continue
        number=row['siril_number'];a=np.moveaxis(fits.getdata(work/f'pp_light_{number:05d}.fit'),0,-1).astype(np.float32)
        b=np.moveaxis(fits.getdata(root/row['working_file']),0,-1)
        flip=np.float64([[1,0,0],[0,-1,h-1],[0,0,1]])
        predicted=cv2.warpPerspective(a,flip@np.float64(row['transform'])@flip,(w,h),flags=cv2.INTER_LANCZOS4)
        native_errors.append(float(np.max(np.abs(predicted[mask]-b[mask]))))
        assert not np.any(np.all(b[mask]==0,axis=1)),'Predicted support includes a native empty edge'
    # Independently apply the SAME native transforms to constant support planes.
    # An in-bounds crop must not contain even partially padded Lanczos pixels;
    # actual photo values cannot prove this because real sky can be black.
    probe=root/'support-probe';probe.mkdir()
    shutil.copyfile(work/'pp_light_.seq',probe/'pp_light_.seq')
    for i in range(8):fits.writeto(probe/f'pp_light_{i+1:05d}.fit',np.ones((3,h,w),np.float32))
    support_script=probe/'apply.ssf'
    support_script.write_text('requires 1.4.4\nset32bits\nsetcpu 4\nseqapplyreg pp_light -framing=current -interp=lanczos4\nclose\n')
    run_siril(binary,probe,support_script,probe/'siril.log')
    support_errors=[]
    for row in reg['frames']:
        if not row['accepted']:continue
        native=fits.getdata(probe/f'r_pp_light_{row["siril_number"]:05d}.fit')
        support_errors.append(float(np.max(np.abs(native[:,mask]-1))))
    assert max(support_errors)<1e-5,'Conservative mask includes partial native padding'
    quiet=expected.max(axis=2)<.006
    result={'seed':20261107,'rotations':rotate,'accepted':reg['accepted_indices'],'reference':ref,'safe_rect':rect,
        'before_rmse':float(np.sqrt(np.mean((source-expected)**2))),
        'after_rmse':float(np.sqrt(np.mean((stack-expected)**2))),
        'native_addscale_same_frames_and_reference_rmse':float(np.sqrt(np.mean((legacy-expected)**2))),
        'before_quiet_std':np.std((source-expected)[quiet],axis=0).tolist(),
        'after_quiet_std':np.std((stack-expected)[quiet],axis=0).tolist(),
        'actual_stackcnt':int(fits.getheader(root/'confirmed/deep_sky_linear.fit')['STACKCNT']),
        'opencv_unclamped_warp_max_errors':native_errors,'native_constant_support_max_errors':support_errors,
        'native_empty_pixels_inside_support':0}
    assert result['after_rmse']<result['before_rmse']
    assert max(result['after_quiet_std'])<min(result['before_quiet_std'])*.5
    return result


def real(source,root):
    from fastapi.testclient import TestClient
    folder=root/'aaaaaaaaaaaaaaaa'
    folder.mkdir(parents=True,exist_ok=False)
    report=json.loads((source/'deep_sky_registration.json').read_text(encoding='utf8'))
    hashes={}
    for row in report['registration']['frames']:
        if not row['accepted']:continue
        name=row['working_file'];path=folder/name;path.parent.mkdir(parents=True,exist_ok=True)
        os.link(source/name,path);hashes[name]=sha256(source/name)
    start=time.perf_counter();result=save_preview(folder,report,report['postprocess_parameters']);preview_seconds=time.perf_counter()-start
    (folder/'job.json').write_text(json.dumps({'id':folder.name,'method':'astro_stack','status':'finished','result':result}))
    api=importlib.import_module('photorecipelab.app');api.OUTPUTS=root;api.JOBS={};api.FUTURES={}
    client=TestClient(api.app);reg=report['registration'];rows=[]
    def done(job):
        end=time.monotonic()+180
        while time.monotonic()<end:
            state=client.get('/api/jobs/'+job).json()
            if state['status'] in {'finished','failed','cancelled'}:
                assert state['status']=='finished',state;return state
            time.sleep(.03)
        raise AssertionError('Native Siril confirmation timeout')
    astro=importlib.import_module('photorecipelab.astronomy')
    def forbidden(*a,**k):raise AssertionError('Confirmation repeated calibration or registration')
    astro.calibration_groups=astro.calibration_script=forbidden
    for options in [{},{'keep_frames':reg['accepted_indices'][:7],'rect':reg['crop']['suggested_rect']}]:
        api.JOBS.clear();response=client.post(f'/api/jobs/{folder.name}/deep-sky-stack',json=options)
        assert response.status_code==200,response.text
        child=response.json()['job_id'];state=done(child);dest=root/child
        chosen=options.get('keep_frames',reg['accepted_indices']);x,y,w,h=options.get('rect',[0,0,*reg['registered_size']])
        for i,index in enumerate(chosen):
            original=folder/reg['frames'][index]['working_file'];copy=dest/f'siril-work/work/confirmed_{i+1:05d}.fit'
            if not options:assert sha256(original)==sha256(copy)
            else:np.testing.assert_array_equal(fits.getdata(copy),fits.getdata(original)[:,y:y+h,x:x+w])
        assert int(fits.getheader(dest/'deep_sky_linear.fit')['STACKCNT'])==len(chosen)
        reference_comparison=None
        if not options:
            native=root/'native-reference';native.mkdir()
            for index in chosen:
                original=source/reg['frames'][index]['working_file'];os.link(original,native/original.name)
            shutil.copyfile(source/'siril-work/work/r_pp_light_.seq',native/'r_pp_light_.seq')
            script=native/'stack.ssf'
            script.write_text('requires 1.4.4\nset32bits\n'+stack_command(report['postprocess_parameters'],'r_pp_light','native_stack')+'\nclose\n')
            run_siril(check_siril(),native,script,native/'siril.log')
            expected=fits.getdata(native/'native_stack.fit');actual=fits.getdata(dest/'deep_sky_linear.fit')
            reference_comparison={'equal':bool(np.array_equal(actual,expected)),
                'mae':float(np.abs(actual-expected).mean()),'max_difference':float(np.abs(actual-expected).max())}
            np.testing.assert_allclose(actual,expected,rtol=1e-6,atol=2e-8)
        final_report=json.loads((dest/'deep_sky_report.json').read_text())
        # These child copies are reproducible from the frozen parent; keep final
        # images/reports/logs but release large temporary inputs before retrying.
        shutil.rmtree(dest/'siril-work/work')
        api.JOBS.clear();retry=client.post('/api/jobs/'+child+'/retry');assert retry.status_code==200,retry.text
        retry_id=retry.json()['job_id'];done(retry_id)
        shutil.rmtree(root/retry_id/'siril-work/work')
        rows.append({'selected_count':len(chosen),'rect':[x,y,w,h],'seconds':state['result']['elapsed_seconds'],
            'restart_retry':True,'frozen_pixels_exact':True,'job_id':child,
            'normalization_reference':final_report['stack_normalization_reference_light_index'],
            'normalization_reference_replaced':final_report['normalization_reference_replaced'],
            'native_reference_comparison':reference_comparison})
    assert all(sha256(source/n)==digest for n,digest in hashes.items())
    # This old in-bounds rectangle included a native transformed empty border.
    invalid=client.post(f'/api/jobs/{folder.name}/deep-sky-stack',json={'rect':[200,850,2500,2000]})
    assert invalid.status_code==409,invalid.text
    return {'preview_seconds':preview_seconds,'crop':reg['crop'],'cases':rows,'old_empty_edge_crop_rejected':True,
        'source_registered_hashes_unchanged':True}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--siril',type=Path)
    parser.add_argument('--real-preview',type=Path,help='Previously calibrated preview directory; stays read-only')
    args=parser.parse_args();root=args.output.resolve();root.mkdir(parents=True,exist_ok=False)
    if args.siril:os.environ['PRL_SIRIL']=str(args.siril.resolve())
    binary=check_siril();cv2.setNumThreads(4)
    result={'environment':{'python':platform.python_version(),'os':platform.platform(),'opencv':cv2.__version__,
        'numpy':np.__version__,'siril':'1.4.4','siril_sha256':sha256(Path(binary))},
        'truth':{'translation':truth(root/'translation',binary),
                 'rotation_and_translation':truth(root/'rotation',binary,rotate=True)}}
    if args.real_preview:result['real']=real(args.real_preview.resolve(),root/'real')
    (root/'summary.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__':main()
