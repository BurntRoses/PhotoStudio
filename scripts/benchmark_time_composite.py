#!/usr/bin/env python3
"""Licensed temporal photographs, scalar checks and isolated resource comparison."""
import argparse,json,resource,subprocess,sys,time
from pathlib import Path
import cv2,numpy as np
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'apps/engine'))
BASELINE='660c0ed459d0b916f36c7d2e5e371d603dc2c4fa'


def old_function(method):
    file='temporal_quality.py' if method=='timeslice' else 'scene_quality.py'
    code=subprocess.check_output(['git','show',BASELINE+':apps/engine/photorecipelab/'+file],cwd=ROOT,text=True)
    scope={'__package__':'photorecipelab','__name__':'photorecipelab._old_time'}
    exec(compile(code,'fixed-old-time.py','exec'),scope)
    return scope['slice_sequence' if method=='timeslice' else 'time_gradient']


def sources(count):
    from photorecipelab.sample_packs import entry,folder,installed
    from photorecipelab.model_manager import sha256
    from photorecipelab.operations import read_image
    pack=entry('eso-twilight');assert installed(pack)
    images=[];info=[]
    for item in pack['files'][:count]:
        path=folder(pack)/item['name'];assert sha256(path)==item['sha256']
        images.append(read_image(path,1600));info.append({'name':item['name'],'sha256':item['sha256']})
    return images,{'source':pack['source'],'author':pack['author'],'license':pack['license'],'files':info}


def workflow_worker(args):
    from photorecipelab import operations,temporal_quality,scene_quality
    from photorecipelab.sample_packs import entry,folder
    from photorecipelab.performance import apply_performance_mode
    apply_performance_mode('balanced')
    if args.case=='24mp':
        paths=sorted((args.output/'inputs24mp').glob('*.png'))
    else:
        pack=entry('eso-twilight');count=48 if args.method=='timeslice' else 24
        paths=[folder(pack)/f['name'] for f in pack['files'][:count]]
    if args.worker=='old':
        temporal_quality.slice_sequence=old_function('timeslice')
        scene_quality.time_gradient=old_function('gradient_blend')
        code=subprocess.check_output(['git','show',BASELINE+':apps/engine/photorecipelab/operations.py'],cwd=ROOT,text=True)
        scope={'__package__':'photorecipelab','__name__':'photorecipelab._old_ops'}
        exec(compile(code,'fixed-old-operations.py','exec'),scope)
        fn=scope['_timeslice' if args.method=='timeslice' else '_gradient_blend']
    else:fn=operations._timeslice if args.method=='timeslice' else operations._gradient_blend
    target=args.output/('workflow-'+args.case+'-'+args.method+'-'+args.worker);target.mkdir(exist_ok=True)
    options={'auto_align':False,'auto_crop':False}
    if args.method=='timeslice':options['feather']=.4
    start=time.perf_counter();fn(paths,target,0,**options);elapsed=time.perf_counter()-start
    print(json.dumps({'method':args.method,'version':args.worker,'case':args.case,
        'scope':'workflow decode+render+export, no cache context','seconds':elapsed,
        'peak_process_rss_mib':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/(1024**2 if sys.platform=='darwin' else 1024),
        'frames':len(paths)}))


def worker(args):
    from photorecipelab.performance import apply_performance_mode
    apply_performance_mode('balanced')
    if args.case=='24mp':
        tile=np.random.default_rng(20261106).integers(20,220,(400,600,3),dtype=np.uint8)
        images=[np.tile(tile,(10,10,1)) for _ in range(5)]
    else:images,_=sources(48 if args.method=='timeslice' else 24)
    from photorecipelab.temporal_quality import slice_sequence
    from photorecipelab.scene_quality import time_gradient
    fn=old_function(args.method) if args.worker=='old' else slice_sequence if args.method=='timeslice' else time_gradient
    options={'feather':.4} if args.method=='timeslice' else {}
    start=time.perf_counter();output=fn(images,**options);elapsed=time.perf_counter()-start
    print(json.dumps({'method':args.method,'version':args.worker,'case':args.case,'seconds':elapsed,
        'peak_process_rss_mib':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/(1024**2 if sys.platform=='darwin' else 1024),
        'shape':list(output[0].shape),'frames':len(images)}))


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',required=True,type=Path)
    p.add_argument('--worker',choices=['old','new']);p.add_argument('--case',choices=['24mp','real'],default='real')
    p.add_argument('--method',choices=['timeslice','gradient_blend'],default='timeslice')
    p.add_argument('--workflow',action='store_true',help='measure decode, streaming preparation and export, too')
    args=p.parse_args();args.output.mkdir(parents=True,exist_ok=True)
    if args.worker:return workflow_worker(args) if args.workflow else worker(args)
    from photorecipelab.temporal_quality import slice_sequence
    from photorecipelab.scene_quality import time_gradient
    from photorecipelab.time_composite import plan_axis,render_plan
    from photorecipelab.image_io import imwrite
    if args.workflow:
        from photorecipelab.image_io import imwrite
        directory=args.output/'inputs24mp';directory.mkdir(exist_ok=True)
        for i in range(5):
            path=directory/f'{i}.png'
            if not path.exists():
                frame=np.tile(np.random.default_rng(20261106+i).integers(40,180,(400,600,3),dtype=np.uint8),(10,10,1))
                assert imwrite(path,frame)
        runs=[]
        for case in ['real','24mp']:
            for method in ['timeslice','gradient_blend']:
                for version in ['old','new']:
                    row=json.loads(subprocess.check_output([sys.executable,__file__,'--output',str(args.output),
                        '--case',case,'--method',method,'--worker',version,'--workflow'],cwd=ROOT,text=True))
                    print(json.dumps(row),flush=True);runs.append(row)
        (args.output/'workflow-performance.json').write_text(json.dumps(runs,indent=2),encoding='utf8')
        return
    rows=[]
    for length,count in [(16,5),(17,7),(31,15),(60,29),(101,30)]:
        frames=[np.full((16,length,3),100,np.uint8)]*count
        for f in [.1,.3,.5]:
            old=old_function('timeslice')(frames,feather=f)[0];new=slice_sequence(frames,feather=f)[0]
            rows.append({'length':length,'frames':count,'feather':f,'old_max_error':int(np.max(abs(old.astype(int)-100))),
                         'new_max_error':int(np.max(abs(new.astype(int)-100)))})
    images,provenance=sources(48)
    for method,fn,options in [('timeslice',slice_sequence,{'feather':.4}),('gradient_blend',time_gradient,{})]:
        frames=images if method=='timeslice' else images[:24]
        old=old_function(method)(frames,**options)[0];new=fn(frames,**options)[0]
        imwrite(args.output/(method+'-old.png'),old);imwrite(args.output/(method+'-new.png'),new)
    (args.output/'quality.json').write_text(json.dumps({'constant_invariance_cases':rows,'real_source':provenance,
        'scope':'constant source invariance is ground truth; real twilight has no unique reference composite'},indent=2),encoding='utf8')
    runs=[]
    for case in ['real','24mp']:
        for method in ['timeslice','gradient_blend']:
            for version in ['old','new']:
                result=subprocess.check_output([sys.executable,__file__,'--output',str(args.output),'--case',case,
                    '--method',method,'--worker',version],cwd=ROOT,text=True)
                row=json.loads(result);print(json.dumps(row),flush=True);runs.append(row)
    (args.output/'performance.json').write_text(json.dumps(runs,indent=2),encoding='utf8')


if __name__=='__main__':main()
