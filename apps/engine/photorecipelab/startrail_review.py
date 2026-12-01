"""Review linear/display star trails, then copy or integer-crop saved pixels."""
import json
import shutil
from pathlib import Path
import cv2
import numpy as np
from .model_manager import sha256
from .task_control import checkpoint

FILES={'startrail_candidate.png','startrail_candidate.tiff','startrail_candidate.fits','startrail_report.json',
    'startrail_highlight_gain.png','startrail_source_indices.tiff','startrail_reference.png','startrail_preview.jpg','startrail_exposure.png'}


def save_preview(folder,report):
    from PIL import Image
    from .temporal_quality import render_luminance_graph
    from .operations import _write
    from .image_io import imread
    values=[m['log2_luminance'] for m in report['frames']]
    corrected=[v+m['correction_ev'] for v,m in zip(values,report['frames'])]
    curve=render_luminance_graph({'input_log2':values,'target_log2':corrected,'output_log2_predicted':corrected},
        labels=('measured','bounded target','predicted'));_write(folder/'startrail_exposure.png',curve)
    reference=np.array(Image.open(folder/'startrail_reference.png').convert('RGB'))[:,:,::-1]
    candidate=np.array(Image.open(folder/'startrail_candidate.png').convert('RGB'))[:,:,::-1]
    gain=imread(folder/'startrail_highlight_gain.png',cv2.IMREAD_GRAYSCALE)
    h,w=candidate.shape[:2];scale=min(1,640/max(h,w));size=(max(1,round(w*scale)),max(1,round(h*scale)))
    tiles=[]
    for index,(label,image) in enumerate([('First input / green = metering ROI',reference),('Candidate / display shoulder only',candidate),
        ('Display gain / white = unchanged',gain),('Exposure / not capture-gap reconstruction',curve)]):
        checkpoint('保存星轨检查图')
        if index==3:
            ih,iw=image.shape[:2];factor=min(size[0]/iw,size[1]/ih)
            fit=cv2.resize(image,(max(1,round(iw*factor)),max(1,round(ih*factor))),interpolation=cv2.INTER_AREA)
            tile=np.full((size[1],size[0],3),24,np.uint8)
            top=(size[1]-fit.shape[0])//2;left=(size[0]-fit.shape[1])//2
            tile[top:top+fit.shape[0],left:left+fit.shape[1]]=fit
        else:tile=cv2.resize(image,size,interpolation=cv2.INTER_AREA)
        if tile.ndim==2:tile=cv2.cvtColor(tile,cv2.COLOR_GRAY2BGR)
        if index==0:
            x,y,cw,ch=report['frames'][0]['rect']
            cv2.rectangle(tile,(round(x*scale),round(y*scale)),(round((x+cw-1)*scale),round((y+ch-1)*scale)),(70,240,70),1)
        tile=cv2.copyMakeBorder(tile,26,0,0,0,cv2.BORDER_CONSTANT)
        cv2.putText(tile,label,(5,18),cv2.FONT_HERSHEY_SIMPLEX,.40,(255,255,255),1,cv2.LINE_AA);tiles.append(tile)
    _write(folder/'startrail_preview.jpg',np.vstack([np.hstack(tiles[:2]),np.hstack(tiles[2:])]))
    return {'version':1,'size':[w,h],'hashes':{name:sha256(folder/name) for name in sorted(FILES)}}


def reviewed_candidate(folder,receipt,rect=None):
    if receipt.get('version')!=1 or set(receipt.get('hashes',{}))!=FILES:raise ValueError('星轨候选记录无效，请重新预览')
    for name in sorted(FILES):
        checkpoint('核对星轨线性、显示与检查文件')
        if sha256(folder/name)!=receipt['hashes'][name]:raise ValueError('星轨候选或检查文件已改变，请重新预览')
    w,h=receipt['size']
    if rect is None:return [0,0,w,h]
    if len(rect)!=4 or any(type(v) is not int for v in rect):raise ValueError('星轨裁切必须是四个整数像素')
    x,y,cw,ch=rect
    if min(x,y)<0 or min(cw,ch)<16 or x+cw>w or y+ch>h:raise ValueError('星轨裁切越界或小于16像素')
    return rect


def export_confirmed(folder,receipt,dest,source_job,rect=None):
    from PIL import Image
    from astropy.io import fits
    import tifffile
    from .operations import _write
    from .image_io import imread
    rect=reviewed_candidate(folder,receipt,rect);x,y,w,h=rect;dest=Path(dest);dest.mkdir(parents=True,exist_ok=True)
    cropped=rect!=[0,0,*receipt['size']]
    checkpoint('导出已检查星轨；不重读原片或合成')
    for ext in ['png','tiff','fits']:
        source=folder/('startrail_candidate.'+ext);target=dest/('startrail.'+ext)
        if not cropped:shutil.copyfile(source,target);continue
        checkpoint('整数裁切已检查星轨 '+ext)
        if ext=='png':
            with Image.open(source) as image:
                image.crop((x,y,x+w,y+h)).save(target,icc_profile=image.info.get('icc_profile'))
        elif ext=='tiff':
            with tifffile.TiffFile(source) as t:
                a=t.pages[0].asarray();profile=t.pages[0].tags['InterColorProfile'].value
            tifffile.imwrite(target,a[y:y+h,x:x+w],photometric='rgb',iccprofile=profile,metadata=None)
        else:
            with fits.open(source,memmap=True) as hdus:
                fits.writeto(target,np.array(hdus[0].data[:,y:y+h,x:x+w],np.float32),header=hdus[0].header,overwrite=True)
    for name in ['startrail_highlight_gain.png','startrail_source_indices.tiff']:
        if not cropped:shutil.copyfile(folder/name,dest/name)
        elif name.endswith('.png'):_write(dest/name,imread(folder/name,cv2.IMREAD_GRAYSCALE)[y:y+h,x:x+w])
        else:
            a=tifffile.imread(folder/name);tifffile.imwrite(dest/name,a[y:y+h,x:x+w],photometric='rgb' if a.ndim==3 else 'minisblack',metadata=None)
    report=json.loads((folder/'startrail_report.json').read_text(encoding='utf8'))
    report.update(phase='confirmed',source_job=source_job,source_receipt=receipt,source_size=receipt['size'],crop_rect=rect,
        output_size=[w,h],linear_output='startrail.fits',original_sources_decoded_again=False,geometry_recomputed=False,
        startrail_recomputed=False,display_recomputed=False,resampling='none; integer slices' if cropped else 'none; same candidate bytes')
    (dest/'startrail_report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    return {'method':'max','outputs':['startrail.png','startrail.tiff','startrail.fits','startrail_report.json',
        'startrail_highlight_gain.png','startrail_source_indices.tiff'],'startrail_confirmation':report,
        'precision':{'working_bit_depth':32,'linear_output_bit_depth':32,'display_output_bit_depth':16},
        'detail':'已确认星轨；复制同一候选或整数裁切已保存像素，不重新合成或映射高光'}
