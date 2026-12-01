#!/usr/bin/env python3
"""Licensed moving-dark/cold-point controls, exact ranks and isolated resources."""
import argparse,json,resource,subprocess,sys,time
from pathlib import Path
import cv2
import numpy as np
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'apps/engine'))
BASELINE='605edd5ef727f8042f2a668923a7aa5ad537634c'
SEED=20261107


def previous():
    code=subprocess.check_output(['git','show',BASELINE+':apps/engine/photorecipelab/tonal_quality.py'],text=True,cwd=ROOT)
    ns={'__name__':'photorecipelab._previous_tonal','__package__':'photorecipelab'}
    exec(compile(code,'previous_tonal.py','exec'),ns);return ns


def sources(case):
    from photorecipelab.sample_packs import entry,folder,installed
    from photorecipelab.model_manager import sha256
    pack=entry({'water':'brisbane-traffic','lily':'lily-focus','museum':'empa-museum'}[case]);assert installed(pack)
    files=pack['files'] if case=='water' else [next(f for f in pack['files'] if f['name']=='lily-0008.jpg')] if case=='lily' else pack['files'][:1]
    paths=[folder(pack)/f['name'] for f in files];assert [sha256(p) for p in paths]==[f['sha256'] for f in files]
    return paths,{k:pack[k] for k in ['id','author','source','license']}|{'files':[{'name':f['name'],'sha256':f['sha256']} for f in files]}


def controlled(output):
    from photorecipelab.tonal_quality import dark_stack
    from photorecipelab.operations import read_image
    from photorecipelab.image_io import imwrite
    rng=np.random.default_rng(SEED);old=previous()['dark_stack'];rows=[];provenance=[]
    for case in ['lily','museum']:
        paths,info=sources(case);provenance.append(info);photo=read_image(paths[0],1600);h,w=photo.shape[:2]
        truth_base=photo[(h-256)//2:(h-256)//2+256,(w-384)//2:(w-384)//2+384].copy()
        for count in [3,7,21]:
            clean=[]
            for i in range(count):
                frame=truth_base.copy();x=30+(i*31)%270
                frame[90:130,x:x+35]=np.uint8(frame[90:130,x:x+35].astype(float)*.35)
                clean.append(frame)
            truth=old(clean)[0]
            for sigma in [0,2,6]:
                frames=[]
                for frame in clean:
                    v=np.uint8(np.clip(frame.astype(float)+rng.normal(0,sigma,frame.shape)+.5,0,255))
                    yy=rng.integers(4,252,40);xx=rng.integers(4,380,40);v[yy,xx]=0;frames.append(v)
                outputs={'previous_strict':old(frames)[0],'previous_second':old(frames,robust='second')[0],
                    'isolated':dark_stack(frames,robust='isolated',return_details=True)[0]}
                rows.append({'photo':case,'frames':count,'sigma_display_codes':sigma,'rmse':{k:float(np.mean((v.astype(float)-truth)**2)**.5) for k,v in outputs.items()}})
                if count==7 and sigma==0:
                    for name,image in outputs.items():assert imwrite(output/(case+'-'+name+'.png'),image)
                    assert imwrite(output/(case+'-truth.png'),truth)
    # Actual external primitive, channel minimum; stable indices independently sorted.
    frames=list(rng.integers(0,256,(17,97,153,3),dtype=np.uint8));oracle=frames[0].copy()
    for image in frames[1:]:oracle=cv2.min(oracle,image)
    actual=dark_stack(frames,mode='channel',return_details=True)
    reference={'method':'OpenCV cv2.min and independent stable argsort',
        'maximum_code_difference':int(abs(actual[0].astype(int)-oracle.astype(int)).max()),
        'exact_all_channel_indices':bool(np.array_equal(actual[4],np.argsort(np.stack(frames),axis=0,kind='stable')[0]))}
    (output/'controlled.json').write_text(json.dumps({'baseline':BASELINE,'seed':SEED,'sources':provenance,'cases':rows,'mature_reference':reference},indent=2),encoding='utf8')
    print(json.dumps({'cases':len(rows),'mature_reference':reference}),flush=True)


def real(output):
    from photorecipelab.tonal_quality import dark_stack
    from photorecipelab.operations import read_image,run_workflow
    paths,info=sources('water');images=[read_image(p,1600) for p in paths];old=previous()['dark_stack'];rows=[]
    for mode,robust in [('source','off'),('source','second'),('channel','off'),('channel','second')]:
        a=old(images,mode=mode,robust=robust);b=dark_stack(images,mode=mode,robust=robust)
        rows.append({'mode':mode,'robust':robust,'candidate_maximum_code_difference':int(abs(a[0].astype(int)-b[0].astype(int)).max()),
            'rank_gap_preview_maximum_code_difference':int(abs(a[2].astype(int)-b[2].astype(int)).max())})
    for robust in ['off','second','isolated']:
        run_workflow('min',paths,output/('real-'+robust),1600,parameters={'dark_stage':'preview','dark_robust':robust})
    (output/'real.json').write_text(json.dumps({'source':info,'cases':rows},indent=2),encoding='utf8')
    print(json.dumps(rows),flush=True)


def worker(args):
    from photorecipelab.performance import apply_performance_mode
    from photorecipelab import tonal_quality
    from photorecipelab.operations import read_image,run_workflow
    apply_performance_mode('balanced');old=previous()
    if args.case=='24mp':
        rng=np.random.default_rng(SEED);images=[np.tile(rng.integers(20,220,(400,600,3),dtype=np.uint8),(10,10,1)) for _ in range(5)];info=None
    else:
        paths,info=sources('water');images=None if args.workflow else [read_image(p,1600) for p in paths]
    times=[]
    if args.workflow:
        workflow=run_workflow
        if args.worker=='previous':
            code=subprocess.check_output(['git','show',BASELINE+':apps/engine/photorecipelab/operations.py'],text=True,cwd=ROOT)
            ns={'__name__':'photorecipelab._previous_dark_operations','__package__':'photorecipelab'}
            exec(compile(code,'previous_operations.py','exec'),ns)
            tonal_quality.dark_stream_from_paths=old['dark_stream_from_paths'];workflow=ns['run_workflow']
        for i in range(3):
            start=time.perf_counter();workflow('min',paths,args.output/f'workflow-{args.worker}-{i}',1600,
                parameters={});times.append(time.perf_counter()-start)
    else:
        fn=old['dark_stack'] if args.worker=='previous' else tonal_quality.dark_stack
        for _ in range(3):
            start=time.perf_counter();result=fn(images,robust=args.robust);times.append(time.perf_counter()-start);del result
    print(json.dumps({'case':args.case,'version':args.worker,'robust':args.robust,'source':info,'seconds':times,'median_seconds':float(np.median(times)),
        'peak_rss_mib':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/(1024**2 if sys.platform=='darwin' else 1024),
        'scope':'fixed previous/current full workflow; current includes additional exact index TIFF and replacement map; no persistent decode cache' if args.workflow else args.robust+' source core; RSS includes decoded/generated inputs and prior freed outputs; no export'}))


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',required=True,type=Path)
    p.add_argument('--worker',choices=['previous','current']);p.add_argument('--case',choices=['water','24mp'],default='water')
    p.add_argument('--workflow',action='store_true');p.add_argument('--real',action='store_true')
    p.add_argument('--robust',choices=['off','second','isolated'],default='off',help='core worker mode; isolated only exists in current')
    args=p.parse_args();args.output.mkdir(parents=True,exist_ok=True)
    if args.worker:return worker(args)
    if args.real:return real(args.output)
    if not args.workflow:controlled(args.output)
    rows=[]
    for case in (['water'] if args.workflow else ['water','24mp']):
        for version in ['previous','current']:
            cmd=[sys.executable,__file__,'--output',str(args.output),'--worker',version,'--case',case]
            if args.workflow:cmd.append('--workflow')
            row=json.loads(subprocess.check_output(cmd,text=True,cwd=ROOT));rows.append(row);print(json.dumps({k:v for k,v in row.items() if k!='source'}),flush=True)
    (args.output/('workflow-performance.json' if args.workflow else 'core-performance.json')).write_text(json.dumps(rows,indent=2),encoding='utf8')


if __name__=='__main__':main()
