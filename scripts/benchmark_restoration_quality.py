#!/usr/bin/env python3
"""Licensed photographs, controlled degradation, mature references and resources.

scikit-image is an optional independent benchmark dependency, never an engine
runtime dependency. Output photographs/full logs belong outside the repository.
"""
from __future__ import annotations
import argparse
import json
import math
from pathlib import Path
import platform
import resource
import subprocess
import sys
import time

import cv2
import numpy as np

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'apps/engine'))
BASELINE='5a2b5c5874304cfd5c66bcc27337e81b3e295d89'
SEED=20261106


def legacy():
    source=subprocess.check_output(['git','show',BASELINE+':apps/engine/photorecipelab/restoration_quality.py'],cwd=ROOT,text=True)
    namespace={'__name__':'photorecipelab._restoration_baseline','__package__':'photorecipelab'}
    exec(compile(source,'fixed-baseline-restoration.py','exec'),namespace)
    return namespace['restore_luma']


def psnr(image,truth,inset=32):
    error=image[inset:-inset,inset:-inset].astype(np.float64)-truth[inset:-inset,inset:-inset]
    return float(10*np.log10(255**2/max(float(np.mean(error*error)),1e-10)))


def exposure_psf(length,angle):
    """Independent 4096 midpoint integration, bilinear impulse deposition."""
    size=2*math.ceil(length/2)+3;mid=size//2
    t=((np.arange(4096)+.5)/4096-.5)*(length-1)
    x=t*np.cos(np.deg2rad(angle))+mid;y=t*np.sin(np.deg2rad(angle))+mid
    xi=np.floor(x).astype(int);yi=np.floor(y).astype(int);fx=x-xi;fy=y-yi
    out=np.zeros((size,size),np.float64)
    for dx,dy,v in [(0,0,(1-fx)*(1-fy)),(1,0,fx*(1-fy)),(0,1,(1-fx)*fy),(1,1,fx*fy)]:
        np.add.at(out,(yi+dy,xi+dx),v/4096)
    return np.float32(out/out.sum())


def source(pack_id,name=None):
    from photorecipelab.sample_packs import entry,folder,installed
    from photorecipelab.operations import read_image
    from photorecipelab.model_manager import sha256
    pack=entry(pack_id);assert installed(pack)
    record=next((f for f in pack['files'] if f['name']==name),pack['files'][0])
    path=folder(pack)/record['name'];assert sha256(path)==record['sha256']
    image=read_image(path,1600)
    info={k:pack[k] for k in ['id','version','source','author','license']}
    info.update(file=path.name,sha256=record['sha256'],decode='engine 8-bit display decode; max_edge=1600',
                original_size=list(image.shape[1::-1]))
    return image,info


def add_luma(image,candidate):
    gray=cv2.cvtColor(image,cv2.COLOR_BGR2GRAY).astype(np.float32)/255
    code=np.rint((candidate-gray)*255).astype(np.int32)
    code=np.minimum(np.maximum(code,-image.min(axis=2).astype(np.int32)),255-image.max(axis=2).astype(np.int32))
    return np.uint8(image.astype(np.int32)+code[:,:,None])


def external(image,mode,length=7,angle=15,balance=.0015,identity=False):
    from skimage.filters import unsharp_mask
    from skimage.restoration import wiener
    from photorecipelab.restoration_quality import motion_psf
    gray=cv2.cvtColor(image,cv2.COLOR_BGR2GRAY).astype(np.float32)/255
    if mode=='conservative':candidate=unsharp_mask(gray,radius=1.05,amount=.65*.72,preserve_range=True)
    else:
        # Same extended boundary as current solver; external implementation owns
        # the actual inversion. Native scalar Wiener and Laplacian both tested.
        psf=motion_psf(length,angle);h,w=gray.shape;pad=max(32,4*max(psf.shape))
        height=cv2.getOptimalDFTSize(h+2*pad);width=cv2.getOptimalDFTSize(w+2*pad)
        top=(height-h)//2;left=(width-w)//2
        ext=cv2.copyMakeBorder(gray,top,height-h-top,left,width-w-left,cv2.BORDER_REFLECT_101)
        ramp=.5-.5*np.cos(np.pi*np.arange(32)/32);mean=float(np.mean(gray,dtype=np.float64))
        for i,weight in enumerate(ramp):
            ext[i]=mean+weight*(ext[i]-mean);ext[-i-1]=mean+weight*(ext[-i-1]-mean)
            ext[:,i]=mean+weight*(ext[:,i]-mean);ext[:,-i-1]=mean+weight*(ext[:,-i-1]-mean)
        candidate=wiener(ext,psf,balance,reg=np.ones((1,1),np.float32) if identity else None,clip=False)
        if identity:candidate*=1+balance
        candidate=candidate[top:top+h,left:left+w]
    return add_luma(image,candidate)


def controlled(dest):
    import skimage,scipy
    from photorecipelab.restoration_quality import restore_luma
    old=legacy();rows=[];sources=[]
    for pack,name in [('lily-focus','lily-0008.jpg'),('empa-museum',None)]:
        image,info=source(pack,name);h,w=image.shape[:2]
        # Native pixels in the decoded 1600px working view, not an upsample.
        x=max(0,w//2-320);y=max(0,h//2-240);truth=image[y:y+480,x:x+640].copy()
        info['crop_xywh']=[x,y,truth.shape[1],truth.shape[0]];sources.append(info)
        folder=dest/pack;folder.mkdir(parents=True,exist_ok=True);cv2.imwrite(str(folder/'truth.png'),truth)
        configurations=[('conservative',0,0,n) for n in [0,2,6]]
        configurations += [('motion',l,a,n) for l,a in [(2,0),(7,15),(12.5,33),(25,-33)] for n in [0,2,6]]
        for mode,length,angle,noise in configurations:
            rng=np.random.default_rng(SEED)
            blur=cv2.GaussianBlur(truth,(0,0),1.05) if mode=='conservative' else cv2.filter2D(truth,-1,exposure_psf(length,angle),borderType=cv2.BORDER_REFLECT_101)
            degraded=np.uint8(np.clip(blur.astype(np.float32)+rng.normal(0,noise,blur.shape)+.5,0,255))
            options={'mode':mode,**({'length':length,'angle':angle} if mode=='motion' else {})}
            outputs={'old':old(degraded,**options)[0],'current':restore_luma(degraded,**options)[0]}
            row={'source':pack,'mode':mode,'length':length,'angle':angle,'noise_sigma_rgb_codes':noise,
                 'input_psnr_db':psnr(degraded,truth),'psnr_db':{k:psnr(v,truth) for k,v in outputs.items()}}
            if mode=='conservative':outputs['skimage_unsharp']=external(degraded,mode);row['psnr_db']['skimage_unsharp']=psnr(outputs['skimage_unsharp'],truth)
            else:
                for identity in [False,True]:
                    key='skimage_wiener_identity' if identity else 'skimage_wiener_laplacian'
                    candidates=[]
                    for balance in [.0001,.0015,.01,.1]:
                        im=external(degraded,mode,length,angle,balance,identity)
                        candidates.append((psnr(im,truth),balance,im))
                    score,balance,im=max(candidates,key=lambda c:c[0]);outputs[key]=im
                    row['psnr_db'][key+'_oracle4']=score;row[key+'_oracle_balance']=balance
                if length==7:
                    wrong=restore_luma(degraded,mode='motion',length=length,angle=angle+20)[0]
                    row['wrong_angle_plus20_psnr_db']=psnr(wrong,truth)
            prefix=f'{mode}-{length}-{angle}-n{noise}'
            cv2.imwrite(str(folder/(prefix+'-input.png')),degraded)
            for key,im in outputs.items():cv2.imwrite(str(folder/(prefix+'-'+key+'.png')),im)
            rows.append(row);print(json.dumps(row),flush=True)
    # Fixed independent-RGB Gaussian flat field, without any deconvolution truth.
    flats=[]
    for noise in [3,6,12,20]:
        truth=np.full((256,384,3),100,np.uint8);rng=np.random.default_rng(SEED)
        image=np.uint8(np.clip(truth.astype(np.float32)+rng.normal(0,noise,truth.shape),0,255))
        mse=lambda a:float(np.mean((a.astype(np.float64)-truth)**2))
        flats.append({'sigma':noise,'input_mse':mse(image),'old_mse':mse(old(image)[0]),
                      'current_mse':mse(restore_luma(image)[0]),'skimage_unsharp_mse':mse(external(image,'conservative'))})
    report={'seed':SEED,'baseline':BASELINE,'sources':sources,'cases':rows,'flat_noise':flats,
        'scope':'reference photographs degraded in 8-bit display domain; independent PSF integration; PSNR inset32; not real camera shake ground truth',
        'reference_scope':'external full restoration; four balances selected using clean truth (oracle), current uses defaults; common gamut-safe integer RGB offset',
        'versions':{'skimage':skimage.__version__,'scipy':scipy.__version__,'numpy':np.__version__,'opencv':cv2.__version__}}
    (dest/'controlled.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')


def realblur(dest):
    """Three preselected real test pairs; a single input-derived scoring warp.

    This is a fixed-pose comparison, not the dataset's per-output official
    alignment protocol. Reference geometry/brightness never changes per method.
    """
    import hashlib
    import zipfile
    from photorecipelab.sample_archive import RemoteZip
    from photorecipelab.sample_packs import entry
    from photorecipelab.restoration_quality import restore_luma
    pairs=[('0001/000022',
        '336e2a64a1a911244264a437bae13c39dbdbbdbe83334c7f65fee9d8cd4d55fa',
        'cc807d189996a9173b2017d1939c4e4a9ee6a3b3aedfdcb45bd183ed1255fd72'),
        ('0019/003082',
        'd704d54b216ec08686d4bb870b785f6d2e7c6a97aaaad89326f17ef2c5bc33e7',
        'bf9187a0edeb8c90bf7895ce0bde0c8d0af6508252d7a9c346e0acb187f12393'),
        ('0017/000462',
        '612a77a5196c925485456acb24d4270dcddec8ae6b7058e50f96b014b78116e3',
        '7665c5833c8944cbc7ab60ff2d7a5794641dcf61293f10d1686173f2a2e2075a')]
    root=dest/'rsblur-reference';root.mkdir(parents=True,exist_ok=True)
    files=[]
    for case,*hashes in pairs:
        for kind,checksum in zip(['sharp','blur'],hashes):
            member='RSBlur/'+case+('/gt/gt_sharp.png' if kind=='sharp' else '/real_blur/real_blur.png')
            path=root/(case.replace('/','-')+'-'+kind+'.png')
            files.append((member,path,checksum))
    missing=[r for r in files if not r[1].is_file() or hashlib.sha256(r[1].read_bytes()).hexdigest()!=r[2]]
    if missing:
        archive=entry('rsblur-camera-shake')['source_archive']
        with RemoteZip(archive['url'],archive['bytes'],dest/'rsblur-ranges') as stream,zipfile.ZipFile(stream) as z:
            for member,path,checksum in missing:
                data=z.read(member)
                if hashlib.sha256(data).hexdigest()!=checksum:raise ValueError('RSBlur reference hash mismatch')
                path.write_bytes(data)
    old=legacy();rows=[]
    for case,*hashes in pairs:
        prefix=case.replace('/','-');truth=cv2.imread(str(root/(prefix+'-sharp.png')))
        image=cv2.imread(str(root/(prefix+'-blur.png')));h,w=image.shape[:2]
        assert image.shape==truth.shape
        # Fit once to unprocessed input, then freeze pose/gain for all outputs.
        target=truth.astype(np.float32)/255;input_float=image.astype(np.float32)/255
        gain=float(np.sum(target.astype(np.float64)*input_float)/np.sum(input_float.astype(np.float64)**2))
        scale=min(1,960/max(h,w));size=(round(w*scale),round(h*scale))
        warp=np.eye(3,dtype=np.float32)
        corr,warp=cv2.findTransformECC(cv2.resize(cv2.cvtColor(target,cv2.COLOR_BGR2GRAY),size),
            cv2.resize(cv2.cvtColor(input_float,cv2.COLOR_BGR2GRAY),size),warp,cv2.MOTION_HOMOGRAPHY,
            (cv2.TERM_CRITERIA_EPS|cv2.TERM_CRITERIA_COUNT,100,1e-6),None,5)
        warp[:2,2]/=scale;warp[2,:2]*=scale
        mask=cv2.warpPerspective(np.ones((h,w),np.uint8),warp,(w,h),flags=cv2.INTER_NEAREST|cv2.WARP_INVERSE_MAP)
        mask=cv2.erode(mask,np.ones((7,7),np.uint8));mask[:32]=0;mask[-32:]=0;mask[:,:32]=0;mask[:,-32:]=0
        outputs={'input':image}
        for mode in ['conservative','motion']:
            opts={'mode':mode,'length':7,'angle':15}
            outputs['old_'+mode]=old(image,**opts)[0]
            outputs['current_'+mode]=restore_luma(image,**opts)[0]
        row={'case':case,'size':[w,h],'source_sha256_sharp_blur':hashes,'fixed_input_gain':gain,
             'fixed_scoring_homography':warp.tolist(),'input_alignment_correlation':corr,'psnr_db':{}}
        for method,im in outputs.items():
            aligned=cv2.warpPerspective(im.astype(np.float32)/255*gain,warp,(w,h),
                flags=cv2.INTER_CUBIC|cv2.WARP_INVERSE_MAP,borderMode=cv2.BORDER_CONSTANT)
            error=(np.clip(aligned,0,1)-target)[mask>0]
            row['psnr_db'][method]=float(10*np.log10(1/max(float(np.mean(error.astype(np.float64)**2)),1e-10)))
            cv2.imwrite(str(root/(prefix+'-'+method+'.png')),im)
        rows.append(row);print(json.dumps(row),flush=True)
    report={'source':entry('rsblur-camera-shake')['source'],'license':'CC-BY-4.0','cases':rows,
        'selection':'first test-list pair in first three distinct listed scenes; fixed before processing',
        'scope':'native real blurred/short-exposure reference pairs; fixed input-derived homography+scalar gain; common eroded mask and inset32; NOT official RSBlur leaderboard protocol',
        'motion_parameters':'uniform length7 angle15 for both versions, not known real capture trajectory; cannot infer faithful recovery from execution'}
    (dest/'realblur.json').write_text(json.dumps(report,indent=2),encoding='utf8')


def worker(args):
    from photorecipelab.performance import apply_performance_mode
    from photorecipelab.restoration_quality import restore_luma
    apply_performance_mode('balanced')
    if args.case=='24mp':
        rng=np.random.default_rng(SEED);tile=np.uint8(np.clip(cv2.GaussianBlur(rng.uniform(25,230,(500,600)).astype(np.float32),(0,0),1),0,255))
        image=cv2.merge([np.tile(tile,(8,10))]*3)
    else:image,_=source('lunar-c8-burst','lunar-0001.png')
    fn=legacy() if args.worker=='old' else restore_luma
    start=time.perf_counter();output,_,report=fn(image,mode=args.mode,length=7,angle=15);seconds=time.perf_counter()-start
    rss=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/(1024**2 if sys.platform=='darwin' else 1024)
    print(json.dumps({'case':args.case,'mode':args.mode,'method':args.worker,'seconds':seconds,'peak_rss_mib':rss,
                      'shape':list(output.shape),'report':report}))


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',type=Path,required=True)
    p.add_argument('--worker',choices=['old','current']);p.add_argument('--case',choices=['24mp','lunar'],default='lunar')
    p.add_argument('--realblur',action='store_true',help='fetch three pinned real reference pairs and compare')
    p.add_argument('--mode',choices=['conservative','motion'],default='conservative');p.add_argument('--performance-only',action='store_true')
    a=p.parse_args();a.output.mkdir(parents=True,exist_ok=True)
    if a.realblur:return realblur(a.output)
    if a.worker:return worker(a)
    if not a.performance_only:controlled(a.output)
    runs=[]
    for case in ['lunar','24mp']:
        for mode in ['conservative','motion']:
            for method in ['old','current']:
                row=json.loads(subprocess.check_output([sys.executable,__file__,'--output',str(a.output),
                    '--case',case,'--mode',mode,'--worker',method],cwd=ROOT,text=True))
                runs.append(row);print(json.dumps({k:v for k,v in row.items() if k!='report'}),flush=True)
    (a.output/'performance.json').write_text(json.dumps({'platform':platform.platform(),'python':platform.python_version(),
        'scope':'isolated single core runs; includes input/generation in process peak RSS; excludes decode/export time; generated24MP is not a camera photo',
        'runs':runs},ensure_ascii=False,indent=2),encoding='utf8')


if __name__=='__main__':main()
