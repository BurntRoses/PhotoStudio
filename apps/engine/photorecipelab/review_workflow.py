"""Durable, explicitly approved registration/crop artifacts for 8-bit workflows.

Geometry is materialized once at the requested resolution. Cropping only takes
integer slices; the approved images are never geometrically resampled again.
"""
from __future__ import annotations

import json
from pathlib import Path

import cv2
import numpy as np

from .model_manager import sha256
from .operations import WorkflowError, _write
from .task_control import checkpoint
from .image_io import imread

from .processing_policy import REVIEW_METHODS as METHODS, TEMPORAL_ORDER


def fingerprints(paths):
    result = []
    for path in paths:
        checkpoint('核对阶段素材')
        result.append(sha256(path))
    return result


def save_state(folder: Path, state: dict):
    target = folder / 'review_state.json'
    temporary = target.with_suffix('.tmp')
    temporary.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding='utf8')
    temporary.replace(target)


def load_state(folder: Path):
    try:
        return json.loads((folder / 'review_state.json').read_text(encoding='utf8'))
    except (OSError, ValueError) as exc:
        raise WorkflowError('阶段记录已失效，请重新配准') from exc


def verify(folder: Path, paths: list[Path], state: dict, *, cropped=False):
    if fingerprints(paths) != state['source_hashes']:
        raise WorkflowError('原始素材已改变，请重新配准并确认')
    directory = folder / ('cropped' if cropped else 'aligned')
    hashes = state['cropped_hashes'] if cropped else state['registered_hashes']
    indices = state.get('selected_frames',range(len(paths))) if cropped else range(len(paths))
    products = [directory / f'{i:04d}.png' for i in indices]
    if fingerprints(products) != hashes or sha256(folder / 'common_valid_mask.png') != state['mask_hash']:
        raise WorkflowError('阶段图像或有效区域已改变，请重新配准并确认')
    return products


def register(paths: list[Path], folder: Path, settings: dict):
    from .advanced import register_sequence
    before = fingerprints(paths)
    ordered = paths
    source_order = {'source_files': [p.name for p in paths]}
    if settings.get('method') in TEMPORAL_ORDER:
        from .temporal_quality import order_sequence
        mode = settings.get('parameters', {}).get('sequence_order', 'import')
        try:
            ordered, ordering = order_sequence(paths, mode)
        except ValueError as exc:
            raise WorkflowError(str(exc)) from exc
        source_order = {'sequence_order': mode, 'source_files': ordering['files_in_order'],
                        'source_timestamps': ordering['timestamps']}
    options = {k: v for k, v in settings.items() if k in {'max_edge','algorithm','size_match','reference_index'}}
    if settings.get('local_refine'):options['local_refine']=True
    if settings.get('method')=='denoise' and options.get('reference_index') is None:
        reference=settings.get('parameters',{}).get('denoise_reference_frame',-1)
        if reference!=-1:options['reference_index']=int(reference)
    if options.get('reference_index') is not None:
        options['reference_index'] = ordered.index(paths[options['reference_index']])
    if settings.get('method') in {'timelapse','deflicker'} and options.get('algorithm')=='none':
        from .video_review import register_fixed_sequence
        result=register_fixed_sequence(ordered,folder,**{k:v for k,v in options.items() if k!='algorithm'})
    else:
        result = register_sequence(ordered, folder, auto_crop=False, review_artifacts=True, **options)
    if fingerprints(paths) != before:
        raise WorkflowError('配准期间原片已改变，请重试')
    state = {'stage': 'awaiting_registration_confirmation', 'revision': 1,
             'settings': settings, 'source_hashes': before, 'source_order': source_order,
             'registered_hashes': fingerprints(sorted((folder / 'aligned').glob('*.png'))),
             'mask_hash': sha256(folder / 'common_valid_mask.png'),
             'geometry': result['geometry'],
             'frame_needs_review': [r.get('needs_review',False) for r in result['frames']],
             'needs_review': any(r.get('needs_review', False) for r in result['frames'])}
    masks = sorted((folder/'valid_masks').glob('*.png'))
    if masks:
        state['frame_mask_hashes'] = fingerprints(masks)
    save_state(folder, state)
    result.pop('registration_dir', None)
    result['review'] = public_state(state)
    return result


def select_frames(paths: list[Path], folder: Path, state: dict, keep: list[int]):
    """Keep frozen frame order/reference; update support, never re-register RGB."""
    from .operations import WORKFLOWS, _crop_to_intersection
    count=len(paths)
    minimum=WORKFLOWS[state['settings']['method']]['min'] if state['settings'].get('method') else 2
    if (not isinstance(keep,list) or not minimum<=len(keep)<=count
            or any(type(i) is not int or not 0<=i<count for i in keep)
            or keep!=sorted(set(keep))):
        raise WorkflowError(f'请按已配准顺序保留至少{minimum}个唯一整数帧序号，不可重排或越界')
    reference=state['geometry']['reference_index']
    if reference not in keep:
        raise WorkflowError('须保留配准参考帧；更换参考请从原片重新准备')
    verify(folder,paths,state)
    flags=state.get('frame_needs_review')
    if flags is None or len(flags)!=count:
        raise WorkflowError('旧准备记录没有逐帧选择信息，请从原片重新准备')
    w,h=state['geometry']['registered_size']
    common=np.full((h,w),255,np.uint8)
    if state['settings']['algorithm']!='none':
        hashes=state.get('frame_mask_hashes',[])
        if len(hashes)!=count:
            raise WorkflowError('逐帧有效区域记录不存在，请重新准备')
        for i in keep:
            checkpoint('合并保留帧的真实有效区域')
            path=folder/'valid_masks'/f'{i:04d}.png'
            if sha256(path)!=hashes[i]:
                raise WorkflowError('逐帧有效区域已改变，请重新准备')
            mask=imread(path,cv2.IMREAD_GRAYSCALE)
            if mask is None or mask.shape!=(h,w):
                raise WorkflowError('逐帧有效区域尺寸无效，请重新准备')
            common &= np.uint8(mask==255)*255
    try:
        _,proposed=_crop_to_intersection([common],[common])
    except WorkflowError:
        proposed=None
    ordering=state['source_order']
    selected_order={key:[values[i] for i in keep] if isinstance(values,list) else values
                    for key,values in ordering.items()}
    from .processing_policy import processing_plan
    method=state['settings'].get('method')
    requirements=(processing_plan(method,state['settings'].get('parameters'))['steps'][0]
                  if method else '保留当前处理所需的焦点、曝光或时间覆盖')
    geometry={**state['geometry'],'proposed_crop_rect':proposed,
              'common_valid_fraction':round(float((common==255).mean()),6)}
    report={'selected_frames':keep,'excluded_frames':[i for i in range(count) if i not in keep],
            'index_semantics':'zero-based frozen registration order; preserved in original order',
            'reference_index':reference,'prepared_reference_index':keep.index(reference),
            'selection_requirements':requirements,
            'source_order':selected_order,'geometry':geometry,
            'resampling':'none; common support intersects retained frozen masks only'}
    _write(folder/'common_valid_mask.png',common)
    (folder/'frame_selection.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    state.update(selected_frames=list(keep),selected_source_order=selected_order,geometry=geometry,
                 prepared_reference_index=keep.index(reference),selection_requirements=requirements,
                 needs_review=any(flags[i] for i in keep),mask_hash=sha256(folder/'common_valid_mask.png'),
                 revision=state['revision']+1)
    save_state(folder,state)
    return public_state(state)


def validate_crop(folder: Path, rect: list[int]):
    mask = imread(folder / 'common_valid_mask.png', cv2.IMREAD_GRAYSCALE)
    if mask is None:
        raise WorkflowError('公共有效区域不存在，请重新配准')
    x, y, w, h = rect
    if min(x, y) < 0 or min(w, h) < 16 or x+w > mask.shape[1] or y+h > mask.shape[0]:
        raise WorkflowError('裁切矩形越界或不足 16 像素')
    if not (mask[y:y+h, x:x+w] == 255).all():
        raise WorkflowError('裁切包含配准无效边缘，请缩小或移动裁切框')
    return x, y, w, h


def crop(paths: list[Path], folder: Path, state: dict, rect: list[int]):
    products = verify(folder, paths, state)
    if 'selected_frames' in state:
        products=[products[i] for i in state['selected_frames']]
    x, y, w, h = validate_crop(folder, rect)
    target = folder / 'cropped'
    target.mkdir(exist_ok=True)
    for i, product in enumerate(products):
        checkpoint(f'生成裁切预览 {i+1}/{len(products)}')
        image = imread(product)
        _write(target / product.name, image[y:y+h, x:x+w])
    # The user can inspect every cropped frame; the reference is only a shortcut.
    center = state['geometry'].get('reference_index', len(paths) // 2)
    _write(folder / 'crop_preview.png', imread(target / f'{center:04d}.png'))
    state.update(stage='awaiting_crop_confirmation', revision=state['revision']+1,
                 crop_rect=rect, cropped_hashes=fingerprints(sorted(target.glob('*.png'))))
    save_state(folder, state)
    return {'outputs': ['crop_preview.png', *['cropped/'+p.name for p in products]],
            'review': public_state(state), 'detail': '裁切待确认；所有帧仅做像素切片，未再次配准或缩放'}


def public_state(state):
    return {k: state[k] for k in ('stage', 'revision', 'settings', 'geometry',
                                 'needs_review', 'crop_rect', 'prepared_batch_id', 'source_order',
                                 'selected_frames','selected_source_order','prepared_reference_index',
                                 'selection_requirements') if k in state}
