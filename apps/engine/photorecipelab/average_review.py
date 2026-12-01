"""Inspect average, motion/activity and metering before exact PNG export."""
import json
import shutil
import cv2
import numpy as np
from .model_manager import sha256
from .task_control import checkpoint

FILES={'average_candidate.png','average_reference.png','average_preview.jpg','average_exposure.png',
    'temporal_activity.png','average_report.json'}


def save_preview(folder,reference,candidate,activity,report):
    from .operations import _write
    from .temporal_quality import render_luminance_graph
    _write(folder/'average_reference.png',reference)
    curve=render_luminance_graph(report,labels=('measured','target','predicted'));_write(folder/'average_exposure.png',curve)
    h,w=candidate.shape[:2];scale=min(1,640/max(h,w));size=(max(1,round(w*scale)),max(1,round(h*scale)))
    tiles=[]
    for index,(label,img) in enumerate([('Reference / green = metering ROI',reference),('Candidate / inspect PNG at 100%',candidate),
        ('Temporal activity / not noise confidence',activity),('Metered / target / predicted gain only',curve)]):
        checkpoint('保存时间平均检查图')
        tile=cv2.resize(img,size,interpolation=cv2.INTER_AREA)
        if tile.ndim==2:tile=cv2.cvtColor(tile,cv2.COLOR_GRAY2BGR)
        if index==0:
            x,y,cw,ch=report['metering'][report.get('registration',{}).get('reference_index',0)]['rect']
            cv2.rectangle(tile,(round(x*scale),round(y*scale)),(round((x+cw-1)*scale),round((y+ch-1)*scale)),(70,240,70),1)
        tile=cv2.copyMakeBorder(tile,26,0,0,0,cv2.BORDER_CONSTANT)
        cv2.putText(tile,label,(5,18),cv2.FONT_HERSHEY_SIMPLEX,.42,(255,255,255),1,cv2.LINE_AA);tiles.append(tile)
    _write(folder/'average_preview.jpg',np.vstack([np.hstack(tiles[:2]),np.hstack(tiles[2:])]))
    return {'version':1,'hashes':{name:sha256(folder/name) for name in sorted(FILES)}}


def reviewed_candidate(folder,receipt):
    if receipt.get('version')!=1 or set(receipt.get('hashes',{}))!=FILES:raise ValueError('时间平均候选记录无效，请重新预览')
    for name in sorted(FILES):
        checkpoint('核对时间平均与测光检查文件')
        if sha256(folder/name)!=receipt['hashes'][name]:raise ValueError('时间平均候选或检查文件已改变，请重新预览')


def export_confirmed(folder,receipt,dest,source_job):
    reviewed_candidate(folder,receipt);checkpoint('导出已确认时间平均')
    dest.mkdir(parents=True,exist_ok=True);shutil.copyfile(folder/'average_candidate.png',dest/'result.png')
    report=json.loads((folder/'average_report.json').read_text(encoding='utf8'))
    report.update(phase='confirmed',source_job=source_job,source_receipt=receipt,original_sources_decoded_again=False,
        geometry_recomputed=False,average_recomputed=False,candidate_sha256=receipt['hashes']['average_candidate.png'])
    (dest/'average_report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    return {'method':'average','outputs':['result.png','average_report.json'],'average_confirmation':report,
        'detail':'导出已检查的相同时间平均PNG；未重新解码、几何或曝光匹配/累积'}
