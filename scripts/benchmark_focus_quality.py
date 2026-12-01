#!/usr/bin/env python3
"""Compare Lily fusion with a Git baseline using identical registered pixels.

The ROI is a real pistil from the pinned Lily pack, not all-in-focus ground
truth. Compare the saved crops visually as well as the local texture metrics.
"""
import argparse
import importlib.util
import json
from pathlib import Path
import resource
import subprocess
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'apps'/'engine'))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--sample-root',type=Path)
    parser.add_argument('--baseline-ref',default='24e84c6')
    parser.add_argument('--worker',choices=['before','after'],help=argparse.SUPPRESS)
    args=parser.parse_args();out=args.output.resolve();out.mkdir(parents=True,exist_ok=True)
    import cv2
    import numpy as np
    cv2.setNumThreads(4)
    if args.worker:
        with np.load(out/'registered.npz') as loaded:
            images=[loaded[k] for k in loaded.files]
        if args.worker=='before':
            spec=importlib.util.spec_from_file_location('photorecipelab._baseline_focus',out/'baseline_fusion.py')
            module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
            fusion=module.focus_fusion
        else:
            from photorecipelab.quality_fusion import focus_fusion as fusion
        start=time.perf_counter();result= fusion(images)[0];elapsed=time.perf_counter()-start
        cv2.imwrite(str(out/(args.worker+'.png')),result)
        roi=np.s_[133:166,290:330]
        gray=lambda a:cv2.cvtColor(a,cv2.COLOR_BGR2GRAY).astype(np.float32)
        detail=lambda a:gray(a)-cv2.GaussianBlur(gray(a),(0,0),1)
        reference=detail(images[0])[roi];current=detail(result)[roi]
        rss=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/(1024**2 if sys.platform=='darwin' else 1024)
        report={'elapsed_seconds':elapsed,'peak_rss_mb':rss,
                'pistil_highpass_rms':float(np.sqrt(np.mean(current**2))),
                'pistil_highpass_mae_to_first_aligned_frame':float(np.mean(np.abs(current-reference)))}
        (out/(args.worker+'.json')).write_text(json.dumps(report,indent=2));print(args.worker,report);return
    from photorecipelab.sample_packs import entry, folder
    if args.sample_root:
        import os
        os.environ['PRL_SAMPLE_ROOT']=str(args.sample_root.resolve())
    from photorecipelab.operations import _load_all
    pack=entry('lily-focus');paths=[folder(pack)/f['name'] for f in pack['files']]
    images,geometry=_load_all(paths,1600,'auto',False,True)
    np.savez(out/'registered.npz',*images)
    baseline=subprocess.run(['git','show',args.baseline_ref+':apps/engine/photorecipelab/quality_fusion.py'],cwd=ROOT,
                            check=True,capture_output=True,text=True).stdout
    (out/'baseline_fusion.py').write_text(baseline)
    for version in ('before','after'):
        subprocess.run([sys.executable,str(Path(__file__).resolve()),'--output',str(out),'--worker',version],check=True)
    from PIL import Image, ImageDraw
    comparison=Image.new('RGB',(900,330),'#222');draw=ImageDraw.Draw(comparison)
    for i,(label,image) in enumerate([('First aligned source',images[0]),('Before',cv2.imread(str(out/'before.png'))),('After',cv2.imread(str(out/'after.png')))]):
        crop=Image.fromarray(image[...,::-1]).crop((270,115,360,205)).resize((300,300))
        comparison.paste(crop,(i*300,30));draw.text((i*300+5,6),label,fill='white')
    comparison.save(out/'pistil-comparison.png')
    (out/'provenance.json').write_text(json.dumps({'pack':'lily-focus','baseline_ref':args.baseline_ref,
        'alignment':geometry,'crop_xywh':[270,115,90,90],'metric_roi_xywh':[290,133,40,33],
        'meaning':'Texture and similarity proxies, not ground-truth focus accuracy; inspect originals and crops.'},indent=2))


if __name__=='__main__':main()
