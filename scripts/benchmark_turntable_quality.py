#!/usr/bin/env python3
"""Licensed turntable, colour/native-detail controls and full resource runs."""
import argparse,json,resource,subprocess,sys,time
from pathlib import Path
import cv2
import numpy as np
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'apps/engine'))
BASELINE='de52c9337bffcfcf49e6f19a18b2c3586c8f9fc5'
SEED=20261107


def old_module(name):
    code=subprocess.check_output(['git','show',BASELINE+':apps/engine/photorecipelab/'+name+'.py'],text=True,cwd=ROOT)
    scope={'__name__':'photorecipelab._old_'+name,'__package__':'photorecipelab'}
    exec(compile(code,'previous_'+name+'.py','exec'),scope);return scope


def sources():
    from photorecipelab.sample_packs import entry,folder,installed
    from photorecipelab.model_manager import sha256
    p=entry('beethefirst-turntable');assert installed(p);paths=[folder(p)/f['name'] for f in p['files']]
    assert [sha256(path) for path in paths]==[f['sha256'] for f in p['files']]
    return paths,{k:p[k] for k in ['id','author','source','license','modifications']}|{'files':[{'name':f['name'],'sha256':f['sha256']} for f in p['files']]}


def controlled(output):
    from photorecipelab.geometry_quality import orbit_sequence_report
    from photorecipelab.turntable_quality import describe,distance
    colours=[(80,80,80),(200,50,93),(20,100,63),(0,100,72)]
    frames=[np.full((120,160,3),colour,np.uint8) for colour in colours];names=list('abcd')
    old=old_module('geometry_quality')['orbit_sequence_report']
    a=old(frames,names);b=orbit_sequence_report(frames,names)
    first,mask,_=describe(frames[0]);second,mask_b,_=describe(frames[1]);common=mask&mask_b
    x=first[common];y=second[common]
    reference=.35*cv2.norm(x,y,cv2.NORM_L1)/x.size+.65*cv2.norm(x-x.mean(),y-y.mean(),cv2.NORM_L1)/x.size
    gray=np.tile(np.where(np.arange(1024)%4<2,40,220).astype(np.uint8),(768,1));sharp=cv2.merge([gray]*3);blur=cv2.GaussianBlur(sharp,(0,0),2)
    report={'baseline':BASELINE,'isoluminant_colours_bgr':colours,'gray_codes':[int(cv2.cvtColor(np.uint8([[c]]),cv2.COLOR_BGR2GRAY)[0,0]) for c in colours],
        'possible_duplicate_positions':{'previous':a['possible_duplicate_positions'],'current':b['possible_duplicate_positions']},
        'independent_OpenCV_NORM_L1_distance':reference,'current_distance':distance(first,second,mask,mask_b),
        'native_high_frequency_detail':{'sharp':describe(sharp)[2]['quality']['sharpness'],'blurred':describe(blur)[2]['quality']['sharpness']},
        'scope':'controlled colours and grating; appearance/detail proxies do not prove physical view angle or full-circle coverage'}
    (output/'controlled.json').write_text(json.dumps(report,indent=2));print(json.dumps(report),flush=True)


def real(output):
    from photorecipelab.operations import run_workflow,read_image
    from photorecipelab.turntable_review import export_confirmed
    from photorecipelab.image_io import imread
    paths,source=sources();target=output/'real-preview';start=time.perf_counter()
    result=run_workflow('spin360',paths,target,1600,parameters={'spin_stage':'preview'})
    seconds=time.perf_counter()-start
    differences=[]
    for i,path in enumerate(paths):differences.append(int(abs(imread(target/f'frames/{i:04d}.png').astype(int)-read_image(path,1600).astype(int)).max()))
    confirmed=export_confirmed(target,result['turntable_preparation'],output/'real-confirmed','real-validation')
    record={'source':source,'max_edge':1600,'preview_seconds_single':seconds,'frames':len(paths),
        'maximum_working_pixel_difference':max(differences),'result':result,'confirmation':confirmed['turntable_confirmation']}
    (output/'real.json').write_text(json.dumps(record,indent=2),encoding='utf8')
    print(json.dumps({k:v for k,v in record.items() if k not in {'result','source','confirmation'}}),flush=True)


def worker(args):
    from photorecipelab import operations,geometry_quality,geometry_viewers
    from photorecipelab.performance import apply_performance_mode
    apply_performance_mode('balanced');source=None
    if args.case=='24mp':
        paths=[Path(f'{i:04d}.png') for i in range(4)]
        def reader(path,edge):
            tile=np.random.default_rng(SEED+int(path.stem)).integers(20,220,(400,600,3),dtype=np.uint8)
            return np.tile(tile,(10,10,1))
        operations.read_image=reader
    else:paths,source=sources()
    workflow=operations.run_workflow
    if args.worker=='previous':
        geometry_quality.orbit_sequence_report=old_module('geometry_quality')['orbit_sequence_report']
        geometry_viewers.write_turntable_viewer=old_module('geometry_viewers')['write_turntable_viewer']
        scope=old_module('operations')
        if args.case=='24mp':scope['read_image']=operations.read_image
        workflow=scope['run_workflow']
    times=[];sizes=[]
    for i in range(3):
        folder=args.output/f'perf-{args.case}-{args.worker}-{i}';start=time.perf_counter()
        workflow('spin360',paths,folder,0 if args.case=='24mp' else 1600,parameters={'spin_format':'jpeg' if args.worker=='jpeg' else 'png'})
        times.append(time.perf_counter()-start);sizes.append((folder/'complete_result.zip').stat().st_size)
    print(json.dumps({'case':args.case,'version':args.worker,'source':source,'seconds':times,'median_seconds':float(np.median(times)),
        'zip_bytes':sizes,'peak_rss_mib':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/(1024**2 if sys.platform=='darwin' else 1024),
        'scope':'full decode/QA/encode/viewer/contact/ZIP; new native QA and default PNG differ from old JPEG. Generated frames read one at a time.'}))


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',required=True,type=Path)
    p.add_argument('--worker',choices=['previous','png','jpeg']);p.add_argument('--case',choices=['real','24mp'],default='real')
    p.add_argument('--real',action='store_true');p.add_argument('--performance-only',action='store_true')
    args=p.parse_args();args.output.mkdir(parents=True,exist_ok=True)
    if args.worker:return worker(args)
    if args.real:return real(args.output)
    if not args.performance_only:controlled(args.output)
    rows=[]
    for case in ['real','24mp']:
        for version in ['previous','png','jpeg']:
            cmd=[sys.executable,__file__,'--output',str(args.output),'--worker',version,'--case',case]
            row=json.loads(subprocess.check_output(cmd,text=True,cwd=ROOT));rows.append(row)
            print(json.dumps({k:v for k,v in row.items() if k!='source'}),flush=True)
    (args.output/'performance.json').write_text(json.dumps(rows,indent=2),encoding='utf8')


if __name__=='__main__':main()
