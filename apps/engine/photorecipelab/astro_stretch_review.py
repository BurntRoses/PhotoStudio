"""Freeze display stretch/linear input and export the inspected exact files."""
import json
import shutil
import cv2
import numpy as np
from .model_manager import sha256
from .task_control import checkpoint

REQUIRED={'astro_candidate.png','astro_gain_map.png','astro_stretch_report.json','astro_reference.png','astro_comparison.jpg','astro_curve.png'}
OPTIONAL={'astro_candidate.tiff','astro_stretch_input.fits','astro_stretch_background_samples.png','astro_denoised.fits','astro_background_corrected.fits'}


def finish(folder,data,reference,*,stage,linear):
    if stage=='render':return data
    from .operations import _write
    from .editing import linear_to_srgb
    names=data['outputs'];(folder/'astro_stretch.png').replace(folder/'astro_candidate.png')
    names[names.index('astro_stretch.png')]='astro_candidate.png'
    if 'astro_stretch.tiff' in names:
        (folder/'astro_stretch.tiff').replace(folder/'astro_candidate.tiff');names[names.index('astro_stretch.tiff')]='astro_candidate.tiff'
    h,w=reference.shape[:2];scale=min(1,640/max(h,w));size=(max(1,round(w*scale)),max(1,round(h*scale)))
    ref=cv2.resize(reference,size,interpolation=cv2.INTER_AREA)
    if linear:ref=np.uint8(np.clip(linear_to_srgb(ref)[...,::-1]*255+.5,0,255))
    _write(folder/'astro_reference.png',ref)
    from .image_io import imread
    candidate=imread(folder/'astro_candidate.png');candidate=cv2.resize(candidate,size,interpolation=cv2.INTER_AREA)
    report=json.loads((folder/'astro_stretch_report.json').read_text(encoding='utf8'));curve=report['curve']
    graph=np.full((280,520,3),24,np.uint8)
    for colour,values in [((100,100,100),curve['input_luminance']),((80,220,120),curve['mapped_before_gamut'])]:
        points=np.int32([[round(15+v*490),round(265-np.clip(t,0,1)*250)] for v,t in zip(curve['input_luminance'],values)])
        cv2.polylines(graph,[points],False,colour,1,cv2.LINE_AA)
    _write(folder/'astro_curve.png',graph);tiles=[]
    for label,pixels in [('Input before stretch / reduced preview',ref),('Candidate / inspect original size PNG/TIFF',candidate),
        ('Tone curve before RGB gamut / gray=identity',cv2.resize(graph,size)),
        ('Actual total common gain / 128=1x',cv2.resize(imread(folder/'astro_gain_map.png'),size))]:
        tile=cv2.copyMakeBorder(pixels,26,0,0,0,cv2.BORDER_CONSTANT)
        cv2.putText(tile,label,(5,18),cv2.FONT_HERSHEY_SIMPLEX,.42,(255,255,255),1,cv2.LINE_AA);tiles.append(tile)
    _write(folder/'astro_comparison.jpg',np.vstack([np.hstack(tiles[:2]),np.hstack(tiles[2:])]))
    names+=['astro_reference.png','astro_comparison.jpg','astro_curve.png']
    report.update(stage='preview',reference_semantics='reduced pre-stretch working input, after selected background/denoise; same display transfer',
        candidate_files=[n for n in names if n.startswith('astro_candidate')])
    (folder/'astro_stretch_report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    data['astro_stretch_preparation']={'version':1,'hashes':{name:sha256(folder/name) for name in sorted(names)}}
    data['detail']='检查原尺寸拉伸、曲线与实际共同增益后确认相同文件；线性预览另保留拉伸前FITS供重新调整'
    return data


def reviewed(folder,receipt):
    names=set(receipt.get('hashes',{}))
    if receipt.get('version')!=1 or not REQUIRED<=names or not names<=REQUIRED|OPTIONAL:raise ValueError('天文拉伸检查记录无效，请重新预览')
    for name in sorted(names):
        checkpoint('核对天文拉伸候选与检查文件')
        if sha256(folder/name)!=receipt['hashes'][name]:raise ValueError('天文拉伸候选或检查文件已改变，请重新预览')


def export_confirmed(folder,receipt,dest,source_job):
    reviewed(folder,receipt);dest.mkdir(parents=True,exist_ok=True);outputs=[]
    for name in sorted(receipt['hashes']):
        if name=='astro_stretch_report.json':continue
        checkpoint('复制已确认天文拉伸像素')
        target=name.replace('astro_candidate.','astro_stretch.')
        shutil.copyfile(folder/name,dest/target);outputs.append(target)
    report=json.loads((folder/'astro_stretch_report.json').read_text(encoding='utf8'))
    report.update(stage='confirmed',source_job=source_job,source_receipt=receipt,
        original_sources_decoded_again=False,background_recomputed=False,denoise_recomputed=False,stretch_recomputed=False,
        candidate_bytes_identical=True,candidate_files=[n for n in outputs if n in {'astro_stretch.png','astro_stretch.tiff'}])
    (dest/'astro_stretch_report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8');outputs.append('astro_stretch_report.json')
    return {'method':'astro_stretch','outputs':outputs,'astro_stretch_confirmation':report,
        'detail':'导出已检查的相同PNG/TIFF及线性检查输入；不重新解码、背景、降噪或拉伸'}
