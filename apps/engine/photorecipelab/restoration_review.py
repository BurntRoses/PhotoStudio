"""Inspect restoration without changing geometry; export accepted PNG bytes."""
import json
import shutil

import cv2
import numpy as np

from .model_manager import sha256
from .task_control import checkpoint

BASE_FILES = {'restoration_candidate.png', 'restoration_reference.png', 'before_after.png',
              'change_map.png', 'processing_gate.png', 'restoration_report.json'}


def save_preview(folder, original, candidate, change, gate, *, psf=None, review=True, learned=False):
    from .operations import _write
    _write(folder/'restoration_reference.png', original)
    scale = min(1, 640/max(original.shape[:2]))
    size = (max(1, round(original.shape[1]*scale)), max(1, round(original.shape[0]*scale)))
    panels = []
    for label, image in [('Reference', original), ('Candidate / inspect PNG at 100%', candidate),
                         ('Mean absolute RGB change x4' if learned else 'Applied integer luma change x4', cv2.cvtColor(change, cv2.COLOR_GRAY2BGR)),
                         ('Requested model mix / not confidence' if learned else 'Processing gate / bright = more', cv2.cvtColor(gate, cv2.COLOR_GRAY2BGR))]:
        checkpoint('保存恢复前后与处理区域检查图')
        tile = cv2.resize(image, size, interpolation=cv2.INTER_AREA)
        tile = cv2.copyMakeBorder(tile, 26, 0, 0, 0, cv2.BORDER_CONSTANT)
        cv2.putText(tile, label, (5, 18), cv2.FONT_HERSHEY_SIMPLEX, .43, (255,255,255), 1, cv2.LINE_AA)
        panels.append(tile)
    _write(folder/'before_after.png', np.vstack([np.hstack(panels[:2]), np.hstack(panels[2:])]))
    files = BASE_FILES.copy()
    if psf is not None:
        tile = cv2.resize(np.uint8(psf/psf.max()*255+.5), (243,243), interpolation=cv2.INTER_NEAREST)
        tile = cv2.copyMakeBorder(tile,26,0,0,0,cv2.BORDER_CONSTANT)
        cv2.putText(tile, '+x right / +y down', (6,18), cv2.FONT_HERSHEY_SIMPLEX, .43, 255, 1, cv2.LINE_AA)
        _write(folder/'motion_psf.png', tile); files.add('motion_psf.png')
    return {'version':1, 'hashes':{name:sha256(folder/name) for name in sorted(files)}} if review else None


def reviewed_candidate(folder, receipt):
    files = set(receipt.get('hashes', {}))
    if receipt.get('version') != 1 or files not in (BASE_FILES, BASE_FILES|{'motion_psf.png'}):
        raise ValueError('恢复候选记录无效，请重新预览')
    for name in sorted(files):
        checkpoint('核对恢复候选与检查图')
        if sha256(folder/name) != receipt['hashes'][name]:
            raise ValueError('恢复候选或检查图已改变，请重新预览并检查')


def export_confirmed(folder, receipt, dest, source_job):
    reviewed_candidate(folder, receipt)
    checkpoint('导出已确认恢复像素')
    dest.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(folder/'restoration_candidate.png', dest/'deblurred.png')
    report = json.loads((folder/'restoration_report.json').read_text(encoding='utf8'))
    report.update(phase='confirmed', source_job=source_job, source_receipt=receipt,
                  original_sources_decoded_again=False, geometry_recomputed=False, restoration_recomputed=False,
                  candidate_sha256=receipt['hashes']['restoration_candidate.png'])
    (dest/'restoration_report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    return {'method':'deblur', 'outputs':['deblurred.png','restoration_report.json'], 'restoration_confirmation':report,
            'detail':'导出已检查恢复候选的相同PNG文件；未重复解码、几何或细节处理'}
