"""Review dark ranks and actual replacements; export the same accepted PNG."""
import json
import shutil
import cv2
import numpy as np
from .model_manager import sha256
from .task_control import checkpoint

FILES={'dark_candidate.png','dark_reference.png','dark_preview.jpg','dark_source_indices.tiff',
    'dark_frame_index.png','cold_pixel_difference.png','dark_replacement_mask.png','dark_report.json'}


def save_preview(folder,reference,candidate,gap,replaced):
    from .operations import _write
    _write(folder/'dark_reference.png',reference)
    h,w=candidate.shape[:2];scale=min(1,640/max(h,w));size=(max(1,round(w*scale)),max(1,round(h*scale)))
    tiles=[]
    for label,image in [('First working input / comparison only',reference),('Dark candidate / inspect at 100%',candidate),
        ('Second - first rank x5 / not defect proof',gap),('Actual requested rank replacements',replaced)]:
        checkpoint('保存暗值候选与秩检查图')
        tile=cv2.resize(image,size,interpolation=cv2.INTER_AREA)
        if tile.ndim==2:tile=cv2.cvtColor(tile,cv2.COLOR_GRAY2BGR)
        tile=cv2.copyMakeBorder(tile,26,0,0,0,cv2.BORDER_CONSTANT)
        cv2.putText(tile,label,(5,18),cv2.FONT_HERSHEY_SIMPLEX,.4,(255,255,255),1,cv2.LINE_AA);tiles.append(tile)
    _write(folder/'dark_preview.jpg',np.vstack([np.hstack(tiles[:2]),np.hstack(tiles[2:])]))
    return {'version':1,'hashes':{name:sha256(folder/name) for name in sorted(FILES)}}


def reviewed_candidate(folder,receipt):
    if receipt.get('version')!=1 or set(receipt.get('hashes',{}))!=FILES:raise ValueError('暗值候选记录无效，请重新预览')
    for name in sorted(FILES):
        checkpoint('核对暗值候选、来源与检查文件')
        if sha256(folder/name)!=receipt['hashes'][name]:raise ValueError('暗值候选或检查文件已改变，请重新预览')


def export_confirmed(folder,receipt,dest,source_job):
    reviewed_candidate(folder,receipt);checkpoint('导出已确认暗值候选')
    dest.mkdir(parents=True,exist_ok=True);shutil.copyfile(folder/'dark_candidate.png',dest/'result.png')
    shutil.copyfile(folder/'dark_source_indices.tiff',dest/'dark_source_indices.tiff')
    report=json.loads((folder/'dark_report.json').read_text(encoding='utf8'))
    report.update(phase='confirmed',source_job=source_job,source_receipt=receipt,original_sources_decoded_again=False,
        geometry_recomputed=False,dark_rank_recomputed=False,candidate_sha256=receipt['hashes']['dark_candidate.png'])
    (dest/'dark_report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    return {'method':'min','outputs':['result.png','dark_source_indices.tiff','dark_report.json'],
        'dark_confirmation':report,'detail':'导出已检查的相同暗值PNG与精确来源；未重新解码、几何或秩计算'}
