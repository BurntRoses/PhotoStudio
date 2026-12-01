"""Review technical rankings, then export unchanged original file bytes."""
import hashlib
import json
from pathlib import Path
import zipfile

from .task_control import checkpoint

FILES={
    'frame_select':{'quality_contact_sheet.png','quality_heatmap.png','quality_report.csv','quality_report.json'},
    'photo_cull':{'selection_contact_sheet.png','selection_report.csv','culling_report.json'},
}
ARCHIVES={'frame_select':'selected_frames.zip','photo_cull':'selected_photos.zip'}


def source_record(path,index):
    digest=hashlib.sha256();size=0
    with Path(path).open('rb') as handle:
        while chunk:=handle.read(1<<20):
            checkpoint('记录选片原文件指纹');digest.update(chunk);size+=len(chunk)
    return {'index':index,'filename':Path(path).name,'bytes':size,'sha256':digest.hexdigest()}


def _copy_original(source,target,record):
    digest=hashlib.sha256();size=0
    while chunk:=source.read(1<<20):
        checkpoint('保存原文件字节');target.write(chunk);digest.update(chunk);size+=len(chunk)
    if size!=record['bytes'] or digest.hexdigest()!=record['sha256']:
        raise ValueError('选片原文件已改变，请重新评分与检查')


def _member(order,filename):
    # ZIP names must also be safe when opened on a different operating system.
    name=filename.replace('\\','_').replace('/','_')
    return f'{order:03d}_{name}'


def complete_selection(folder,paths,report,sources,*,method,stage):
    if stage not in {'preview','export'}:raise ValueError('选片处理阶段无效')
    suggested=report['suggested_indices']
    primary='quality_contact_sheet.png' if method=='frame_select' else 'selection_contact_sheet.png'
    names=[primary,*sorted(FILES[method]-{primary})]
    if stage=='export':
        with zipfile.ZipFile(folder/ARCHIVES[method],'w',zipfile.ZIP_STORED,allowZip64=True) as archive:
            for order,index in enumerate(suggested,1):
                with Path(paths[index]).open('rb') as source,archive.open(_member(order,sources[index]['filename']),'w',force_zip64=True) as target:
                    _copy_original(source,target,sources[index])
        return {'outputs':[*names,ARCHIVES[method]]}
    # All originals are frozen so a later manual override need not reopen sources.
    with zipfile.ZipFile(folder/'selection_inputs.zip','w',zipfile.ZIP_STORED,allowZip64=True) as archive:
        for index,path in enumerate(paths):
            with Path(path).open('rb') as source,archive.open(f'sources/{index:04d}.bin','w',force_zip64=True) as target:
                _copy_original(source,target,sources[index])
    data={'version':1,'method':method,'sources':sources,'suggested_indices':suggested}
    (folder/'selection_review.json').write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf8')
    names+=['selection_inputs.zip','selection_review.json']
    receipt={'version':1,'method':method,'hashes':{name:source_record(folder/name,0)['sha256'] for name in sorted(names)}}
    return {'outputs':names,'selection_preparation':receipt}


def reviewed_selection(folder,receipt,keep_frames):
    method=receipt.get('method');expected=FILES.get(method,set())|{'selection_inputs.zip','selection_review.json'}
    if method not in FILES or receipt.get('version')!=1 or set(receipt.get('hashes',{}))!=expected:
        raise ValueError('选片预览记录无效，请重新预览')
    for name in sorted(expected):
        checkpoint('核对选片排名、检查图与原文件归档')
        if source_record(folder/name,0)['sha256']!=receipt['hashes'][name]:raise ValueError('选片预览或原文件归档已改变，请重新预览')
    data=json.loads((folder/'selection_review.json').read_text(encoding='utf8'))
    if data.get('method')!=method or data.get('version')!=1:raise ValueError('选片预览记录无效')
    keep=data['suggested_indices'] if keep_frames is None else keep_frames
    if (not keep or len(keep)!=len(set(keep)) or
            any(type(i) is not int or not 0<=i<len(data['sources']) for i in keep)):
        raise ValueError('请保留至少一帧；原始输入序号不可重复或超出预览范围')
    return data,list(keep)


def export_confirmed(folder,receipt,keep_frames,dest,source_job):
    data,keep=reviewed_selection(folder,receipt,keep_frames);method=data['method']
    dest=Path(dest);dest.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(folder/'selection_inputs.zip') as archive,zipfile.ZipFile(dest/ARCHIVES[method],'w',zipfile.ZIP_STORED,allowZip64=True) as product:
        for order,index in enumerate(keep,1):
            record=data['sources'][index]
            with archive.open(f'sources/{index:04d}.bin') as source,product.open(_member(order,record['filename']),'w',force_zip64=True) as target:
                _copy_original(source,target,record)
    report={'method':method,'source_job':source_job,'source_receipt':receipt,'kept_frames':keep,
        'suggested_indices':data['suggested_indices'],'manual_override':keep!=data['suggested_indices'],
        'exported_sources':[data['sources'][i] for i in keep],
        'sources_decoded_again':False,'ranking_recomputed':False,'grouping_recomputed':False,
        'geometry_recomputed':False,'original_file_bytes_preserved':True}
    (dest/'selection_confirmation.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    return {'method':method,'outputs':[ARCHIVES[method],'selection_confirmation.json'],'selection_confirmation':report,
        'detail':'按已检查的原始序号导出相同原文件字节；未重新解码、评分或分组'}
