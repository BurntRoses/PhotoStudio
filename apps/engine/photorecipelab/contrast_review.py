"""Inspect local contrast changes, then export the exact accepted PNG."""
import json
import shutil

import cv2
import numpy as np

from .model_manager import sha256
from .task_control import checkpoint

FILES={'contrast_candidate.png','contrast_reference.png','contrast_preview.jpg','contrast_change.png','contrast_gate.png','contrast_report.json'}


def save_preview(folder,reference,candidate,change,gate,*,review):
    from .operations import _write
    _write(folder/'contrast_reference.png',reference)
    scale=min(1,640/max(reference.shape[:2]))
    size=(max(1,round(reference.shape[1]*scale)),max(1,round(reference.shape[0]*scale)))
    tiles=[]
    for label,img in [('Reference',reference),('Candidate / inspect PNG at 100%',candidate),
                      ('Mean absolute RGB change x4',change),('Processing weight / not confidence',gate)]:
        checkpoint('保存局部对比候选与处理区域')
        tile=cv2.resize(img,size,interpolation=cv2.INTER_AREA)
        if tile.ndim==2:tile=cv2.cvtColor(tile,cv2.COLOR_GRAY2BGR)
        tile=cv2.copyMakeBorder(tile,26,0,0,0,cv2.BORDER_CONSTANT)
        cv2.putText(tile,label,(5,18),cv2.FONT_HERSHEY_SIMPLEX,.42,(255,255,255),1,cv2.LINE_AA)
        tiles.append(tile)
    _write(folder/'contrast_preview.jpg',np.vstack([np.hstack(tiles[:2]),np.hstack(tiles[2:])]))
    return {'version':1,'hashes':{name:sha256(folder/name) for name in sorted(FILES)}} if review else None


def reviewed_candidate(folder,receipt):
    if receipt.get('version')!=1 or set(receipt.get('hashes',{}))!=FILES:
        raise ValueError('对比增强预览记录无效，请重新预览')
    for name in sorted(FILES):
        checkpoint('核对对比增强候选与检查文件')
        if sha256(folder/name)!=receipt['hashes'][name]:
            raise ValueError('对比增强候选或检查文件已改变，请重新预览')


def export_confirmed(folder,receipt,dest,source_job):
    reviewed_candidate(folder,receipt)
    checkpoint('导出已确认对比增强')
    dest.mkdir(parents=True,exist_ok=True)
    shutil.copyfile(folder/'contrast_candidate.png',dest/'local_contrast.png')
    report=json.loads((folder/'contrast_report.json').read_text(encoding='utf8'))
    report.update(phase='confirmed',source_job=source_job,source_receipt=receipt,
        original_sources_decoded_again=False,geometry_recomputed=False,contrast_recomputed=False,
        candidate_sha256=receipt['hashes']['contrast_candidate.png'])
    (dest/'contrast_report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    return {'method':'clahe','outputs':['local_contrast.png','contrast_report.json'],'contrast_confirmation':report,
            'detail':'导出已检查的相同对比增强PNG；未重新解码、几何或对比增强估计'}
