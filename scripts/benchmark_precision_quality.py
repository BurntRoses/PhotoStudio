#!/usr/bin/env python3
"""Fixed linear-code degradations, actual Astropy reference and resource runs."""
import argparse,hashlib,json,resource,subprocess,sys,time
from pathlib import Path
import cv2
import numpy as np
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'apps/engine'))
BASELINE='273666bad77f7ef96b86b821217088c177f2d2fd';SEED=20261107


def previous(name):
    code=subprocess.check_output(['git','show',BASELINE+':apps/engine/photorecipelab/'+name+'.py'],text=True,cwd=ROOT)
    scope={'__name__':'photorecipelab._previous_'+name,'__package__':'photorecipelab'}
    exec(compile(code,'previous_'+name+'.py','exec'),scope);return scope


def source(pack_id):
    from photorecipelab.sample_packs import entry,folder,installed
    from photorecipelab.model_manager import sha256
    pack=entry(pack_id);assert installed(pack);paths=[folder(pack)/f['name'] for f in pack['files']]
    assert [sha256(p) for p in paths]==[f['sha256'] for f in pack['files']]
    return paths,{k:pack[k] for k in ['id','author','source','license']}|{'hashes':[f['sha256'] for f in pack['files']]}


def signal_cases(seed=810):
    """Known linear signal, actual Poisson counts plus Gaussian read noise.

    Synthetic radiometric noise is separate from real RAW crops and optical
    truth. Gain is DN per electron; no camera gain calibration is inferred.
    """
    for kind in ['bands', 'checker', 'ramp']:
        for count in [5, 7, 15]:
            for gain in [.5, 2., 8.]:
                for transient in [0, 300]:
                    rng=np.random.default_rng(seed);h,w=192,288;yy,xx=np.mgrid[:h,:w]
                    if kind=='bands':signal=np.choose(xx//96,[512,12000,48000]).astype(np.float32)
                    elif kind=='checker':signal=np.choose((xx//16+yy//16)%3,[512,12000,48000]).astype(np.float32)
                    else:signal=(512+(48000-512)*(xx/w)**2).astype(np.float32)
                    base=np.repeat(signal[...,None],3,axis=2);base[...,1]*=.8;base[...,2]*=.6
                    truth=np.uint16(base+.5);frames=[]
                    for index in range(count):
                        image=rng.poisson(base/gain)*gain+rng.normal(0,12,base.shape)
                        if index==2:image[40:80,40:80]+=transient
                        frames.append(np.uint16(np.clip(image+.5,0,65535)))
                    yield f'{kind}-n{count}-g{gain:g}-t{transient}',truth,frames


def controlled(dest, signal_dependent=False, signal_seed=810):
    import astropy
    from astropy.stats import sigma_clip
    from photorecipelab.precision import read_linear16
    from photorecipelab.precision_robust import robust_mean16
    old=previous('precision_robust')['robust_mean16'];rng=np.random.default_rng(SEED);rows=[];sources=[]
    for pack in ['hdrplus-tree-burst','hdrplus-chair-burst']:
        paths,info=source(pack);sources.append(info);image,_=read_linear16(paths[0],1200)
        h,w=image.shape[:2];base=np.ascontiguousarray(image[h//2-64:h//2+64,w//2-96:w//2+96])
        for noise in [0,2,20,100,500]:
            for transient in [0,32,80,5000]:
                frames=[np.uint16(np.clip(base.astype(float)+rng.normal(0,noise,base.shape)+.5,0,65535)) for _ in range(7)]
                frames[2][30:90,45:140]=np.uint16(np.clip(frames[2][30:90,45:140].astype(float)+transient,0,65535))
                a=old(frames)[0];b=robust_mean16(frames)[0]
                reference=sigma_clip(np.stack(frames).astype(np.float64),axis=0,cenfunc='median',stdfunc='mad_std',maxiters=5,sigma=3)
                c=np.uint16(np.clip(reference.mean(axis=0).filled(0)+.5,0,65535))
                values={}
                for label,out in [('previous',a),('current',b),('astropy',c)]:
                    values[label]={'rmse_dn':float(np.sqrt(np.mean((out.astype(float)-base)**2))),
                        'transient_roi_rmse_dn':float(np.sqrt(np.mean((out[30:90,45:140].astype(float)-base[30:90,45:140])**2)))}
                rows.append({'pack':pack,'sigma_dn':noise,'transient_dn':transient,'results':values})
    if signal_dependent:
        for name,base,frames in signal_cases(signal_seed):
            a=old(frames)[0];b,report=robust_mean16(frames)
            reference=sigma_clip(np.stack(frames).astype(np.float64),axis=0,cenfunc='median',stdfunc='mad_std',maxiters=5,sigma=3)
            c=np.uint16(np.clip(reference.mean(axis=0).filled(0)+.5,0,65535))
            values={label:{'rmse_dn':float(np.sqrt(np.mean((image.astype(float)-base)**2))),
                           'transient_roi_rmse_dn':float(np.sqrt(np.mean((image[40:80,40:80].astype(float)-base[40:80,40:80])**2)))}
                    for label,image in [('previous',a),('current',b),('astropy',c)]}
            rows.append({'case':name,'kind':'generated Poisson plus Gaussian read noise','seed':signal_seed,
                         'results':values,'noise_estimation':report['noise_estimation']})
    record={'baseline':BASELINE,'seed':SEED,'sources':sources,'astropy_version':astropy.__version__,'cases':rows,
        'scope':'40 controlled degradations of fixed RAW crops, optionally 54 known-signal Poisson/read-noise cases; not clean optical RAW pairs; Astropy is independent per-colour iterative clipping'}
    (dest/'controlled.json').write_text(json.dumps(record,indent=2),encoding='utf8')
    print(json.dumps({'cases':len(rows),'better_previous':sum(r['results']['current']['rmse_dn']<r['results']['previous']['rmse_dn'] for r in rows),
        'equal_previous':sum(r['results']['current']['rmse_dn']==r['results']['previous']['rmse_dn'] for r in rows),
        'better_astropy':sum(r['results']['current']['rmse_dn']<r['results']['astropy']['rmse_dn'] for r in rows)}),flush=True)


def core_inputs(dest):
    folder=dest/'core-inputs';folder.mkdir(exist_ok=True);paths=[]
    for index in range(5):
        path=folder/f'{index}.npy';paths.append(path)
        if path.exists():continue
        output=np.lib.format.open_memmap(path,mode='w+',dtype=np.uint16,shape=(4000,6000,3))
        tile=np.random.default_rng(SEED).integers(2000,40000,(400,600,3),dtype=np.uint16)
        noise=np.random.default_rng(SEED+index+1).normal(0,20,tile.shape)
        values=np.uint16(np.clip(tile.astype(float)+noise+.5,0,65535))
        for y in range(0,4000,400):output[y:y+400]=np.tile(values,(1,10,1))
        if index==2:output[1300:1700,2400:3600]+=5000
        output.flush();output._mmap.close()
    return paths


def worker(args):
    from photorecipelab.precision import precision_average
    from photorecipelab.precision_robust import robust_mean16
    from photorecipelab.performance import apply_performance_mode
    apply_performance_mode('balanced');source_info=None;core_sha=None;precision_report=None
    if args.case=='core24':
        frames=[np.load(p,mmap_mode='r') for p in sorted((args.output.parent/'core-inputs').glob('*.npy'))]
        fn=previous('precision_robust')['robust_mean16'] if args.worker=='previous' else robust_mean16
        start=time.perf_counter();output,report=fn(frames);seconds=time.perf_counter()-start
        core_sha=hashlib.sha256(memoryview(output)).hexdigest()
    else:
        paths,source_info=source(args.case);fn=precision_average
        if args.worker=='previous':
            import photorecipelab.precision_robust as reducer
            reducer.robust_mean16=previous('precision_robust')['robust_mean16'];fn=previous('precision')['precision_average']
        start=time.perf_counter();result=fn(paths,args.output,max_edge=1600,registration='translation',temporal_reject='mad');seconds=time.perf_counter()-start
        precision_report=result['precision']
    record={'method':args.worker,'case':args.case,'seconds':seconds,'source':source_info,
        'peak_process_rss_mib':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/(2**20 if sys.platform=='darwin' else 1024),
        'scope':'core24 is generated tiled uint16 mmap data, not real high-resolution photography; full RAW includes decoding, alignment, maps, encoding and verification'}
    if core_sha:record['core_output_sha256']=core_sha
    if precision_report:record['temporal_rejection_report']=precision_report['temporal_rejection_report']
    (args.output/'measurement.json').write_text(json.dumps(record,indent=2),encoding='utf8')
    print(json.dumps({key:value for key,value in record.items() if key not in {'source','temporal_rejection_report'}}),flush=True)


def resources(dest):
    core_inputs(dest);records=[]
    for case in ['core24','hdrplus-tree-burst','hdrplus-chair-burst']:
        for version in ['previous','current']:
            for repeat in range(3):
                target=dest/f'{case}-{version}-{repeat}'
                subprocess.run([sys.executable,__file__,'--output',str(target),'--worker',version,'--case',case,
                                '--baseline-ref',BASELINE],check=True)
                records.append(json.loads((target/'measurement.json').read_text(encoding='utf8')))
    (dest/'performance.json').write_text(json.dumps(records,indent=2),encoding='utf8')


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',required=True,type=Path)
    parser.add_argument('--resources',action='store_true');parser.add_argument('--worker',choices=['previous','current'])
    parser.add_argument('--baseline-ref',default=BASELINE)
    parser.add_argument('--signal-dependent',action='store_true',help='Add known-signal Poisson plus Gaussian read-noise cases')
    parser.add_argument('--signal-seed',type=int,default=810)
    parser.add_argument('--case',choices=['core24','hdrplus-tree-burst','hdrplus-chair-burst']);args=parser.parse_args()
    BASELINE=args.baseline_ref
    args.output.mkdir(parents=True,exist_ok=True)
    if args.worker:worker(args)
    elif args.resources:resources(args.output)
    else:controlled(args.output,args.signal_dependent,args.signal_seed)
