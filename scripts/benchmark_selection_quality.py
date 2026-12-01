#!/usr/bin/env python3
"""Fixed-seed ranking comparisons and isolated workflow performance.

Baselines: the last main commit and OpenCV-native Tenengrad / Laplacian
variance focus measures. These are technical-focus measures, not learned
photographic aesthetics or independent semantic ground truth.
"""
from __future__ import annotations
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

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'apps/engine'))
BASELINE='015faf63a86dc9571dcd7a0a41b257afd7da8374'


def legacy(module):
    source=subprocess.check_output(['git','show',BASELINE+':apps/engine/photorecipelab/'+module+'.py'],cwd=ROOT,text=True)
    space={'__name__':'photorecipelab._selection_baseline_'+module,'__package__':'photorecipelab'}
    exec(compile(source,'fixed-baseline-'+module+'.py','exec'),space)
    return space


def cases():
    rng=np.random.default_rng(20261105);result=[]
    for h,w in [(192,256),(1200,1600)]:
        y,x=np.mgrid[:h,:w]
        base=np.repeat(np.uint8(128+3*np.sin(x*1.2)*np.cos(y*.8))[...,None],3,axis=2)
        bad=np.uint8(np.clip(cv2.GaussianBlur(base,(0,0),2).astype(np.float32)+rng.normal(0,25,base.shape),0,255))
        result.append((f'lowcontrast-{w}',[base,bad],[(0,1)],'full'))
    h,w=256,384;y,x=np.mgrid[:h,:w]
    base=np.repeat(np.uint8(128+20*np.sin(x*.5)*np.cos(y*.35))[...,None],3,axis=2)
    for i in range(60):
        center=(int(rng.integers(20,w-20)),int(rng.integers(20,h-20)))
        cv2.circle(base,center,int(rng.integers(1,6)),(60,140,200),1)
    images=[]
    for sigma in [.4,.8,1.4,2.4]:
        blurred=cv2.GaussianBlur(base,(0,0),sigma).astype(np.float32)
        images.append(np.uint8(np.clip(blurred+rng.normal(0,3,base.shape),0,255)))
    result.append(('progressive-blur',images,[(i,j) for i in range(4) for j in range(i+1,4)],'full'))
    colors=np.empty_like(base);colors[:]=(100,120,100);colors[:,::2]=(200,120,62)
    result.append(('isoluminant',[colors,cv2.GaussianBlur(colors,(0,0),1.2)],[(0,1)],'full'))
    blur=cv2.GaussianBlur(base,(0,0),2);a=base.copy();b=blur.copy()
    a[64:192,96:288]=blur[64:192,96:288];b[64:192,96:288]=base[64:192,96:288]
    result.append(('subject-region',[a,b],[(1,0)],'center'))
    return result


def controlled(output):
    from photorecipelab.frame_quality import evaluate_frame
    from photorecipelab.culling_quality import _features
    old_frame=legacy('frame_quality')['evaluate_frame'];old_cull=legacy('culling_quality')['_features'];rows=[]
    for name,images,pairs,region in cases():
        scores={key:[] for key in ['legacy_frame','legacy_cull','current_frame','current_cull','native_Tenengrad','native_RGB_Tenengrad','native_Laplacian_variance','native_RGB_Laplacian_variance']}
        for i,im in enumerate(images):
            cv2.imwrite(str(output/f'{name}-{i}.png'),im)
            scores['legacy_frame'].append(old_frame(im,region=region)[0]['score'])
            scores['legacy_cull'].append(old_cull(im)['sharpness'])
            scores['current_frame'].append(evaluate_frame(im,region=region,heatmap_edge=640)[0]['score'])
            scores['current_cull'].append(_features(im,region=region)['score'])
            gray=cv2.cvtColor(im,cv2.COLOR_BGR2GRAY).astype(np.float32)
            if region=='center':
                h,w=gray.shape;gray=gray[h//4:3*h//4,w//4:3*w//4]
            dx=cv2.Sobel(gray,-1,1,0);dy=cv2.Sobel(gray,-1,0,1)
            scores['native_Tenengrad'].append(float(np.mean(dx*dx+dy*dy)))
            rgb=im.astype(np.float32)
            if region=='center':rgb=rgb[h//4:3*h//4,w//4:3*w//4]
            dx=cv2.Sobel(rgb,-1,1,0);dy=cv2.Sobel(rgb,-1,0,1)
            scores['native_RGB_Tenengrad'].append(float(np.mean(dx*dx+dy*dy)))
            scores['native_RGB_Laplacian_variance'].append(float(cv2.Laplacian(rgb,-1).var()))
            scores['native_Laplacian_variance'].append(float(cv2.Laplacian(gray,-1).var()))
        row={'case':name,'expected_pairs':pairs,'region':region,'scores':scores,
             'correct_pairs':{key:sum(values[i]>values[j]+1e-6 for i,j in pairs) for key,values in scores.items()},
             'pair_count':len(pairs)}
        rows.append(row);print(json.dumps(row),flush=True)
    (output/'controlled.json').write_text(json.dumps({'seed':20261105,'baseline':BASELINE,'cases':rows},indent=2),encoding='utf8')


def worker(args):
    from photorecipelab.operations import read_image,_frame_select
    from photorecipelab.culling_quality import suggest_photo_cull
    from photorecipelab.sample_packs import entry,folder,installed
    from photorecipelab.model_manager import sha256
    from photorecipelab.performance import apply_performance_mode
    from photorecipelab.frame_quality import evaluate_frame
    apply_performance_mode('balanced');dest=args.output/args.case/args.worker;dest.mkdir(parents=True,exist_ok=False)
    if args.case=='24mp':
        # One decoded-size input; processing bounds should be independent of area.
        image=np.empty((4000,6000,3),np.uint8)
        for y in range(0,4000,128):
            yy=np.arange(y,min(y+128,4000))[:,None];xx=np.arange(6000)[None,:]
            image[y:y+128]=np.uint8(128+16*np.sin(xx*.4)*np.cos(yy*.3))[...,None]
        run=legacy('frame_quality')['evaluate_frame'] if args.worker=='legacy' else evaluate_frame
        start=time.perf_counter();record,heat=run(image,region='full',**({'heatmap_edge':640} if args.worker=='current' else {}));seconds=time.perf_counter()-start
        report={'score':record['score'],'analysis_size':record.get('analysis_size'),'sample_count':len(record.get('samples',[]))}
        del image,heat
    else:
        pack_ids=['lunar-c8-burst'] if args.case=='moon' else ['hdrplus-tree-burst','hdrplus-chair-burst']
        paths=[];provenance=[]
        for pack_id in pack_ids:
            pack=entry(pack_id);assert installed(pack)
            pp=[folder(pack)/f['name'] for f in pack['files']]
            assert [sha256(p) for p in pp]==[f['sha256'] for f in pack['files']]
            paths+=pp;provenance.append({k:pack[k] for k in ['id','version','source','author','license']})
        if args.case=='moon':
            if args.worker=='legacy':
                # Fixed old workflow and its own old scorer, not the current import.
                ops_source=subprocess.check_output(['git','show',BASELINE+':apps/engine/photorecipelab/operations.py'],cwd=ROOT,text=True)
                start_at=ops_source.index('def _frame_select(');end=ops_source.index('\ndef _motion_trail(',start_at)
                body=ops_source[start_at:end].replace('from .frame_quality import evaluate_frame','evaluate_frame=old_evaluate')
                from photorecipelab.operations import _write,WorkflowError
                import math,zipfile
                space={'old_evaluate':legacy('frame_quality')['evaluate_frame'],'read_image':read_image,'_write':_write,'WorkflowError':WorkflowError,
                       'cv2':cv2,'np':np,'json':json,'math':math,'zipfile':zipfile}
                exec(compile(body,'legacy-frame-workflow.py','exec'),space);run=space['_frame_select']
            else:run=_frame_select
            start=time.perf_counter();run(paths,dest,1600);seconds=time.perf_counter()-start
            report=json.loads((dest/'quality_report.json').read_text(encoding='utf8'))
        else:
            run=legacy('culling_quality')['suggest_photo_cull'] if args.worker=='legacy' else suggest_photo_cull
            start=time.perf_counter();run(paths,dest,max_edge=1600);seconds=time.perf_counter()-start
            report=json.loads((dest/'culling_report.json').read_text(encoding='utf8'))
        report={'selected':report['selected'],'groups':report.get('unique_groups'),'provenance':provenance}
    row={'case':args.case,'worker':args.worker,'seconds':seconds,
         'peak_process_rss_mib':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/(1024**2 if sys.platform=='darwin' else 1024),
         'scope':'24mp: analysis only, RSS includes input; real: decode/analysis/report/archive full workflow, no warm decoded cache',
         'environment':{'platform':platform.platform(),'python':platform.python_version(),'opencv':cv2.__version__,'numpy':np.__version__},'report':report}
    (dest/'benchmark.json').write_text(json.dumps(row,ensure_ascii=False,indent=2),encoding='utf8');print(json.dumps(row),flush=True)


def main():
    p=argparse.ArgumentParser();p.add_argument('--output',type=Path,required=True);p.add_argument('--worker',choices=['legacy','current'])
    p.add_argument('--case',choices=['moon','mixed_raw','24mp'],default='moon');args=p.parse_args()
    if args.worker:return worker(args)
    args.output.mkdir(parents=True,exist_ok=False);controlled(args.output)
    for case in ['moon','mixed_raw','24mp']:
        for method in ['legacy','current']:
            subprocess.run([sys.executable,__file__,'--output',str(args.output),'--case',case,'--worker',method],check=True)


if __name__=='__main__':main()
