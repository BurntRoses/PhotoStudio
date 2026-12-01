#!/usr/bin/env python3
"""Compare frozen deflicker code with temporal truth and licensed photographs.

The twilight sequence has no exposure ground truth. Photographic exposure tests
apply known gains to an actual source image; they are controlled transformations,
not a claim that the source was captured with those exposure changes.
"""
from __future__ import annotations
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import platform
import sys
import time

import cv2
import numpy as np

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'apps/engine'))


def digest(path):
    with path.open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()


def load_baseline(path):
    spec=importlib.util.spec_from_file_location('photorecipelab._frozen_temporal_math',path)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module.deflicker_curve


def decode(codes):
    x=np.asarray(codes,np.float64)/255
    return np.where(x<=.04045,x/12.92,((x+.055)/1.055)**2.4)


def encode(values):
    x=np.clip(values,0,1)
    return np.uint8(np.clip(np.where(x<=.0031308,x*12.92,1.055*x**(1/2.4)-.055)*255+.5,0,255))


def controlled_curves(methods):
    rows=[];rng=np.random.default_rng(773)
    for count in (9,17,31,61,121):
        for window in (5,7,9):
            t=np.linspace(0,1,count)
            for shape,trend in [('constant',t*0),('linear',-2*t),('sine',.5*np.sin(t*3)),('quadratic',-.4*t-1.2*t*t)]:
                for pattern in ('zero','alternate','spikes','gaussian','uniform'):
                    noise=np.zeros(count)
                    if pattern=='alternate':noise=np.resize([-.24,.24],count)
                    if pattern=='spikes':
                        selected=rng.choice(count,max(1,count//8),replace=False)
                        noise[selected]=rng.choice([-.45,.45],len(selected))
                    if pattern=='gaussian':noise=rng.normal(0,.16,count)
                    if pattern=='uniform':noise=rng.uniform(-.25,.25,count)
                    measured=trend+noise
                    row={'count':count,'window':window,'trend':shape,'noise':pattern,
                        'input_rmse_ev':float(np.sqrt(np.mean(noise**2))),'methods':{}}
                    for name,fn in methods.items():
                        start=time.perf_counter()
                        correction,_=fn(measured,strength=1.,window=window,max_ev=.5)
                        seconds=time.perf_counter()-start
                        residual=measured+correction-trend
                        row['methods'][name]={'rmse_ev':float(np.sqrt(np.mean(residual**2))),
                            'endpoint_rmse_ev':float(np.sqrt(np.mean(residual[[0,-1]]**2))),
                            'maximum_error_ev':float(np.max(np.abs(residual))),'seconds':seconds}
                    rows.append(row)
    summary={}
    for pattern in ('zero','alternate','spikes','gaussian','uniform'):
        chosen=[r for r in rows if r['noise']==pattern]
        differences=np.array([r['methods']['current']['rmse_ev']-r['methods']['baseline']['rmse_ev'] for r in chosen])
        summary[pattern]={'cases':len(chosen),'improved':int((differences < -1e-9).sum()),
            'same':int((abs(differences)<=1e-9).sum()),'regressed':int((differences>1e-9).sum()),
            'mean_rmse_ev':{name:float(np.mean([r['methods'][name]['rmse_ev'] for r in chosen])) for name in methods}}
    return {'seed':773,'cases':rows,'summary':summary}


def missing_metering_curves(methods):
    seed=91118;rng=np.random.default_rng(seed);rows=[]
    for shape in ('linear','quadratic','sin'):
        for pattern in ('none','alternate','sparse','gaussian'):
            for count in (12,16,31,61):
                t=np.linspace(0,1,count)
                truth={'linear':-6+4*t,'quadratic':-6+4*t*t,'sin':-5+.65*np.sin(t*4)}[shape]
                for window in (5,7,9):
                    for variant in range(8):
                        valid=np.ones(count,bool)
                        if variant<3:
                            dropout='ends-and-midpoint'
                            valid[:variant+1]=False;valid[-variant-1:]=False;valid[count//2]=False
                        elif variant<6:
                            dropout='random'
                            valid=rng.uniform(size=count)>.3
                        else:
                            dropout='middle-gap'
                            valid[count//2-variant+4:count//2+variant-4]=False
                        if valid.sum()<4:continue
                        measured=truth.copy()
                        if pattern=='alternate':measured+=np.resize([-.24,.24],count)
                        elif pattern=='sparse':
                            indices=rng.choice(count,max(1,count//8),replace=False)
                            measured[indices]+=rng.choice([-.45,.45],len(indices))
                        elif pattern=='gaussian':measured+=rng.normal(0,.16,count)
                        measured[~valid]=-20.
                        rms={}
                        for name,fn in methods.items():
                            ev,_=fn(measured,window=window,strength=1.,reliable=valid)
                            assert np.all(ev[~valid]==0)
                            rms[name]=float(np.sqrt(np.mean((measured[valid]+ev[valid]-truth[valid])**2)))
                        rows.append({'shape':shape,'pattern':pattern,'frames':count,'window':window,
                            'dropout':dropout,'dropped_indices':np.flatnonzero(~valid).tolist(),
                            'truth_log2':truth.tolist(),'measured_log2':measured.tolist(),
                            'rmse_ev':rms,'delta_rmse_ev':rms['current']-rms['baseline']})
    def summarize(cases):
        difference=np.array([r['delta_rmse_ev'] for r in cases])
        return {'cases':len(cases),'improved':int((difference<-1e-9).sum()),
            'same':int((abs(difference)<=1e-9).sum()),'regressed':int((difference>1e-9).sum()),
            'mean_rmse_ev':{m:float(np.mean([r['rmse_ev'][m] for r in cases])) for m in methods}}
    return {'seed':seed,'summary':summarize(rows),
        'by_curve_and_noise':{f'{shape}/{pattern}':summarize([r for r in rows if
            r['shape']==shape and r['pattern']==pattern])
            for shape in ('linear','quadratic','sin') for pattern in ('none','alternate','sparse','gaussian')},
        'by_dropout':{k:summarize([r for r in rows if r['dropout']==k])
            for k in ('ends-and-midpoint','random','middle-gap')},
        'largest_regressions':sorted(rows,key=lambda r:-r['delta_rmse_ev'])[:5],'cases':rows}


def missing_metering_photographs(methods,dest):
    from photorecipelab.sample_packs import entry,folder,installed
    from photorecipelab.temporal_exposure import measure_luminance,correct_exposure
    pack=entry('hugin-two-photos');assert installed(pack)
    path=folder(pack)/pack['files'][0]['name'];before=digest(path)
    assert before==pack['files'][0]['sha256']
    source=cv2.imread(str(path))[30:410,30:530]
    linear=decode(source)*.7;truth=np.linspace(0,-1.2,41)
    valid=np.ones(41,bool);valid[:4]=False;valid[19:22]=False;valid[-4:]=False
    cases={}
    for pattern,noise in [('smooth',np.zeros(41)),('alternate',np.resize([-.24,.24],41))]:
        frames=[encode(linear*2**v) if ok else np.zeros_like(source)
            for v,ok in zip(truth+noise,valid)]
        meters=[measure_luminance(im) for im in frames]
        assert np.array_equal([m['reliable'] for _,m in meters],valid)
        cases[pattern]={}
        panels=[]
        for name,fn in methods.items():
            ev,_=fn([x for x,_ in meters],strength=1.,window=9,max_ev=.5,reliable=valid)
            errors=[]
            for i in np.flatnonzero(valid):
                corrected=correct_exposure(frames[i],float(ev[i]))
                errors.append(corrected.astype(np.float32)-encode(linear*2**truth[i]))
                if i==4:panels.append(corrected)
            cases[pattern][name]={'encoded_rmse':float(np.sqrt(np.mean(np.square(errors)))),
                'max_abs_ev':float(max(abs(ev))),'correction_ev':ev.tolist()}
        cv2.imwrite(str(dest/f'missing-metering-{pattern}.png'),np.hstack(panels))
    assert digest(path)==before
    return {'pack':pack['id'],'filename':path.name,'license':pack['license'],'file_sha256':before,
        'crop_xywh':[30,30,500,380],'dropped_indices':np.flatnonzero(~valid).tolist(),'cases':cases}


def photographic_exposure(methods,dest):
    from photorecipelab.sample_packs import entry,folder,installed
    from photorecipelab.temporal_exposure import measure_luminance,correct_exposure
    pack=entry('hugin-two-photos');assert installed(pack)
    path=folder(pack)/pack['files'][0]['name'];before=digest(path)
    source=cv2.imread(str(path));scale=min(1,640/max(source.shape[:2]))
    if scale<1:source=cv2.resize(source,None,fx=scale,fy=scale,interpolation=cv2.INTER_AREA)
    linear=decode(source)*.7
    rng=np.random.default_rng(2301);rows=[]
    for pattern in ('none','alternate','spikes','gaussian'):
        trend=np.linspace(0,-1.2,41)
        if pattern=='none':noise=np.zeros(41)
        elif pattern=='alternate':noise=np.resize([-.24,.24],41)
        elif pattern=='spikes':
            noise=np.zeros(41);noise[[0,7,17,31,40]]=[.4,-.35,.4,-.35,.4]
        else:noise=rng.normal(0,.15,41)
        frames=[encode(linear*2**ev) for ev in trend+noise]
        meters=[measure_luminance(image) for image in frames]
        levels=[v for v,_ in meters];reliable=[r['reliable'] for _,r in meters]
        row={'pattern':pattern,'methods':{}}
        previews=[]
        for name,fn in methods.items():
            ev,report=fn(levels,strength=1.,window=9,max_ev=.5,reliable=reliable)
            mse=[];linear_mse=[]
            for index,image in enumerate(frames):
                corrected=correct_exposure(image,float(ev[index]))
                truth=encode(linear*2**trend[index])
                mse.append(float(np.mean((corrected.astype(np.float64)-truth)**2)))
                linear_mse.append(float(np.mean((decode(corrected)-linear*2**trend[index])**2)))
                if index in (0,20,40):
                    small=cv2.resize(corrected,(320,240),interpolation=cv2.INTER_AREA)
                    cv2.putText(small,f'{name} / {index}',(10,22),cv2.FONT_HERSHEY_SIMPLEX,.5,(245,245,245),1,cv2.LINE_AA)
                    previews.append(small)
            encoded_mse=float(np.mean(mse))
            row['methods'][name]={'encoded_mse':encoded_mse,
                'encoded_psnr_db':float(10*np.log10(255**2/encoded_mse)) if encoded_mse else None,
                'encoded_pixels_identical':encoded_mse==0,
                'linear_rgb_rmse':float(np.sqrt(np.mean(linear_mse))),
                'correction_residual_rmse_ev':float(np.sqrt(np.mean((noise+ev)**2))),
                'correction_ev':ev.tolist()}
        cv2.imwrite(str(dest/f'photographic-{pattern}.jpg'),np.vstack([np.hstack(previews[:3]),np.hstack(previews[3:])]))
        rows.append(row)
    assert digest(path)==before
    return {'source':{k:pack[k] for k in ('id','version','author','license','source')},
        'file':path.name,'sha256':before,'working_size':list(source.shape[1::-1]),
        'transform':'independent float64 sRGB decode, 0.7 base gain, known exposure, round once to uint8',
        'cases':rows}


def twilight(methods,dest):
    from photorecipelab.sample_packs import entry,folder,installed
    from photorecipelab.temporal_exposure import measure_luminance,correct_exposure,correction_preview
    from photorecipelab.temporal_quality import render_luminance_graph
    from photorecipelab.operations import read_image
    pack=entry('eso-twilight');assert installed(pack)
    paths=[folder(pack)/file['name'] for file in pack['files']]
    hashes=[digest(path) for path in paths]
    assert hashes==[file['sha256'] for file in pack['files']]
    measurements=[measure_luminance(read_image(path,0)) for path in paths]
    levels=[v for v,_ in measurements];reliable=[r['reliable'] for _,r in measurements]
    rows={}
    for name,fn in methods.items():
        start=time.perf_counter()
        ev,report=fn(levels,strength=.85,window=7,max_ev=.5,reliable=reliable)
        curve_seconds=time.perf_counter()-start;actual=[]
        for index,path in enumerate(paths):
            frame=correct_exposure(read_image(path,0),float(ev[index]))
            value,_=measure_luminance(frame);actual.append(value)
        actual=np.array(actual)
        rows[name]={'curve_seconds':curve_seconds,'actual_luminance_second_difference_median_ev':float(np.median(abs(np.diff(actual,n=2)))),
            'natural_trend_slope_ev_per_frame':float(np.polyfit(np.arange(len(actual)),actual,1)[0]),
            'report':report,'output_actual_luminance_log2':actual.tolist()}
        cv2.imwrite(str(dest/f'twilight-{name}-curve.png'),render_luminance_graph(report))
        indices=sorted({0,len(paths)-1,int(np.argmin(ev)),int(np.argmax(ev))})
        preview=correction_preview(indices,(read_image(paths[i],0) for i in indices),ev,
            region=(.2,.2,.8,.8),colour_space='linear')
        cv2.imwrite(str(dest/f'twilight-{name}-preview.jpg'),preview)
    assert [digest(path) for path in paths]==hashes
    return {'source':{k:pack[k] for k in ('id','version','author','license','source')},
        'frames':len(paths),'source_hashes':hashes,'photometric_truth':False,'methods':rows}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline',required=True,type=Path)
    parser.add_argument('--sample-root',required=True,type=Path)
    parser.add_argument('--output',required=True,type=Path)
    parser.add_argument('--missing-metering-only',action='store_true',
                        help='Compare dropped measurements, preserving gain and metering settings')
    args=parser.parse_args();dest=args.output.resolve();dest.mkdir(parents=True,exist_ok=False)
    os.environ['PRL_SAMPLE_ROOT']=str(args.sample_root.resolve())
    from photorecipelab.temporal_math import deflicker_curve
    from photorecipelab.performance import apply_performance_mode
    apply_performance_mode('balanced')
    methods={'baseline':load_baseline(args.baseline),'current':deflicker_curve}
    report={'environment':{'platform':platform.platform(),'python':platform.python_version(),'opencv':cv2.__version__,'numpy':np.__version__},
        'baseline_sha256':digest(args.baseline),'current_sha256':digest(ROOT/'apps/engine/photorecipelab/temporal_math.py')}
    if args.missing_metering_only:
        report.update(missing_metering=missing_metering_curves(methods),
                      missing_metering_photographs=missing_metering_photographs(methods,dest))
        (dest/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
        print(json.dumps(report['missing_metering']['summary'],ensure_ascii=False,indent=2))
        return
    report.update(controlled=controlled_curves(methods),photographic_exposure=photographic_exposure(methods,dest),
                  twilight=twilight(methods,dest))
    (dest/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps({'controlled':report['controlled']['summary'],
        'photographic_exposure':report['photographic_exposure']['cases'],
        'twilight':{name:{k:v for k,v in data.items() if k!='report' and k!='output_actual_luminance_log2'} for name,data in report['twilight']['methods'].items()}},ensure_ascii=False,indent=2))


if __name__=='__main__':main()
