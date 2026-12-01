#!/usr/bin/env python3
"""Exercise retained-frame preparation on licensed installed sample recipes.

Requires dev/raw dependencies. Use a fresh --output outside the repository;
photos, hashes and detailed API results stay there. This checks data/workflow
correctness, not whether an intentionally thinned burst has better image quality.
"""
from __future__ import annotations
import argparse
from contextlib import ExitStack
import importlib
import json
import os
from pathlib import Path
import platform
import resource
import sys
import time
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'apps'/'engine'))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--sample-root',type=Path)
    parser.add_argument('--method',action='append')
    parser.add_argument('--max-edge',type=int,default=640)
    parser.add_argument('--local-refine',action='store_true',help='Enable optional residual geometry for denoise only')
    parser.add_argument('--keep-frames',type=int,nargs='+',help='Explicit frozen indices for exactly one --method')
    args=parser.parse_args();root=args.output.expanduser().resolve()
    root.mkdir(parents=True,exist_ok=False)
    os.environ['PRL_WORKSPACE']=str(root)
    if args.sample_root:os.environ['PRL_SAMPLE_ROOT']=str(args.sample_root.expanduser().resolve())
    import cv2
    import numpy as np
    from fastapi.testclient import TestClient
    from photorecipelab.model_manager import sha256
    from photorecipelab.sample_packs import algorithm_examples,entry,folder,installed
    from photorecipelab.processing_policy import REVIEW_METHODS,DEFAULT_REGISTRATION
    api=importlib.import_module('photorecipelab.app');client=TestClient(api.app);cv2.setNumThreads(4)
    endpoints={'hdr_fusion':'hdr-fusion','focus':'focus-export','moon':'moon-export',
        'denoise':'denoise-export','median':'background-export','average':'average-export',
        'min':'dark-export','motion_trail':'motion-composite','timeslice':'temporal-export',
        'gradient_blend':'temporal-export','timelapse':'video-export','deflicker':'video-export'}
    methods=set(args.method or REVIEW_METHODS)
    if methods-REVIEW_METHODS:parser.error('method must support common-view preparation')
    if args.keep_frames is not None and len(methods)!=1:parser.error('--keep-frames requires exactly one --method')
    rows=[]
    def post(url,data):
        result=client.post(url,json=data)
        assert result.status_code==200,(url,result.text)
        return result.json()
    def wait(job):
        for _ in range(60000):
            state=client.get('/api/jobs/'+job).json()
            if state['status'] in {'finished','failed','cancelled'}:
                assert state['status']=='finished',state
                return state
            time.sleep(.01)
        raise RuntimeError('API workflow timed out')
    def forbidden(*a,**kw):raise AssertionError('reviewed geometry or original decoding repeated')
    for example in algorithm_examples()['items']:
        method=example['method']
        if method not in methods:continue
        pack=entry(example['pack_id']);assert installed(pack)
        paths=[folder(pack)/name for name in example['files']]
        before=[sha256(p) for p in paths]
        declared={item['name']:item['sha256'] for item in pack['files']}
        assert before==[declared[p.name] for p in paths]
        token=api._new_id();api.SETS[token]={'paths':paths,'kind':'sample'}
        params={**example['settings'].get('parameters',{})}
        if method=='motion_trail':params['motion_selection']='reference'  # No optional model dependency.
        started=time.perf_counter()
        job=post('/api/reviews',{'batch_id':token,'method':method,'max_edge':args.max_edge,
            'algorithm':'auto' if method in DEFAULT_REGISTRATION else 'none','parameters':params,
            'local_refine':bool(args.local_refine and method=='denoise')})['job_id']
        wait(job);seconds=time.perf_counter()-started
        state=client.get('/api/reviews/'+job).json();directory=api.OUTPUTS/job
        reference=state['geometry']['reference_index'];keep=set(range(0,len(paths),2));keep.add(reference)
        keys={'hdr_fusion':'hdr_reference_frame','denoise':'denoise_reference_frame','motion_trail':'subject_frame'}
        key=keys.get(method)
        if key and params.get(key,-1)>=0:keep.add(params[key])
        keep=sorted(keep) if args.keep_frames is None else args.keep_frames
        assert len(keep)<len(paths)
        hashes={i:sha256(directory/f'aligned/{i:04d}.png') for i in range(len(paths))}
        mask_bytes=sum(p.stat().st_size for p in (directory/'valid_masks').glob('*.png'))
        with ExitStack() as stack:
            stack.enter_context(patch('photorecipelab.advanced._align_pair',forbidden))
            stack.enter_context(patch('photorecipelab.burst_registration.refine_pair',forbidden))
            from photorecipelab.operations import read_image
            originals={p.resolve() for p in paths}
            def working_only(path,*a,**kw):
                assert Path(path).resolve() not in originals,'original decoded after registration'
                return read_image(path,*a,**kw)
            stack.enter_context(patch('photorecipelab.operations.read_image',working_only))
            api.JOBS.clear();t=time.perf_counter()
            state=post('/api/reviews/'+job+'/frames',{'revision':state['revision'],'keep_frames':keep})
            selection_seconds=time.perf_counter()-t
            state=post('/api/reviews/'+job+'/confirm',{'stage':'registration','revision':state['revision'],'accept_warnings':True})
            rect=state['geometry']['proposed_crop_rect'];assert rect
            post('/api/reviews/'+job+'/crop',{'revision':state['revision'],'rect':rect});wait(job)
            state=client.get('/api/reviews/'+job).json();api.JOBS.clear()
            prepared=post('/api/reviews/'+job+'/confirm',{'stage':'crop','revision':state['revision']})['prepared_batch_id']
            api.SETS.pop(prepared);batch=api._get_batch(prepared)
            assert batch['preparation']['selected_frames']==keep
            assert len(batch['paths'])==len(keep)
            x,y,w,h=rect
            for index,path in zip(keep,batch['paths']):
                original=cv2.imread(str(directory/f'aligned/{index:04d}.png'))
                np.testing.assert_array_equal(cv2.imread(str(path)),original[y:y+h,x:x+w])
            assert hashes=={i:sha256(directory/f'aligned/{i:04d}.png') for i in hashes}
            if key and params.get(key,-1)>=0:params[key]=keep.index(params[key])
            if method=='denoise':params['denoise_reference_frame']=-1
            child=post('/api/run',{'batch_id':prepared,'method':method,'max_edge':args.max_edge,'parameters':params})['job_id']
            candidate=wait(child)
            if method=='denoise':assert candidate['settings']['parameters']['denoise_reference_frame']==keep.index(reference)
            # Once the candidate exists, confirmation must not decode inputs.
            with patch('photorecipelab.operations.read_image',forbidden):
                api.JOBS.clear();final=post('/api/jobs/'+child+'/'+endpoints[method],{})['job_id'];result=wait(final)
                payloads={item['name']:sha256(api.OUTPUTS/final/item['name']) for item in result['result']['outputs']
                          if Path(item['name']).suffix.lower() in {'.png','.mp4','.tiff'}}
                assert payloads
                api.JOBS.clear();retry=post('/api/jobs/'+final+'/retry',{})['job_id'];wait(retry)
                retry_hashes={name:sha256(api.OUTPUTS/retry/name) for name in payloads}
                retry_differences={}
                for name in payloads:
                    if payloads[name]==retry_hashes[name]:continue
                    # HDR confirmation runs OpenCV Mertens again, unlike the
                    # other exports which copy frozen candidates. Parallel
                    # floating reductions can round a channel one code apart.
                    assert method=='hdr_fusion' and name=='fusion.png'
                    a=cv2.imread(str(api.OUTPUTS/final/name));b=cv2.imread(str(api.OUTPUTS/retry/name))
                    difference=np.abs(a.astype(np.int16)-b.astype(np.int16))
                    retry_differences[name]={'max_code_difference':int(difference.max()),
                                            'changed_channels':int(np.count_nonzero(difference))}
                    assert difference.max()<=1,retry_differences
                for item in result['result']['outputs']:assert client.get(item['url']).status_code==200
        assert before==[sha256(p) for p in paths]
        row={'method':method,'pack_id':pack['id'],'source':pack['source'],'license':pack['license'],
             'source_count':len(paths),'source_sha256':before,'retained':keep,'reference':reference,'crop':rect,
             'registration_seconds':seconds,'selection_seconds':selection_seconds,'mask_bytes':mask_bytes,
             'review_job':job,'candidate_job':child,'export_job':final,
             'retry_identical_bytes':payloads==retry_hashes,'retry_differences':retry_differences,
             'pixel_and_byte_checks':'PASS'}
        rows.append(row);print(json.dumps({key:row[key] for key in
            ('method','source_count','retained','selection_seconds','retry_identical_bytes','pixel_and_byte_checks')}),flush=True)
    report={'environment':{'os':platform.platform(),'python':platform.python_version(),'opencv':cv2.__version__,
            'numpy':np.__version__},'max_edge':args.max_edge,'rows':rows,
            'peak_process_rss_mib':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1024**2,
            'photographic_quality':'NOT TESTED; intentional exclusions may reduce quality or continuity'}
    (root/'summary.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')


if __name__=='__main__':main()
