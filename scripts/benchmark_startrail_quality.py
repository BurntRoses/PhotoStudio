#!/usr/bin/env python3
"""Licensed linear trails, overrange colour tests and isolated resources."""
import argparse,json,resource,subprocess,sys,time
from pathlib import Path
import cv2
import numpy as np
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'apps/engine'))
BASELINE='e893ed9a757c58e3178a762b7850c7019399dd0e'
SEED=20261107


def previous():
    code=subprocess.check_output(['git','show',BASELINE+':apps/engine/photorecipelab/astronomy.py'],text=True,cwd=ROOT)
    ns={'__name__':'photorecipelab._previous_astronomy','__package__':'photorecipelab'}
    exec(compile(code,'previous_astronomy.py','exec'),ns);return ns


def paths(case):
    from photorecipelab.sample_packs import entry,folder,installed
    from photorecipelab.model_manager import sha256
    pack=entry({'raw':'mobile-orion','video':'canopus-stars'}[case]);assert installed(pack)
    files=pack['files'] if case=='raw' else pack['files'][:120]
    result=[folder(pack)/f['name'] for f in files];assert [sha256(p) for p in result]==[f['sha256'] for f in files]
    return result,{k:pack[k] for k in ['id','author','source','license','capture_order']}|{
        'files':[{'name':f['name'],'sha256':f['sha256']} for f in files]}


def controlled(output):
    from photorecipelab.startrail_quality import display_planes,combine,corrections
    from photorecipelab.editing import linear_to_srgb
    levels=np.linspace(.05,8,1024,dtype=np.float32);ratios=np.array([[1.,.2,.1],[.1,1.,.3],[.1,.3,1.],[1.,1.,1.]],np.float32)
    rgb=(levels[None,:,None]*ratios[:,None,:]).astype(np.float32);lum=rgb@np.float32([.2126,.7152,.0722]);excess=np.maximum(lum-1,0)
    old_linear=rgb*np.where(lum>1,(1+excess/(1+.7*excess))/np.maximum(lum,1e-7),1)[:,:,None]
    old=np.uint16(np.clip(linear_to_srgb(old_linear)*65535+.5,0,65535));new=display_planes(rgb)[1]
    def chroma(codes):
        v=codes.astype(float)/65535;v=np.where(v<=.04045,v/12.92,((v+.055)/1.055)**2.4)
        return v/np.maximum(v.sum(axis=2,keepdims=True),1e-12)
    truth=rgb/rgb.sum(axis=2,keepdims=True)
    errors={name:{'mean_maximum_channel_error':float(np.abs(chroma(v)-truth).max(axis=2).mean()),
        'p99_maximum_channel_error':float(np.quantile(np.abs(chroma(v)-truth).max(axis=2),.99))} for name,v in [('previous',old),('current',new)]}
    rng=np.random.default_rng(SEED);images=list(rng.uniform(0,.7,(7,97,153,3)).astype(np.float32));frame_paths=[Path(str(i)) for i in range(7)]
    def reader(p,edge,encoding='srgb'):return images[int(p.name)].copy(),{'working_space':'linear sRGB','source_bit_depth':32}
    src,idx,_=combine(frame_paths,reader,0,{'startrail_pixel_mode':'channel'});oracle=images[0].copy()
    for v in images[1:]:oracle=cv2.max(oracle,v)
    checks={'channel_max_difference_from_OpenCV':float(abs(src-oracle).max()),'exact_source_indices':bool(np.array_equal(idx,np.argmax(np.stack(images),axis=0)))}
    twilight=[{'log2_luminance':v,'reliable':True} for v in np.linspace(-10,-8,21)];old_ev=np.array([m['log2_luminance'] for m in twilight])
    old_correction=np.array([np.median(old_ev[max(0,i-2):min(len(old_ev),i+3)])-old_ev[i] for i in range(len(old_ev))])
    report={'baseline':BASELINE,'seed':SEED,'controlled_colour':errors,'mature_reference':checks,
        'monotonic_twilight_endpoint_ev':{'previous':[float(old_correction[0]),float(old_correction[-1])],'current':[corrections(twilight)[0],corrections(twilight)[-1]]},
        'scope':'synthetic linear colour and temporal ramps; no claim of camera colour calibration'}
    (output/'controlled.json').write_text(json.dumps(report,indent=2),encoding='utf8');print(json.dumps(report),flush=True)


def worker(args):
    from photorecipelab.performance import apply_performance_mode
    from photorecipelab.editing import read_working
    from photorecipelab.startrail_quality import combine
    from photorecipelab.astronomy import star_trails
    apply_performance_mode('balanced');ns=previous();info=None
    if args.case=='24mp':
        rng=np.random.default_rng(SEED);images=[np.tile(rng.uniform(.005,.7,(400,600,3)).astype(np.float32),(10,10,1)) for _ in range(3)]
        source=[Path(str(i)) for i in range(3)]
        def reader(path,edge,encoding='srgb'):
            v=images[int(path.name)]
            if edge and max(v.shape[:2])>edge:v=cv2.resize(v,(720,480),interpolation=cv2.INTER_AREA)
            return v.copy(),{'working_space':'linear sRGB','source_bit_depth':32}
    else:source,info=paths(args.case);reader=read_working
    times=[]
    if args.workflow:
        ns['read_working']=reader;fn=ns['star_trails'] if args.worker=='previous' else star_trails
        for i in range(3):
            start=time.perf_counter();fn(source,args.output/f'workflow-{args.case}-{args.worker}-{i}',1600,{});times.append(time.perf_counter()-start)
    else:
        ns['read_working']=reader;ns['save_linear']=lambda rgb,*a,**k:rgb
        for _ in range(3):
            start=time.perf_counter()
            result=ns['star_trails'](source,args.output,0,{}) if args.worker=='previous' else combine(source,reader,0,{})
            times.append(time.perf_counter()-start);del result
    print(json.dumps({'case':args.case,'version':args.worker,'source':info,'seconds':times,'median_seconds':float(np.median(times)),
        'peak_rss_mib':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/(1024**2 if sys.platform=='darwin' else 1024),
        'scope':'full linear workflow incl decoding and FITS/PNG/TIFF; changed source diagnostics and display mapping' if args.workflow else 'core source selection incl diagnostic decode, no export; RSS includes generated inputs/decoder and prior freed outputs'}))


def real(output):
    from photorecipelab.editing import read_working
    from photorecipelab.startrail_quality import combine,save
    old=previous();old['save_linear']=lambda rgb,*a,**k:rgb
    records=[]
    for case in ['raw','video']:
        source,info=paths(case);rgb,indices,report=combine(source,read_working,1600,{})
        folder=output/('real-'+case);save(rgb,indices,folder,report)
        # Compare source selection under the same display-linear decoding and max edge.
        before=old['star_trails'](source,folder,1600,{})
        record={'case':case,'source':info,'working_size':list(rgb.shape[1::-1]),
            'linear_difference_from_previous':float(np.max(abs(rgb-before))),
            'linear_peak':float(rgb.max()),'display':report['display_stretch']};records.append(record)
        print(json.dumps({k:v for k,v in record.items() if k!='source'}),flush=True)
    (output/'real.json').write_text(json.dumps(records,indent=2),encoding='utf8')


def native(output):
    from PIL import Image
    from astropy.io import fits
    import tifffile
    from photorecipelab.operations import run_workflow
    from photorecipelab.startrail_review import export_confirmed
    from photorecipelab.model_manager import sha256
    source,info=paths('raw');before=[sha256(p) for p in source]
    target=output/'native-raw-preview';start=time.perf_counter()
    data=run_workflow('max',source,target,0,parameters={'trail_pipeline':'linear','trail_stage':'preview'})
    seconds=time.perf_counter()-start
    with Image.open(target/'startrail_candidate.png') as image:w,h=image.size
    rect=[8,8,w-16,h-16];x,y,cw,ch=rect;dest=output/'native-raw-confirmed'
    start=time.perf_counter();export_confirmed(target,data['startrail_preparation'],dest,'native-validation',rect)
    confirm_seconds=time.perf_counter()-start
    with fits.open(target/'startrail_candidate.fits',memmap=True) as a,fits.open(dest/'startrail.fits',memmap=True) as b:
        np.testing.assert_array_equal(b[0].data,a[0].data[:,y:y+ch,x:x+cw])
    np.testing.assert_array_equal(tifffile.imread(dest/'startrail.tiff'),tifffile.imread(target/'startrail_candidate.tiff')[y:y+ch,x:x+cw])
    np.testing.assert_array_equal(np.array(Image.open(dest/'startrail.png')),np.array(Image.open(target/'startrail_candidate.png'))[y:y+ch,x:x+cw])
    assert before==[sha256(p) for p in source]
    report={'frames':len(source),'source':info,'working_size':[w,h],'max_edge':0,'preview_seconds_single':seconds,
        'confirm_crop_seconds_single':confirm_seconds,'process_peak_rss_including_verification_mib':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/(1024**2 if sys.platform=='darwin' else 1024),
        'all_three_formats_exact_integer_crop':True,'source_sha_unchanged':True,'crop_rect':rect}
    (output/'native.json').write_text(json.dumps(report,indent=2),encoding='utf8')
    print(json.dumps({k:v for k,v in report.items() if k!='source'}),flush=True)


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',required=True,type=Path)
    p.add_argument('--worker',choices=['previous','current']);p.add_argument('--case',choices=['raw','video','24mp'],default='raw')
    p.add_argument('--workflow',action='store_true');p.add_argument('--real',action='store_true')
    p.add_argument('--native',action='store_true',help='validate the full 50-DNG native-size preview and integer crop')
    args=p.parse_args();args.output.mkdir(parents=True,exist_ok=True)
    if args.worker:return worker(args)
    if args.native:return native(args.output)
    if args.real:return real(args.output)
    if not args.workflow:controlled(args.output)
    rows=[]
    for case in (['raw','video'] if args.workflow else ['24mp']):
        for version in ['previous','current']:
            cmd=[sys.executable,__file__,'--output',str(args.output),'--worker',version,'--case',case]
            if args.workflow:cmd.append('--workflow')
            row=json.loads(subprocess.check_output(cmd,text=True,cwd=ROOT));rows.append(row);print(json.dumps({k:v for k,v in row.items() if k!='source'}),flush=True)
    (args.output/('workflow-performance.json' if args.workflow else 'core-performance.json')).write_text(json.dumps(rows,indent=2),encoding='utf8')


if __name__=='__main__':main()
