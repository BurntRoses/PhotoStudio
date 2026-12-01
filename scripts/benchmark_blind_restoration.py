#!/usr/bin/env python3
"""Run pinned Restormer on licensed samples or fixed RSBlur reference pairs.

First run benchmark_restoration_quality.py --realblur to obtain the licensed
pairs and fixed input-derived scoring geometry. --sample-pack needs no clean
reference and can compare Git architectures using pixel digests and resources.
No reference enters inference. Keep output in a disposable temporary directory.
"""
import argparse
import hashlib
import json
from pathlib import Path
import resource
import subprocess
import sys
import threading
import time

import cv2
import numpy as np
import psutil

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'apps/engine'))


def prediction_digest(predicted):
    digest=hashlib.sha256()
    for row in predicted:
        digest.update(memoryview(np.ascontiguousarray(row)))
    return digest.hexdigest()


def measured_inference(image,model,tile,backend):
    """20ms samples are observations, not exact GPU or combined memory peaks."""
    import torch
    from photorecipelab.blind_restoration import tiled_inference
    peak={'rss':0,'mps_current':0,'mps_driver':0};process=psutil.Process()
    stop=threading.Event()
    def sample():
        while not stop.is_set():
            peak['rss']=max(peak['rss'],process.memory_info().rss)
            if backend=='mps':
                peak['mps_current']=max(peak['mps_current'],torch.mps.current_allocated_memory())
                peak['mps_driver']=max(peak['mps_driver'],torch.mps.driver_allocated_memory())
            stop.wait(.02)
    if backend=='mps':torch.mps.synchronize()
    thread=threading.Thread(target=sample);thread.start()
    try:
        start=time.perf_counter();predicted,strategy=tiled_inference(image,model,tile,backend)
        if backend=='mps':torch.mps.synchronize()
        elapsed=time.perf_counter()-start
    finally:
        stop.set();thread.join()
    return predicted,strategy,elapsed,{k:v/1024**2 for k,v in peak.items()}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    inputs=p.add_mutually_exclusive_group(required=True)
    inputs.add_argument('--reference',type=Path)
    inputs.add_argument('--sample-pack',help='Installed 8-bit RGB pack: resources/equality without a clean reference')
    p.add_argument('--crop',type=int,default=0,help='Native centre square, only with --sample-pack; 0 keeps full size')
    p.add_argument('--baseline-ref',help='Load the architecture at this Git ref with the same verified weights')
    p.add_argument('--no-images',action='store_true',help='Save only measurements and pixel digests')
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--backend',choices=['cpu','mps','cuda'],default='cpu')
    p.add_argument('--tile',type=int,choices=[256,384,512],default=512)
    args=p.parse_args();args.output.mkdir(parents=True,exist_ok=True)
    import torch
    from photorecipelab.blind_restoration import verified_model,check_budget
    from photorecipelab.restormer_arch import Restormer
    from photorecipelab.image_io import imread,imwrite
    from photorecipelab.model_manager import sha256
    torch.set_num_threads(4)
    if args.crop<0 or args.crop and (not args.sample_pack or args.crop<48):
        p.error('--crop requires --sample-pack and at least 48px')
    if args.baseline_ref:
        source=subprocess.check_output(['git','show',args.baseline_ref+':apps/engine/photorecipelab/restormer_arch.py'],cwd=ROOT,text=True)
        scope={'__name__':'photorecipelab._restormer_baseline','__package__':'photorecipelab'}
        exec(compile(source,'baseline_restormer.py','exec'),scope)
        Restormer=scope['Restormer']
    path,item=verified_model();model=Restormer()
    model.load_state_dict(torch.load(path,map_location='cpu',weights_only=True)['params'],strict=True)
    model.eval().to(args.backend)
    if args.sample_pack:
        from photorecipelab.sample_packs import entry,folder,installed
        pack=entry(args.sample_pack);assert installed(pack)
        record=pack['files'][0];source=folder(pack)/record['name'];before=sha256(source)
        assert before==record['sha256']
        image=imread(source)
        from photorecipelab.restoration_quality import _validate
        _validate(image)
        if args.crop:
            h,w=image.shape[:2];size=min(args.crop,h,w);x=(w-size)//2;y=(h-size)//2
            image=image[y:y+size,x:x+size].copy()
        h,w=image.shape[:2];budget=check_budget(h,w,args.tile)
        predicted,strategy,elapsed,peaks=measured_inference(image,model,args.tile,args.backend)
        output=np.uint8(np.clip(image.astype(np.float32)*.35+predicted*(255*.65)+.5,0,255))
        assert sha256(source)==before
        result={'source':{k:pack[k] for k in ['id','author','source','license']},
            'source_sha256':before,'baseline_ref':args.baseline_ref,'model':item,
            'backend':args.backend,'size':[w,h],'crop':args.crop,'seconds':elapsed,
            'memory_strategy':strategy,'estimated_memory_bytes':budget,'sampled_peak_mib':peaks,
            'process_peak_rss_mib':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/(1024**2 if sys.platform=='darwin' else 1024),
            'float_sha256':prediction_digest(predicted),'default_output_sha256':prediction_digest(output),
            'scope':'native sample, no clean-reference quality score; 20ms memory samples; MPS current/driver and process RSS overlap and must not be summed'}
        (args.output/'benchmark.json').write_text(json.dumps(result,indent=2))
        print(json.dumps(result),flush=True)
        return
    base=json.loads((args.reference/'realblur.json').read_text());rows=[]
    for row in base['cases']:
        name=row['case'].replace('/','-');folder=args.reference/'rsblur-reference'
        for kind,expected in zip(['sharp','blur'],row['source_sha256_sharp_blur']):
            assert sha256(folder/(name+'-'+kind+'.png'))==expected
        image=imread(folder/(name+'-blur.png'));truth=imread(folder/(name+'-sharp.png')).astype(np.float32)/255
        h,w=image.shape[:2];budget=check_budget(h,w,args.tile)
        predicted,strategy,elapsed,peaks=measured_inference(image,model,args.tile,args.backend)
        warp=np.array(row['fixed_scoring_homography'],np.float32)
        mask=cv2.warpPerspective(np.ones((h,w),np.uint8),warp,(w,h),flags=cv2.INTER_NEAREST|cv2.WARP_INVERSE_MAP)
        mask=cv2.erode(mask,np.ones((7,7),np.uint8));mask[:32]=mask[-32:]=0;mask[:,:32]=mask[:,-32:]=0
        scores={}
        for label,strength in [('default',.65),('model',1.)]:
            output=np.uint8(np.clip(image.astype(np.float32)*(1-strength)+predicted*(255*strength)+.5,0,255))
            if not args.no_images:assert imwrite(args.output/(name+'-'+label+'.png'),output)
            aligned=cv2.warpPerspective(output.astype(np.float32)/255*row['fixed_input_gain'],warp,(w,h),flags=cv2.INTER_CUBIC|cv2.WARP_INVERSE_MAP)
            error=(np.clip(aligned,0,1)-truth)[mask>0]
            scores[label]=float(10*np.log10(1/max(float(np.mean(error.astype(np.float64)**2)),1e-10)))
        result={'case':row['case'],'input_psnr_db':row['psnr_db']['input'],'psnr_db':scores,
            'size':[w,h],'seconds':elapsed,'memory_strategy':strategy,'estimated_memory_bytes':budget,
            'float_sha256':prediction_digest(predicted),'sampled_peak_mib':peaks,
            'process_peak_rss_mib':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/(1024**2 if sys.platform=='darwin' else 1024),
            'mps_driver_mib':torch.mps.driver_allocated_memory()/1024**2 if args.backend=='mps' else None}
        rows.append(result);print(json.dumps(result),flush=True)
        if args.backend=='mps':torch.mps.empty_cache()
    (args.output/'benchmark.json').write_text(json.dumps({'model':item,'backend':args.backend,'baseline_ref':args.baseline_ref,
        'scope':'native real photographs; frozen input-derived pose/gain; common inset32 mask; not official leaderboard',
        'cases':rows},indent=2))


if __name__=='__main__':main()
