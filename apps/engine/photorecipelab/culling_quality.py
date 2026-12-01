"""Interpretable, non-destructive photographic sequence culling.

No false claims of face, closed-eye, or subjective aesthetics detection.
No user files are deleted or modified; all decisions are suggestions.
"""
from __future__ import annotations

import csv
import json
import math
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np
from PIL import Image
from .frame_quality import evaluate_frame
from .selection_review import source_record,complete_selection
from .task_control import checkpoint


def _time_taken(path: Path):
    try:
        with Image.open(path) as image:
            exif = image.getexif()
            photo=exif.get_ifd(34665) if 34665 in exif else {}
            timestamp = photo.get(36867) or exif.get(36867) or exif.get(306)
        if timestamp:
            return datetime.strptime(str(timestamp), '%Y:%m:%d %H:%M:%S')
    except (OSError,ValueError,KeyError,TypeError):
        pass
    return None


def _features(bgr: np.ndarray,*,region='full',bounds=(.25,.25,.75,.75)) -> dict:
    quality,_=evaluate_frame(bgr,region=region,bounds=bounds,heatmap_edge=640)
    h, w = bgr.shape[:2]
    factor = min(1., 640 / max(h, w))
    image = cv2.resize(bgr, (max(32, round(w*factor)), max(32, round(h*factor))),
                       interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    normalized = cv2.equalizeHist(cv2.resize(gray, (96, 72), interpolation=cv2.INTER_AREA))
    small = cv2.resize(gray, (9, 8), interpolation=cv2.INTER_AREA)
    dhash = (small[:, 1:] > small[:, :-1]).ravel()
    hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
    hist = cv2.calcHist([hsv], [0, 1], None, [12, 8], [0, 180, 0, 256])
    cv2.normalize(hist, hist)
    descriptor=normalized.astype(np.float32).ravel();descriptor-=descriptor.mean()
    norm=float(np.linalg.norm(descriptor))
    if norm>1e-5:descriptor/=norm
    return {'sharpness':quality['sharpness'],'clipped':quality['clipped_fraction'],
            'brightness':quality['mean_luminance'],'score':quality['score'],'quality':quality,
            'aspect_ratio':w/h,'descriptor':descriptor,'descriptor_valid':norm>1e-5,
            'hash': dhash, 'hist': hist}


def _near_duplicate(a: dict, b: dict, sensitivity: int) -> bool:
    if max(a['aspect_ratio'],b['aspect_ratio'])/min(a['aspect_ratio'],b['aspect_ratio'])>1.03:return False
    distance = int(np.count_nonzero(a['hash'] != b['hash']))
    if distance > sensitivity:
        return False
    if cv2.compareHist(a['hist'], b['hist'], cv2.HISTCMP_CORREL) < .89:
        return False
    return a['descriptor_valid'] and b['descriptor_valid'] and float(np.dot(a['descriptor'],b['descriptor']))>=.8


def suggest_photo_cull(paths: list[Path], output_dir: Path, *, retain: float = .5,
                       sensitivity: int = 8, max_edge: int = 1600,region='full',bounds=(.25,.25,.75,.75),stage='export'):
    """Rank technical quality and group likely duplicates; never delete sources."""
    if not .1 <= retain <= 1 or not 1 <= sensitivity <= 16:
        raise ValueError('自动选片参数越界')
    if not 2 <= len(paths) <= 500:
        raise ValueError('自动选片要求 2–500 张素材')
    from .operations import read_image, _write
    output_dir.mkdir(parents=True, exist_ok=True)
    rows = [];sources=[]
    for index, path in enumerate(paths):
        checkpoint(f'选片评分 {index+1}/{len(paths)}');sources.append(source_record(path,index))
        feature = _features(read_image(path,max_edge),region=region,bounds=bounds)
        rows.append({'index': index, 'path': path, 'taken': _time_taken(path), **feature})
    sharpness = np.log1p(np.asarray([r['sharpness'] for r in rows], np.float64))
    q10, q90 = np.quantile(sharpness, [.1, .9])
    spread = max(.25, float(q90-q10))
    for row, val in zip(rows, sharpness):
        focus = float(np.clip((val - q10) / spread, 0., 1.))
        row['focus_norm'] = focus
    # A-B and B-C matches cannot justify merging A-C. Every member must
    # satisfy appearance and time gates against every other group member.
    compatible=np.eye(len(rows),dtype=bool)
    exact_pairs=0
    for i in range(len(rows)):
        checkpoint('比较近重复照片')
        for j in range(i+1, len(rows)):
            # File fingerprints were already read for non-destructive export.
            # A textureless image has no usable thumbnail correlation, yet an
            # exact byte copy is still provably the same source.
            if sources[i]['sha256']==sources[j]['sha256']:
                compatible[i,j]=compatible[j,i]=True
                exact_pairs+=1
                continue
            a, b = rows[i], rows[j]
            if a['taken'] is not None and b['taken'] is not None:
                if abs((a['taken'] - b['taken']).total_seconds()) > 180:
                    continue
            if _near_duplicate(a, b, sensitivity):
                compatible[i,j]=compatible[j,i]=True
    groups = []
    for i in range(len(rows)):
        checkpoint('构建组内两两一致的近重复组')
        group=next((g for g in groups if all(compatible[i,j] for j in g)),None)
        if group is None:groups.append([i])
        else:group.append(i)
    ranked_groups = [sorted(members, key=lambda i: (-rows[i]['score'], rows[i]['index']))
                     for members in groups]
    ranked_groups.sort(key=lambda m: (-rows[m[0]]['score'], rows[m[0]]['index']))
    quota = max(1, math.ceil(len(rows) * retain))
    chosen = [g[0] for g in ranked_groups[:quota]]
    reason = {i: 'group_best' for i in chosen}
    # When quota exceeds distinct scenes, preserve ratio but explicitly mark
    # duplicate alternates; never label them uniquely selected photos.
    remaining = sorted((i for i in range(len(rows)) if i not in reason),
                       key=lambda i: (-rows[i]['score'], rows[i]['index']))
    for i in remaining[:max(0, quota - len(chosen))]:
        chosen.append(i); reason[i] = 'alternate_for_quota'
    group_by_index = {}
    best_by_index = {}
    for num, group in enumerate(ranked_groups, 1):
        for i in group:
            group_by_index[i] = num
            best_by_index[i] = rows[group[0]]['path'].name
    rank = sorted(range(len(rows)), key=lambda i: (-rows[i]['score'], rows[i]['index']))
    with (output_dir/'selection_report.csv').open('w', encoding='utf-8-sig', newline='') as f:
        writer = csv.writer(f)
        writer.writerow(['filename','score','focus_norm','sharpness','brightness','clipped_fraction',
                         'duplicate_group','group_best','selected','selection_reason','source_index','noise_proxy','flags'])
        for i in rank:
            r = rows[i]
            writer.writerow([r['path'].name, r['score'], round(r['focus_norm'], 4),
                             round(r['sharpness'], 3), round(r['brightness'], 2),
                             round(r['clipped'], 4), group_by_index[i], best_by_index[i],
                             int(i in reason), reason.get(i, 'review'),i,r['quality']['noise_proxy'],'; '.join(r['quality']['flags'])])
    tiles = []
    for idx in chosen[:12]:
        image = read_image(rows[idx]['path'], 340)
        scale=min(240/image.shape[1],150/image.shape[0]);w=max(1,round(image.shape[1]*scale));h=max(1,round(image.shape[0]*scale))
        thumb = cv2.resize(image,(w,h),interpolation=cv2.INTER_AREA)
        tile = np.full((180, 252, 3), 29, np.uint8)
        tile[:h,:w] = thumb
        rw,rh=rows[idx]['quality']['analysis_size'];x0,y0,x1,y1=rows[idx]['quality']['assessment_rect']
        cv2.rectangle(tile,(round(x0/rw*w),round(y0/rh*h)),(round(x1/rw*w)-1,round(y1/rh*h)-1),(80,210,230),1)
        cv2.putText(tile,f'#{idx} G{group_by_index[idx]} q={rows[idx]["score"]:.3f}',(5,171),
                    cv2.FONT_HERSHEY_SIMPLEX,.45,(232,234,227),1,cv2.LINE_AA)
        tiles.append(tile)
    sheet = np.full((math.ceil(len(tiles)/3)*180, 3*252, 3), 24, np.uint8)
    for i, im in enumerate(tiles):
        sheet[(i//3)*180:(i//3+1)*180, (i%3)*252:(i%3+1)*252] = im
    _write(output_dir/'selection_contact_sheet.png', sheet)
    report = {'inputs': len(rows), 'selected': len(chosen), 'unique_groups': len(groups),
              'duplicate_alternates': sum(v == 'alternate_for_quota' for v in reason.values()),
              'algorithm':'native-RGB-noise-corrected-detail-and-complete-link-groups-v2','stage':stage,
              'exact_duplicate_pairs':exact_pairs,
              'region':region,'suggested_indices':chosen,'sources':sources,
              'groups':[{'group':num,'members':g,'best_index':g[0]} for num,g in enumerate(ranked_groups,1)],
              'ranking':[{'source_index':i,'filename':rows[i]['path'].name,'score':rows[i]['score'],
                          'group':group_by_index[i],'taken_local':rows[i]['taken'].isoformat() if rows[i]['taken'] else None,
                          'selection_reason':reason.get(i,'review'),**rows[i]['quality']} for i in rank],
              'grouping':'greedy complete-link in import order; each pair has identical file bytes or passes dHash, HSV, aspect, thumbnail correlation and available EXIF <=180s',
              'limits': ['No face, blink or aesthetic model', 'No source modification or deletion',
                         'No EXIF time: grouping based on visual similarity alone, review required',
                         'EXIF times compare local camera clocks, without timezone synchronization',
                         'Focus scores compare technical detail; different subjects/textures are not calibrated against each other']}
    (output_dir/'culling_report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf8')
    data=complete_selection(output_dir,paths,report,sources,method='photo_cull',stage=stage)
    return {**data,
            'detail': f'选片建议 {len(chosen)}/{len(rows)} 张，近重复组 {len(groups)} 个；仅技术质量建议，不判断审美或闭眼。'}
