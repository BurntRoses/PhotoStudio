"""Review temporal evidence and export precisely the accepted background PNG."""
import json
import shutil

import cv2
import numpy as np

from .model_manager import sha256
from .task_control import checkpoint

FILES={'background_candidate.png','background_reference.png','background_preview.jpg',
       'background_occupancy.png','background_confidence.png','background_support.tiff','background_report.json'}


def save_preview(folder,reference,candidate,occupancy,support,frames,*,review,with_coverage=False):
    from .operations import _write
    _write(folder/'background_reference.png',reference)
    scale=min(1,640/max(reference.shape[:2]))
    size=(max(1,round(reference.shape[1]*scale)),max(1,round(reference.shape[0]*scale)))
    # Reduce diagnostic planes before colour conversion; 24MP float support
    # and RGB heat maps must not be expanded solely for a 640px contact sheet.
    small_support=cv2.resize(support,size,interpolation=cv2.INTER_AREA)
    heat=np.uint8(np.clip(np.nan_to_num(small_support,nan=0)/max(1,frames)*255+.5,0,255))
    tiles=[]
    for label,img in [('Middle input / comparison only',reference),('Background candidate / inspect PNG at 100%',candidate),
                      ('Temporal disagreement / not semantic mask',occupancy),
                      ('Kish effective observations / median undefined',heat)]:
        checkpoint('保存背景候选与贡献检查图')
        tile=cv2.resize(img,size,interpolation=cv2.INTER_AREA)
        if img is occupancy:tile=cv2.cvtColor(tile,cv2.COLOR_GRAY2BGR)
        if img is heat:tile=cv2.applyColorMap(tile,cv2.COLORMAP_VIRIDIS)
        tile=cv2.copyMakeBorder(tile,26,0,0,0,cv2.BORDER_CONSTANT)
        cv2.putText(tile,label,(5,18),cv2.FONT_HERSHEY_SIMPLEX,.4,(255,255,255),1,cv2.LINE_AA)
        tiles.append(tile)
    _write(folder/'background_preview.jpg',np.vstack([np.hstack(tiles[:2]),np.hstack(tiles[2:])]))
    names=FILES|{'background_coverage.tiff'} if with_coverage else FILES
    return {'version':2 if with_coverage else 1,'hashes':{name:sha256(folder/name) for name in sorted(names)}} if review else None


def reviewed_candidate(folder,receipt):
    version=receipt.get('version')
    names=FILES|{'background_coverage.tiff'} if version==2 else FILES
    if version not in {1,2} or set(receipt.get('hashes',{}))!=names:
        raise ValueError('背景预览记录无效，请重新预览')
    for name in sorted(names):
        checkpoint('核对背景候选与检查文件')
        if sha256(folder/name)!=receipt['hashes'][name]:
            raise ValueError('背景候选或检查文件已改变，请重新预览')


def export_confirmed(folder,receipt,dest,source_job):
    reviewed_candidate(folder,receipt)
    checkpoint('导出已确认背景')
    dest.mkdir(parents=True,exist_ok=True)
    shutil.copyfile(folder/'background_candidate.png',dest/'result.png')
    outputs=['result.png','background_report.json']
    if receipt['version']==2:
        shutil.copyfile(folder/'background_coverage.tiff',dest/'background_coverage.tiff')
        outputs.append('background_coverage.tiff')
    report=json.loads((folder/'background_report.json').read_text(encoding='utf8'))
    report.update(phase='confirmed',source_job=source_job,source_receipt=receipt,
        original_sources_decoded_again=False,geometry_recomputed=False,background_recomputed=False,
        candidate_sha256=receipt['hashes']['background_candidate.png'])
    (dest/'background_report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    return {'method':'median','outputs':outputs,'background_confirmation':report,
            'detail':'导出已检查的相同背景PNG；未重新解码、几何或背景估计'}
