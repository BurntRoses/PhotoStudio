#!/usr/bin/env python3
"""Native COLMAP focal-hint checks and fixed licensed multiview comparisons."""
import argparse,json,os,subprocess,sys,threading,time
from pathlib import Path
import numpy as np
from PIL import Image
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'apps/engine'))
BASELINE='093be11a801dff6326b53a880a717ad937d0f8e7'


def previous_module(name):
    code=subprocess.check_output(['git','show',BASELINE+':apps/engine/photorecipelab/'+name+'.py'],text=True,cwd=ROOT)
    scope={'__name__':'photorecipelab._previous_'+name,'__package__':'photorecipelab'}
    exec(compile(code,'previous_'+name+'.py','exec'),scope);return scope


def sources():
    from photorecipelab.sample_packs import entry,folder,installed
    from photorecipelab.model_manager import sha256
    pack=entry('co3d-apple');assert installed(pack)
    paths=[folder(pack)/f['name'] for f in pack['files']]
    assert [sha256(path) for path in paths]==[f['sha256'] for f in pack['files']]
    return paths,{k:pack[k] for k in ('id','author','source','license','modifications')}


def controlled(output):
    import pycolmap
    from photorecipelab.reconstruction_preparation import camera_metadata,write_working,camera_decision
    from photorecipelab.operations import read_image,colmap_binary
    originals=output/'controlled-originals';originals.mkdir(exist_ok=True)
    records=[];before=[]
    for i,orientation in enumerate([1,6]):
        exif=Image.Exif();exif[271]='Test';exif[272]='Camera';exif[274]=orientation
        exif[0x8769]={37386:25.,41989:50,42033:'must-not-be-copied'}
        path=originals/f'{i}.jpg'
        Image.fromarray(np.random.default_rng(71).integers(0,256,(480,640,3),dtype=np.uint8)).save(path,exif=exif)
        meta=camera_metadata(path);image=read_image(path,320)
        records.append({'camera':meta,'size':[image.shape[1],image.shape[0]]})
    decisions={'previous':previous_module('geometry_quality')['infer_shared_intrinsics'](list(originals.glob('*.jpg')))[0],
               'current':camera_decision(records)[0]}
    results=[]
    for variant in ('previous','png','jpeg'):
        dest=output/('controlled-'+variant);images=dest/'images';images.mkdir(parents=True,exist_ok=True)
        for i,record in enumerate(records):
            image=read_image(originals/f'{i}.jpg',320);suffix='png' if variant=='png' else 'jpg';target=images/f'{i}.{suffix}'
            if variant=='previous':
                from photorecipelab.operations import _write
                _write(target,image)
            else:write_working(target,image,record['camera'])
        database=dest/'database.db'
        with (dest/'features.log').open('w') as log:
            subprocess.run([colmap_binary(),'feature_extractor','--database_path',str(database),'--image_path',str(images),
                '--ImageReader.single_camera','0','--ImageReader.single_camera_per_image','1','--FeatureExtraction.use_gpu','0'],stdout=log,stderr=subprocess.STDOUT,check=True)
        with pycolmap.Database.open(database) as db:
            for image in db.read_all_images():
                camera=db.read_camera(image.camera_id)
                expected=50/43.27*np.hypot(camera.width,camera.height)
                results.append({'variant':variant,'name':image.name,'size':[camera.width,camera.height],
                    'focal_px':float(camera.params[0]),'expected_cipa_diagonal_focal_px':expected,
                    'has_prior':camera.has_prior_focal_length})
    database=output/'controlled-previous/shared-database.db'
    with (output/'controlled-previous/shared-features.log').open('w') as log:
        subprocess.run([colmap_binary(),'feature_extractor','--database_path',str(database),
            '--image_path',str(output/'controlled-previous/images'),'--ImageReader.single_camera','1',
            '--FeatureExtraction.use_gpu','0'],stdout=log,stderr=subprocess.STDOUT,check=True)
    with pycolmap.Database.open(database) as db:previous_shared_count=len(db.read_all_images())
    record={'baseline':BASELINE,'geometry_shared':decisions,'previous_native_shared_imported_images':previous_shared_count,
        'native_COLMAP_database':results,
        'scope':'controlled EXIF metadata and real native feature extraction; not a calibrated camera/pose accuracy benchmark'}
    (output/'controlled.json').write_text(json.dumps(record,indent=2),encoding='utf8');print(json.dumps(record),flush=True)


def worker(args):
    import psutil
    from photorecipelab.operations import run_workflow
    from photorecipelab.performance import apply_performance_mode
    apply_performance_mode('balanced');paths,source=sources();stop=threading.Event();peak=[0]
    def monitor():
        process=psutil.Process()
        while not stop.is_set():
            total=0
            for p in [process,*process.children(recursive=True)]:
                try:total+=p.memory_info().rss
                except (psutil.NoSuchProcess,psutil.AccessDenied):pass
            peak[0]=max(peak[0],total);stop.wait(.02)
    thread=threading.Thread(target=monitor);thread.start()
    start=time.perf_counter()
    try:
        if args.worker=='previous':result=previous_module('operations')['run_workflow']('colmap3d',paths,args.output,1600)
        else:result=run_workflow('colmap3d',paths,args.output,1600,parameters={'colmap_input_format':args.worker})
    finally:stop.set();thread.join()
    seconds=time.perf_counter()-start
    report=json.loads((args.output/'reconstruction_report.json').read_text(encoding='utf8'))
    record={'variant':args.worker,'seconds':seconds,'peak_process_tree_rss_mib':peak[0]/2**20,
        'working_bytes':sum(p.stat().st_size for p in (args.output/'colmap/images').iterdir()),'source':source,
        'registered_images':report['registered_images'],'points':report['sparse_points'],
        'median_reprojection_error_px':report['median_reprojection_error_px'],
        'median_track_length':report['median_track_length'],
        'limits':'RSS sampled every20ms, sum of process RSS can double-count shared pages; no ground-truth poses or surface geometry'}
    (args.output/'measurement.json').write_text(json.dumps(record,indent=2),encoding='utf8');print(json.dumps(record),flush=True)


def real(output):
    records=[]
    for variant in ('previous','source','jpeg','png'):
        for repeat in range(3):
            target=output/f'{variant}-{repeat}'
            subprocess.run([sys.executable,__file__,'--output',str(target),'--worker',variant],check=True)
            records.append(json.loads((target/'measurement.json').read_text(encoding='utf8')))
    (output/'performance.json').write_text(json.dumps(records,indent=2),encoding='utf8')


def native_originals(output):
    from photorecipelab.operations import colmap_binary
    from photorecipelab.geometry_quality import select_sparse_model,summarize_colmap_text
    paths,source=sources();target=output/'native-originals';target.mkdir(exist_ok=True)
    database=target/'database.db';sparse=target/'sparse';sparse.mkdir(exist_ok=True)
    commands=[['feature_extractor','--database_path',str(database),'--image_path',str(paths[0].parent),
        '--ImageReader.single_camera_per_image','1','--FeatureExtraction.use_gpu','0'],
        ['exhaustive_matcher','--database_path',str(database),'--FeatureMatching.use_gpu','0'],
        ['mapper','--database_path',str(database),'--image_path',str(paths[0].parent),'--output_path',str(sparse)]]
    with (target/'native.log').open('w') as log:
        for command in commands:subprocess.run([colmap_binary(),*command],stdout=log,stderr=subprocess.STDOUT,check=True)
        model,_=select_sparse_model(list(sparse.iterdir()));text=target/'text';text.mkdir(exist_ok=True)
        subprocess.run([colmap_binary(),'model_converter','--input_path',str(model),'--output_path',str(text),'--output_type','TXT'],stdout=log,stderr=subprocess.STDOUT,check=True)
    record=summarize_colmap_text(text,len(paths));record.update(source=source,input='original read-only JPEGs; no application decoding or re-encoding',
        comparison='same native COLMAP family, no independent physical pose or surface truth')
    (output/'native-originals.json').write_text(json.dumps(record,indent=2),encoding='utf8');print(json.dumps(record),flush=True)


def compare_native(output):
    import pycolmap
    location=output/'final-cpu' if (output/'final-cpu').exists() else output
    results={}
    for variant in ('source','png'):
        current=location/(variant+'-2');report=json.loads((current/'reconstruction_report.json').read_text(encoding='utf8'));records=[]
        with pycolmap.Database.open(output/'native-originals/database.db') as reference,pycolmap.Database.open(current/'colmap/database.db') as database:
            originals={image.name:image for image in reference.read_all_images()}
            for image in database.read_all_images():
                original=originals[report['working_to_original'][image.name]]
                records.append({'working':image.name,'native':original.name,
                    'keypoints_identical':np.array_equal(reference.read_keypoints(original.image_id),database.read_keypoints(image.image_id)),
                    'descriptors_identical':np.array_equal(reference.read_descriptors(original.image_id).data,database.read_descriptors(image.image_id).data)})
        results[variant]={'images':len(records),'identical_keypoint_images':sum(r['keypoints_identical'] for r in records),
            'identical_descriptor_images':sum(r['descriptors_identical'] for r in records),'records':records}
    (output/'native-feature-comparison.json').write_text(json.dumps(results,indent=2),encoding='utf8')
    print(json.dumps({k:{n:v for n,v in value.items() if n!='records'} for k,value in results.items()}),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--worker',choices=['previous','source','png','jpeg']);parser.add_argument('--real',action='store_true')
    parser.add_argument('--native-originals',action='store_true');parser.add_argument('--compare-native',action='store_true');args=parser.parse_args()
    args.output.mkdir(parents=True,exist_ok=True)
    if args.worker:worker(args)
    elif args.compare_native:compare_native(args.output)
    elif args.native_originals:native_originals(args.output)
    elif args.real:real(args.output)
    else:controlled(args.output)
