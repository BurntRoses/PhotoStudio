#!/usr/bin/env python3
"""Pinned SAM2 offline vs bounded inference on licensed, unchanged frames.

Each mode runs in a fresh process. Full images/masks and logs stay in --output.
The reference mode is the existing translation-only selection, not SAM2.
"""
import argparse
import json
import os
from pathlib import Path
import platform
import resource
import subprocess
import sys
import time

import cv2
import numpy as np

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'apps/engine'))


def worker(args):
    from photorecipelab.model_manager import sha256
    from photorecipelab.sample_packs import entry,folder,installed
    from photorecipelab.motion_video import propagate_masks,verified_sam2
    from photorecipelab.operations import run_workflow
    from photorecipelab.motion_review import composite_confirmed
    cv2.setNumThreads(4)
    pack=entry('brisbane-ferry-continuous' if args.case=='ferry' else 'brisbane-traffic')
    if not installed(pack):raise RuntimeError('Install '+pack['id'])
    paths=[folder(pack)/f['name'] for f in pack['files']]
    hashes=[sha256(p) for p in paths]
    assert hashes==[f['sha256'] for f in pack['files']]
    images=[cv2.imread(str(p)) for p in paths]
    if args.case=='ferry':frame,region,allowed=9,(342/640,432/480,418/640,466/480),(0,.7,1,1)
    else:frame,region,allowed=16,(190/640,395/480,240/640,422/480),(0,.58,1,1)
    dest=args.output/args.worker;dest.mkdir(parents=True)
    started=time.perf_counter();details={}
    if args.worker=='reference' or args.worker=='workflow':
        parameters={'motion_selection':'reference' if args.worker=='reference' else 'sam2',
            'motion_stage':'preview','subject_frame':frame,'subject_confidence':.75,'minimum_motion_area':0,
            **dict(zip(['subject_left','subject_top','subject_right','subject_bottom'],region)),
            **dict(zip(['motion_left','motion_top','motion_right','motion_bottom'],allowed))}
        result=run_workflow('motion_trail',paths,dest,max_edge=0,auto_align=False,auto_crop=False,parameters=parameters)
        preview_seconds=time.perf_counter()-started
        confirmation_start=time.perf_counter()
        composite_confirmed(dest,result['motion_preparation'],None,dest/'confirmed',args.worker)
        details={'preview_seconds':preview_seconds,'confirmation_seconds':time.perf_counter()-confirmation_start,
            'algorithm':json.loads((dest/'motion_report.json').read_text())}
    else:
        import torch
        from transformers import Sam2VideoModel,Sam2VideoProcessor
        torch.set_num_threads(4)
        modelpath,item=verified_sam2()
        model,info=Sam2VideoModel.from_pretrained(str(modelpath),local_files_only=True,output_loading_info=True)
        assert not any(info[k] for k in ('missing_keys','unexpected_keys','mismatched_keys','error_msgs'))
        model.eval().requires_grad_(False)
        processor=Sam2VideoProcessor.from_pretrained(str(modelpath),local_files_only=True)
        def emit(index,mask,detail):
            assert cv2.imwrite(str(dest/f'{index:04d}.png'),mask)
            print(args.worker,index,int(np.count_nonzero(mask)),flush=True)
        with torch.inference_mode():
            if args.worker=='bounded':propagate_masks(model,processor,images,frame,region,emit)
            else:
                rgb=[cv2.cvtColor(im,cv2.COLOR_BGR2RGB) for im in images]
                box=[region[0]*640,region[1]*480,region[2]*640,region[3]*480]
                for reverse in (False,True):
                    session=processor.init_video_session(video=rgb,inference_device='cpu',max_vision_features_cache_size=1)
                    processor.add_inputs_to_inference_session(session,frame_idx=frame,obj_ids=1,input_boxes=[[box]])
                    for out in model.propagate_in_video_iterator(session,start_frame_idx=frame,reverse=reverse):
                        mask=processor.post_process_masks([out.pred_masks],original_sizes=[images[0].shape[:2]])[0][0,0]
                        emit(out.frame_idx,mask.cpu().numpy().astype(np.uint8)*255,{})
                    del session
        details={'loading':info,'model':item['repository'],'revision':item['revision']}
    report={'mode':args.worker,'seconds':time.perf_counter()-started,
        'peak_rss_mib':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/(1024**2 if sys.platform=='darwin' else 1024),
        'source':{k:pack[k] for k in ('id','version','author','source','license','files')},'details':details}
    assert hashes==[sha256(p) for p in paths]
    (dest/'benchmark.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps({k:report[k] for k in ('mode','seconds','peak_rss_mib')}),flush=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',required=True,type=Path)
    parser.add_argument('--sample-root',required=True,type=Path)
    parser.add_argument('--workspace',required=True,type=Path,help='Contains private/models/sam2')
    parser.add_argument('--case',choices=['ferry','traffic'],default='ferry')
    parser.add_argument('--worker',choices=['reference','official','bounded','workflow'],help=argparse.SUPPRESS)
    args=parser.parse_args();args.output=args.output.resolve()
    os.environ['PRL_SAMPLE_ROOT']=str(args.sample_root.resolve());os.environ['PRL_WORKSPACE']=str(args.workspace.resolve())
    if args.worker:return worker(args)
    args.output.mkdir(parents=True,exist_ok=False)
    for mode in ('reference','official','bounded','workflow'):
        subprocess.run([sys.executable,__file__,'--output',str(args.output),'--sample-root',str(args.sample_root),
            '--workspace',str(args.workspace),'--case',args.case,'--worker',mode],check=True)
    changed=[]
    for path in sorted((args.output/'official').glob('*.png')):
        a=cv2.imread(str(path),0);b=cv2.imread(str(args.output/'bounded'/path.name),0)
        changed.append(int(np.count_nonzero(a!=b)))
    summary={'case':args.case,'official_bounded_changed_pixels':changed,
        'environment':{'system':platform.platform(),'python':platform.python_version(),'opencv':cv2.__version__,'numpy':np.__version__},
        'modes':[json.loads((args.output/m/'benchmark.json').read_text()) for m in ('reference','official','bounded','workflow')]}
    (args.output/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n')
    if any(changed):raise RuntimeError('Bounded model differs from pinned offline inference')


if __name__=='__main__':main()
