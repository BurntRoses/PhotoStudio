#!/usr/bin/env python3
"""Fixed previous CLAHE pixels versus exact table evaluation and resources.

Generated images are not camera photographs. Real source bytes/permissions
are inherited from the installed sample manifest and verified before reads.
"""
from __future__ import annotations
import argparse,json,resource,subprocess,sys,time
from pathlib import Path

import cv2
import numpy as np

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'apps/engine'))
BASELINE='906234dd1e3f7f2cecdb1dda61de73cd6c14189e'
SEED=20261107


def baseline():
    code=subprocess.check_output(['git','show',BASELINE+':apps/engine/photorecipelab/contrast_quality.py'],cwd=ROOT,text=True)
    ns={'__name__':'photorecipelab._previous_contrast','__package__':'photorecipelab'}
    exec(compile(code,'previous_contrast.py','exec'),ns)
    return ns['enhance_contrast']


def real_source(case):
    from photorecipelab.sample_packs import entry,folder,installed
    from photorecipelab.model_manager import sha256
    pack_id,name={'tree':('hdrplus-tree-burst','payload_N000.dng'),
        'lily':('lily-focus','lily-0008.jpg'),'museum':('empa-museum',None)}[case]
    pack=entry(pack_id);assert installed(pack)
    record=next((r for r in pack['files'] if r['name']==name),pack['files'][0]);path=folder(pack)/record['name']
    assert sha256(path)==record['sha256']
    return path,{k:pack[k] for k in ['id','author','source','license']}|{'file':record['name'],'sha256':record['sha256']}


def real_image(case):
    from photorecipelab.operations import read_image
    path,source=real_source(case)
    return read_image(path,1600),source


def compare(image,params,old,new):
    a=old(image,return_gate=True,**params);b=new(image,return_gate=True,**params)
    return {'parameters':params,'shape':list(image.shape),'maximum_code_difference':{
        name:int(np.max(abs(a[i].astype(np.int16)-b[i].astype(np.int16))))
        for i,name in [(0,'candidate'),(1,'change'),(3,'gate')]},
        'changed_element_fraction':{name:float(np.mean(a[i]!=b[i]))
        for i,name in [(0,'candidate'),(1,'change'),(3,'gate')]}}


def equivalence(output):
    from photorecipelab.contrast_quality import enhance_contrast
    old=baseline();rng=np.random.default_rng(SEED);rows=[];sources=[]
    params=[dict(mix=m,shadow_protect=p,clip=c,grid=g) for m,p,c,g in
        [(0,.6,2.,8),(.75,.6,2.,8),(1,0,5.,16),(.05,1,1.,4),(.9,.75,3.25,11)]]
    for shape in [(17,19,3),(73,91,3),(256,384,3),(511,797,3)]:
        for settings in params:rows.append(compare(rng.integers(0,256,shape,dtype=np.uint8),settings,old,enhance_contrast))
    for case in ['tree','lily','museum']:
        image,info=real_image(case);sources.append(info)
        for settings in params[1:]:
            row=compare(image,settings,old,enhance_contrast);row['case']=case;rows.append(row)
        # Inspect the optimized default on exactly the same licensed image.
        from photorecipelab.image_io import imwrite
        assert imwrite(output/(case+'-optimized.png'),enhance_contrast(image)[0])
    report={'baseline':BASELINE,'seed':SEED,'sources':sources,'cases':rows,
        'scope':'uint8 candidate/change/gate equality under this build; not a universal new photographic truth'}
    (output/'equivalence.json').write_text(json.dumps(report,indent=2),encoding='utf8')
    print(json.dumps({'comparisons':len(rows),'all_exact':all(not any(r['maximum_code_difference'].values()) for r in rows)}),flush=True)


def worker(args):
    from photorecipelab.contrast_quality import enhance_contrast
    from photorecipelab.performance import apply_performance_mode
    apply_performance_mode('balanced')
    if args.workflow:
        from photorecipelab import contrast_quality
        from photorecipelab.operations import run_workflow
        path,source=(args.output/'generated24mp.png',None) if args.case=='24mp' else real_source(args.case)
        if args.worker=='previous':contrast_quality.enhance_contrast=baseline()
        times=[]
        for i in range(3):
            target=args.output/('workflow-'+args.case+'-'+args.worker+'-'+str(i))
            start=time.perf_counter()
            result=run_workflow('clahe',[path],target,0 if args.case=='24mp' else 1600,
                parameters={'contrast_stage':'preview'})
            times.append(time.perf_counter()-start)
            del result
        print(json.dumps({'case':args.case,'version':args.worker,'source':source,'seconds':times,
            'median_seconds':float(np.median(times)),
            'process_peak_rss_mib':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/(1024**2 if sys.platform=='darwin' else 1024),
            'scope':'3 full previews incl decode/analysis/render/PNG+JPEG/report/SHA; no persistent decode cache context'}))
        return
    if args.case=='24mp':
        tile=np.random.default_rng(SEED).integers(20,210,(400,600,3),dtype=np.uint8)
        image=np.tile(tile,(10,10,1));source=None
    else:image,source=real_image(args.case)
    fn=baseline() if args.worker=='previous' else enhance_contrast
    times=[]
    for _ in range(3):
        start=time.perf_counter();out=fn(image);times.append(time.perf_counter()-start)
        del out
    print(json.dumps({'case':args.case,'version':args.worker,'source':source,'shape':list(image.shape),
        'seconds':times,'median_seconds':float(np.median(times)),
        'process_peak_rss_mib':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/(1024**2 if sys.platform=='darwin' else 1024),
        'scope':'3 core runs, excludes decode/export; RSS includes input and prior outputs within same process'}))


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',required=True,type=Path)
    p.add_argument('--worker',choices=['previous','optimized']);p.add_argument('--case',choices=['tree','lily','museum','24mp'],default='tree')
    p.add_argument('--performance-only',action='store_true')
    p.add_argument('--workflow',action='store_true',help='measure full preview incl decode and export')
    args=p.parse_args();args.output.mkdir(parents=True,exist_ok=True)
    if args.worker:return worker(args)
    if not args.performance_only and not args.workflow:equivalence(args.output)
    if args.workflow and not (args.output/'generated24mp.png').exists():
        from photorecipelab.image_io import imwrite
        tile=np.random.default_rng(SEED).integers(20,210,(400,600,3),dtype=np.uint8)
        assert imwrite(args.output/'generated24mp.png',np.tile(tile,(10,10,1)))
    runs=[]
    for case in ['tree','lily','museum','24mp']:
        for method in ['previous','optimized']:
            command=[sys.executable,__file__,'--output',str(args.output),'--worker',method,'--case',case]
            if args.workflow:command.append('--workflow')
            row=json.loads(subprocess.check_output(command,cwd=ROOT,text=True));runs.append(row)
            print(json.dumps(row),flush=True)
    (args.output/('workflow-performance.json' if args.workflow else 'performance.json')).write_text(json.dumps(runs,indent=2),encoding='utf8')


if __name__=='__main__':main()
