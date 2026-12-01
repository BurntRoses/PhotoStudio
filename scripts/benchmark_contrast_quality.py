#!/usr/bin/env python3
"""Local contrast: controlled noise/colour references and licensed photographs."""
import argparse,json,resource,subprocess,sys,time
from pathlib import Path
import cv2,numpy as np
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'apps/engine'))
BASELINE='dc89847ce0279224469df4b71ed8a607cfd5cfa3'


def legacy():
    code=subprocess.check_output(['git','show',BASELINE+':apps/engine/photorecipelab/tonal_quality.py'],cwd=ROOT,text=True)
    scope={'__package__':'photorecipelab'};exec(compile(code,'old-contrast.py','exec'),scope)
    return scope['enhance_local_contrast']


def controlled(dest):
    from photorecipelab.contrast_quality import enhance_contrast,_LINEAR,_base_stripe
    old=legacy();rng=np.random.default_rng(20261106);rows=[]
    y,x=np.indices((256,384))
    for level in [20,80,150]:
        for noise in [2,6,12]:
            image=np.uint8(np.clip(level+rng.normal(0,noise,(256,384,3))+.5,0,255))
            results={}
            for label,fn in [('old',old),('new',enhance_contrast)]:
                output=fn(image)[0];results[label]={'std_codes':float(output.std()),'mean_codes':float(output.mean()),
                    'std_ratio':float(output.std()/image.std())}
            rows.append({'case':'flat-independent-RGB-noise','level':level,'sigma':noise,'results':results})
    for noise in [0,2,6,12]:
        truth=np.uint8(np.clip(80+8*np.sin(x/4)+6*np.cos(y/5)+.5,0,255))
        clean=np.repeat(truth[:,:,None],3,axis=2)
        noisy=np.uint8(np.clip(clean.astype(float)+rng.normal(0,noise,clean.shape)+.5,0,255))
        record={}
        for label,fn in [('old',old),('new',enhance_contrast)]:
            reference=fn(clean)[0];output=fn(noisy)[0]
            record[label]={'noise_change_rmse':float(np.sqrt(np.mean((output.astype(float)-reference)**2))),
                'output_std':float(output.std())}
        rows.append({'case':'low-contrast-structure','sigma':noise,'results':record,
                     'scope':'change from each methods own noiseless output; not a universal tone-mapping truth'})
    levels=np.tile(np.arange(384,dtype=np.float32)/384,(256,1))
    image=np.uint8(np.clip((levels[:,:,None]*np.float32([.1,.3,.7])+.01)*255+.5,0,255))
    before=_LINEAR[image];chrom=before/before.sum(2,keepdims=True);colour={}
    for label,fn in [('old',old),('new',enhance_contrast)]:
        output=fn(image)[0];after=_LINEAR[output];after/=np.maximum(after.sum(2,keepdims=True),1e-10)
        delta=np.max(abs(after-chrom),2)
        colour[label]={'mean_linear_chromaticity_error':float(delta.mean()),'p99_error':float(np.percentile(delta,99))}
        cv2.imwrite(str(dest/('colour-'+label+'.png')),output)
    rows.append({'case':'fixed-colour-exposure-ramp','results':colour,'scope':'linear RGB normalized ratios; 8-bit quantization remains'})
    (dest/'controlled.json').write_text(json.dumps({'seed':20261106,'cases':rows},indent=2),encoding='utf8')
    guide=np.random.default_rng(20261106).uniform(10,200,(128,176)).astype(np.float32)
    base,_=_base_stripe(guide,5.,8)
    np.savez(dest/'guided-comparison-input.npz',image=guide,base=base)
    for row in rows:print(json.dumps(row),flush=True)


def source(pack_id,name=None):
    from photorecipelab.sample_packs import entry,folder,installed
    from photorecipelab.model_manager import sha256
    from photorecipelab.operations import read_image
    pack=entry(pack_id);assert installed(pack)
    item=next((f for f in pack['files'] if f['name']==name),pack['files'][0]);path=folder(pack)/item['name']
    assert sha256(path)==item['sha256']
    return read_image(path,1600),{k:pack[k] for k in ['id','author','source','license']}|{'file':item['name'],'sha256':item['sha256']}


def photographs(dest):
    from photorecipelab.contrast_quality import enhance_contrast
    old=legacy();rows=[]
    for pack,name in [('hdrplus-tree-burst','payload_N000.dng'),('lily-focus','lily-0008.jpg'),('empa-museum',None)]:
        image,info=source(pack,name);panels=[]
        for label,output in [('Input',image),('Old',old(image)[0]),('New',enhance_contrast(image)[0])]:
            cv2.imwrite(str(dest/(pack+'-'+label.lower()+'.png')),output)
            h,w=image.shape[:2];tile=cv2.resize(output,(640,round(h*640/w)),interpolation=cv2.INTER_AREA)
            tile=cv2.copyMakeBorder(tile,26,0,0,0,cv2.BORDER_CONSTANT);cv2.putText(tile,label,(5,18),cv2.FONT_HERSHEY_SIMPLEX,.45,(255,255,255),1)
            panels.append(tile)
        cv2.imwrite(str(dest/(pack+'-comparison.jpg')),np.hstack(panels));rows.append(info)
    (dest/'photographs.json').write_text(json.dumps(rows,indent=2),encoding='utf8')


def worker(args):
    from photorecipelab.contrast_quality import enhance_contrast
    from photorecipelab.performance import apply_performance_mode
    apply_performance_mode('balanced')
    if args.case=='24mp':
        tile=np.random.default_rng(20261106).integers(20,210,(400,600,3),dtype=np.uint8)
        image=np.tile(tile,(10,10,1))
    else:image,_=source('hdrplus-tree-burst','payload_N000.dng')
    fn=legacy() if args.worker=='old' else enhance_contrast
    start=time.perf_counter();output=fn(image);seconds=time.perf_counter()-start
    print(json.dumps({'case':args.case,'method':args.worker,'seconds':seconds,'size':list(image.shape[1::-1]),
        'process_peak_rss_mib':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/(1024**2 if sys.platform=='darwin' else 1024)}))


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',required=True,type=Path)
    p.add_argument('--worker',choices=['old','new']);p.add_argument('--case',choices=['tree','24mp'],default='tree')
    p.add_argument('--guided-reference',action='store_true',help='compare saved base against separately installed OpenCV contrib')
    args=p.parse_args();args.output.mkdir(parents=True,exist_ok=True)
    if args.guided_reference:
        saved=np.load(args.output/'guided-comparison-input.npz')
        reference=cv2.ximgproc.guidedFilter(saved['image'],saved['image'],8,100)
        difference=np.abs(reference-saved['base'])
        row={'reference':'OpenCV contrib guidedFilter','version':cv2.__version__,'radius':8,'epsilon':100,
            'all_max_Lstar_codes':float(difference.max()),'interior32_max_Lstar_codes':float(difference[32:-32,32:-32].max()),
            'mean_Lstar_codes':float(difference.mean())}
        print(json.dumps(row));(args.output/'guided-reference.json').write_text(json.dumps(row,indent=2),encoding='utf8')
        return
    if args.worker:return worker(args)
    controlled(args.output);photographs(args.output);rows=[]
    for case in ['tree','24mp']:
        for version in ['old','new']:
            row=json.loads(subprocess.check_output([sys.executable,__file__,'--output',str(args.output),
                '--worker',version,'--case',case],cwd=ROOT,text=True));print(json.dumps(row),flush=True);rows.append(row)
    (args.output/'performance.json').write_text(json.dumps(rows,indent=2),encoding='utf8')


if __name__=='__main__':main()
