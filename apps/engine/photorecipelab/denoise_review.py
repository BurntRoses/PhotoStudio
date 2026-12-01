"""Review a burst candidate and export the exact accepted lossless pixels."""
import json
import shutil

import cv2
import numpy as np

from .model_manager import sha256
from .task_control import checkpoint

BASE_FILES={'denoise_candidate.png','denoise_reference.png','denoise_preview.jpg','denoise_report.json'}
REVIEW_FILES=BASE_FILES|{'denoise_support.tiff','rejection_map.png'}
NLM_REVIEW_FILES=BASE_FILES|{'denoise_difference.png'}
MASKED_REVIEW_FILES=REVIEW_FILES|{'denoise_coverage.tiff'}


def save_preview(folder,reference,result,rejection,support):
    from .operations import _write
    _write(folder/'denoise_reference.png',reference)
    scale=min(1,640/max(reference.shape[:2]));w=max(1,round(reference.shape[1]*scale));h=max(1,round(reference.shape[0]*scale))
    # Fixed interpretation: 1 (dark) to >=8 effective observations (bright).
    heat=(cv2.applyColorMap(np.uint8(np.clip((support.astype(np.float32)/256-1)/7*255,0,255)),cv2.COLORMAP_VIRIDIS)
          if support is not None else cv2.absdiff(reference,result))
    tiles=[]
    for name,image in [('Reference',reference),('Candidate',result),
                       ('Downweighted sources / white' if support is not None else 'Change from reference x4',cv2.cvtColor(rejection,cv2.COLOR_GRAY2BGR)),
                       ('Effective observations: 1 to 8+' if support is not None else 'Absolute RGB change (not contributions)',heat)]:
        checkpoint('保存降噪检查预览')
        tile=cv2.resize(image,(w,h),interpolation=cv2.INTER_AREA)
        tile=cv2.copyMakeBorder(tile,26,0,0,0,cv2.BORDER_CONSTANT)
        cv2.putText(tile,name,(8,18),cv2.FONT_HERSHEY_SIMPLEX,.45,(255,255,255),1,cv2.LINE_AA)
        tiles.append(tile)
    _write(folder/'denoise_preview.jpg',np.vstack([np.hstack(tiles[:2]),np.hstack(tiles[2:])]))
    files=(MASKED_REVIEW_FILES if (folder/'denoise_coverage.tiff').exists() else REVIEW_FILES) if support is not None else NLM_REVIEW_FILES
    return {'version':1,'hashes':{name:sha256(folder/name) for name in sorted(files)}}


def reviewed_candidate(folder,receipt):
    files=set(receipt.get('hashes',{}))
    if receipt.get('version')!=1 or files not in (REVIEW_FILES,NLM_REVIEW_FILES,MASKED_REVIEW_FILES):
        raise ValueError('降噪预览记录无效，请重新预览')
    for name in sorted(files):
        checkpoint('核对降噪预览文件')
        if sha256(folder/name)!=receipt['hashes'][name]:
            raise ValueError('降噪候选或检查图已改变，请重新预览并检查')


def export_confirmed(folder,receipt,dest,source_job):
    reviewed_candidate(folder,receipt)
    checkpoint('导出已确认降噪像素')
    dest.mkdir(parents=True,exist_ok=True)
    shutil.copyfile(folder/'denoise_candidate.png',dest/'denoised.png')
    report=json.loads((folder/'denoise_report.json').read_text(encoding='utf8'))
    report.update({'phase':'confirmed','source_job':source_job,'source_receipt':receipt,
        'original_sources_decoded_again':False,'geometry_recomputed':False,'denoise_recomputed':False,
        'candidate_sha256':receipt['hashes']['denoise_candidate.png']})
    (dest/'denoise_report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    return {'method':'denoise','outputs':['denoised.png','denoise_report.json'],'denoise_confirmation':report,
        'detail':'导出已检查降噪候选的相同无损像素，未重复解码、几何或降噪'}
