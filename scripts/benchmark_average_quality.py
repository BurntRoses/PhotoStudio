#!/usr/bin/env python3
"""Fixed exposure experiments, licensed sequences and isolated resource runs."""
import argparse,json,resource,subprocess,sys,time
from pathlib import Path
import cv2
import numpy as np

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'apps/engine'))
BASELINE='67b48b4b98e7854436abcfadd7ac2260fc18778b'
SEED=20261107


def previous():
    code=subprocess.check_output(['git','show',BASELINE+':apps/engine/photorecipelab/sequence_quality.py'],cwd=ROOT,text=True)
    scope={'__name__':'photorecipelab._old_sequence','__package__':'photorecipelab'}
    exec(compile(code,'old_sequence.py','exec'),scope);return scope


def sources(case):
    from photorecipelab.sample_packs import entry,folder,installed
    from photorecipelab.model_manager import sha256
    pack=entry({'tree':'hdrplus-tree-burst','water':'brisbane-traffic','stars':'canopus-stars',
        'lily':'lily-focus','museum':'empa-museum'}[case]);assert installed(pack)
    files=pack['files']
    if case=='stars':files=files[:120]
    if case=='lily':files=[next(f for f in files if f['name']=='lily-0008.jpg')]
    if case=='museum':files=files[:1]
    paths=[folder(pack)/f['name'] for f in files]
    assert all(sha256(path)==f['sha256'] for path,f in zip(paths,files))
    return paths,{k:pack[k] for k in ['id','author','source','license']}|{
        'files':[{'name':f['name'],'sha256':f['sha256']} for f in files]}


def encode(v):return np.uint8(np.clip(np.where(v<=.0031308,v*12.92,1.055*v**(1/2.4)-.055)*255+.5,0,255))


def controlled(output):
    from photorecipelab.sequence_quality import temporal_average
    from photorecipelab.operations import read_image
    old=previous()['temporal_average'];rng=np.random.default_rng(SEED);rows=[];provenance=[]
    for case in ['lily','museum']:
        paths,info=sources(case);provenance.append(info);im=read_image(paths[0],1600)
        h,w=im.shape[:2];im=im[(h-256)//2:(h-256)//2+256,(w-384)//2:(w-384)//2+384]
        v=im.astype(np.float64)/255;v=np.where(v<=.04045,v/12.92,((v+.055)/1.055)**2.4)*.35
        truth=encode(v)
        for exposures in [[.7,1,1.3],[.7,1,1.45],[.8,.9,1,1.2,1.4],[.95,1,1.05]]:
            for sigma in [0,2,6]:
                frames=[np.uint8(np.clip(encode(v*f).astype(float)+rng.normal(0,sigma,truth.shape)+.5,0,255)) for f in exposures]
                outputs={'unmatched':temporal_average(frames)[0],'previous':old(frames,exposure_match='relative')[0],
                    'current':temporal_average(frames,exposure_match='relative')[0]}
                rows.append({'source':case,'exposures':exposures,'noise_sigma_display_codes':sigma,
                    'rmse_codes':{name:float(np.mean((image.astype(float)-truth)**2)**.5) for name,image in outputs.items()}})
    # Independent mature accumulators on a fixed random stack, without exposure correction.
    frames=list(rng.integers(0,256,(17,127,191,3),dtype=np.uint8));total=np.zeros(frames[0].shape,np.float64);sq=np.zeros_like(total)
    for image in frames:
        v=image.astype(float)/255;v=np.where(v<=.04045,v/12.92,((v+.055)/1.055)**2.4)
        cv2.accumulate(v,total);cv2.accumulateSquare(v,sq)
    mean=total/len(frames);oracle=encode(mean)
    activity=np.uint8(np.clip(np.sqrt(np.maximum(((sq-total*mean)/(len(frames)-1)).mean(axis=2),0))*255*2.4,0,255))
    result,actual,_=temporal_average(frames)
    reference={'method':'OpenCV float64 accumulate/accumulateSquare, independent double sRGB decode',
        'candidate_maximum_code_difference':int(abs(result.astype(int)-oracle.astype(int)).max()),
        'activity_maximum_code_difference':int(abs(actual.astype(int)-activity.astype(int)).max())}
    (output/'controlled.json').write_text(json.dumps({'baseline':BASELINE,'seed':SEED,'sources':provenance,'cases':rows,'mature_reference':reference},indent=2),encoding='utf8')
    print(json.dumps({'controlled_cases':len(rows),'mature_reference':reference}),flush=True)


def verify_real(output):
    from photorecipelab.operations import read_image
    from photorecipelab.sequence_quality import temporal_average,sequence_stream_from_paths
    from photorecipelab.image_io import imwrite
    old=previous();rows=[]
    for case in ['tree','water']:
        paths,info=sources(case);images=[read_image(p,1600) for p in paths]
        a=old['temporal_average'](images);b=temporal_average(images)
        rows.append({'case':case,'source':info,'exposure_match':'off','candidate_maximum_code_difference':int(abs(a[0].astype(int)-b[0].astype(int)).max()),
            'activity_maximum_code_difference':int(abs(a[1].astype(int)-b[1].astype(int)).max())})
        assert imwrite(output/(case+'-average.png'),b[0])
        del images,a,b
    paths,info=sources('stars');images=[]
    a=old['sequence_stream_from_paths'](paths,read_image=read_image,max_edge=1600,size_match=False,mode='max')
    b=sequence_stream_from_paths(paths,read_image=read_image,max_edge=1600,size_match=False,mode='max')
    rows.append({'case':'stars','source':info,'candidate_maximum_code_difference':int(abs(a[0].astype(int)-b[0].astype(int)).max()),
        'hot_map_maximum_code_difference':int(abs(a[1].astype(int)-b[1].astype(int)).max())})
    (output/'real-equivalence.json').write_text(json.dumps(rows,indent=2),encoding='utf8')
    print(json.dumps([{k:v for k,v in r.items() if k!='source'} for r in rows]),flush=True)


def worker(args):
    from photorecipelab.performance import apply_performance_mode
    from photorecipelab.operations import read_image,run_workflow
    from photorecipelab import sequence_quality
    apply_performance_mode('balanced');old=previous()
    if args.case=='24mp':
        rng=np.random.default_rng(SEED)
        frames=[np.tile(rng.integers(20,220,(400,600,3),dtype=np.uint8),(10,10,1)) for _ in range(5)]
        info=None;paths=None
    else:
        paths,info=sources(args.case)
        frames=None if args.workflow else [read_image(p,1600) for p in paths]
    times=[]
    if args.workflow:
        if args.worker=='previous':
            def adapter(*a,**kw):
                kw.pop('meter_region',None);return old['sequence_stream_from_paths'](*a,**kw)
            sequence_quality.sequence_stream_from_paths=adapter
        for i in range(3):
            start=time.perf_counter();run_workflow('average',paths,args.output/f'workflow-{args.case}-{args.worker}-{i}',1600,
                auto_align=False,parameters={'average_stage':'render'});times.append(time.perf_counter()-start)
    else:
        fn=old['temporal_average'] if args.worker=='previous' else sequence_quality.temporal_average
        for _ in range(3):
            start=time.perf_counter();result=fn(frames);times.append(time.perf_counter()-start);del result
    print(json.dumps({'case':args.case,'version':args.worker,'source':info,'seconds':times,'median_seconds':float(np.median(times)),
        'peak_rss_mib':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/(1024**2 if sys.platform=='darwin' else 1024),
        'scope':'current full render path with old/new stream kernel; decode/PNG/report included, no persistent cache' if args.workflow else 'core, 3 repeats; RSS includes all decoded/generated inputs and prior freed outputs'}))


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',type=Path,required=True)
    p.add_argument('--worker',choices=['previous','current']);p.add_argument('--case',choices=['tree','water','24mp'],default='tree')
    p.add_argument('--workflow',action='store_true');p.add_argument('--performance-only',action='store_true')
    p.add_argument('--verify-real',action='store_true')
    args=p.parse_args();args.output.mkdir(parents=True,exist_ok=True)
    if args.worker:return worker(args)
    if args.verify_real:return verify_real(args.output)
    if not args.performance_only and not args.workflow:controlled(args.output)
    rows=[]
    for case in (['tree','water'] if args.workflow else ['tree','water','24mp']):
        for version in ['previous','current']:
            command=[sys.executable,__file__,'--output',str(args.output),'--worker',version,'--case',case]
            if args.workflow:command.append('--workflow')
            row=json.loads(subprocess.check_output(command,text=True,cwd=ROOT));rows.append(row)
            print(json.dumps({k:v for k,v in row.items() if k!='source'}),flush=True)
    (args.output/('workflow-performance.json' if args.workflow else 'performance.json')).write_text(json.dumps(rows,indent=2),encoding='utf8')


if __name__=='__main__':main()
