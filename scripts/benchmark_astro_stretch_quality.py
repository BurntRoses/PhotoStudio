#!/usr/bin/env python3
"""Monotonicity, actual Astropy reference, licensed photos and resource runs."""
import argparse,json,resource,subprocess,sys,time
from pathlib import Path
import cv2
import numpy as np
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'apps/engine'))
BASELINE='7d8df5098f35328e0443063f5aeabed4f283b20f'


def previous():
    code=subprocess.check_output(['git','show',BASELINE+':apps/engine/photorecipelab/tonal_quality.py'],text=True,cwd=ROOT)
    scope={'__name__':'photorecipelab._previous_tonal','__package__':'photorecipelab'}
    exec(compile(code,'previous_tonal.py','exec'),scope);return scope['astro_asinh_linear']


def source(pack_id):
    from photorecipelab.sample_packs import entry,folder,installed
    from photorecipelab.model_manager import sha256
    pack=entry(pack_id);assert installed(pack);f=pack['files'][0];path=folder(pack)/f['name'];assert sha256(path)==f['sha256']
    return path,{k:pack[k] for k in ['id','author','source','license']}|{'filename':f['name'],'sha256':f['sha256']}


def controls(output):
    import astropy
    from astropy.visualization import AsinhStretch
    from photorecipelab.astro_stretch_quality import stretch_linear,tone_curve
    old=previous();x=np.linspace(0,1,65536,dtype=np.float32);rgb=np.repeat(x[None,:,None],3,axis=2);rows=[]
    for strength in [1,8,20,40]:
        for black in [0,.1,.2]:
            for protect in [0,.7,1]:
                record={'strength':strength,'black':black,'protect':protect}
                for label,fn in [('previous',old),('current',stretch_linear)]:
                    y=fn(rgb,strength=strength,black_point=black,highlight_protect=protect)[0][0,:,0]
                    record[label]={'negative_steps':int(np.count_nonzero(np.diff(y)<0)),
                        'maximum_forward_drop':float(np.max(np.maximum.accumulate(y)-y))}
                rows.append(record)
    reference=[]
    for strength in [1,8,20,40]:
        expected=AsinhStretch(a=1/strength)(x.astype(np.float64));actual=tone_curve(x,strength,0,0)[0]
        reference.append({'strength':strength,'max_abs_error':float(np.max(np.abs(actual-expected)))})
    record={'baseline':BASELINE,'gray_samples':65536,'cases':rows,'astropy_version':astropy.__version__,
        'astropy_asinh_unprotected_reference':reference,'scope':'monotone scalar/gray mapping and analytic reference, not a universal photographic appearance score'}
    (output/'controlled.json').write_text(json.dumps(record,indent=2),encoding='utf8')
    print(json.dumps({'cases':len(rows),'previous_reversing_cases':sum(r['previous']['negative_steps']>0 for r in rows),
        'current_reversing_cases':sum(r['current']['negative_steps']>0 for r in rows),'reference':reference}),flush=True)


def photos(output):
    from photorecipelab.editing import read_working,linear_to_srgb
    from photorecipelab.astro_stretch_quality import stretch_linear
    from photorecipelab.image_io import imwrite
    records=[]
    for pack in ['m42-calibration','mobile-orion']:
        path,info=source(pack);rgb,metadata=read_working(path,1600);tiles=[]
        for label,fn in [('previous',previous()),('current',stretch_linear)]:
            out,_,report=fn(rgb,strength=40,highlight_protect=1,normalization='percentile')
            display=np.uint8(np.clip(linear_to_srgb(out)[...,::-1]*255+.5,0,255))
            imwrite(output/(pack+'-'+label+'.png'),display)
            scale=min(1,640/max(display.shape[:2]));tile=cv2.resize(display,(round(display.shape[1]*scale),round(display.shape[0]*scale)))
            tile=cv2.copyMakeBorder(tile,26,0,0,0,cv2.BORDER_CONSTANT);cv2.putText(tile,label,(5,18),cv2.FONT_HERSHEY_SIMPLEX,.45,(255,255,255),1);tiles.append(tile)
            records.append({'source':info,'source_interpretation':metadata,'version':label,
                'rescaled_fraction':report['clipping_rescale_fraction'],'mean_luma':report['output_mean_luminance']})
        imwrite(output/(pack+'-comparison.jpg'),np.hstack(tiles))
    (output/'photos.json').write_text(json.dumps(records,indent=2),encoding='utf8')


def worker(args):
    from photorecipelab.astro_stretch_quality import stretch_linear
    from photorecipelab.editing import read_working
    from photorecipelab.performance import apply_performance_mode
    apply_performance_mode('balanced')
    if args.case=='24mp':
        tile=np.random.default_rng(20261107).uniform(0,.2,(400,600,3)).astype(np.float32);image=np.tile(tile,(10,10,1))
    else:image,_=read_working(source('m42-calibration')[0],1600)
    fn=previous() if args.worker=='previous' else stretch_linear;start=time.perf_counter()
    result=fn(image,strength=40,highlight_protect=1,normalization=args.normalization);seconds=time.perf_counter()-start
    record={'method':args.worker,'case':args.case,'normalization':args.normalization,'seconds':seconds,
        'peak_process_rss_mib':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/(2**20 if sys.platform=='darwin' else 1024),
        'scope':'core only, generated tiled24MP is not real photography; process RSS includes source/output and history'}
    (args.output/'measurement.json').write_text(json.dumps(record,indent=2),encoding='utf8');print(json.dumps(record),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',type=Path,required=True);p.add_argument('--worker',choices=['previous','current'])
    p.add_argument('--case',choices=['24mp','m42'],default='24mp');p.add_argument('--normalization',choices=['off','percentile'],default='off')
    p.add_argument('--resources',action='store_true');args=p.parse_args();args.output.mkdir(parents=True,exist_ok=True)
    if args.worker:worker(args)
    elif args.resources:
        records=[]
        for case in ['24mp','m42']:
            for norm in ['off','percentile']:
                for version in ['previous','current']:
                    for repeat in range(3):
                        dest=args.output/f'{case}-{norm}-{version}-{repeat}'
                        subprocess.run([sys.executable,__file__,'--output',str(dest),'--worker',version,'--case',case,'--normalization',norm],check=True)
                        records.append(json.loads((dest/'measurement.json').read_text(encoding='utf8')))
        (args.output/'performance.json').write_text(json.dumps(records,indent=2),encoding='utf8')
    else:controls(args.output);photos(args.output)
