"""PhotoRecipeLab: offline processing + optional Wikimedia Commons reference search."""
from __future__ import annotations

import asyncio
import html
import json
import math
import os
import platform
import re
import shutil
import threading
import time
import tempfile
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Annotated, Any
from html.parser import HTMLParser
from pathlib import Path
from contextlib import asynccontextmanager
from urllib.error import URLError
from urllib.parse import urlencode, urlparse
from urllib.request import Request, urlopen

from fastapi import FastAPI, File, Form, HTTPException, UploadFile, Request
from fastapi.responses import FileResponse, Response, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from PIL import Image, ImageOps

from .asset_store import AssetStore
from .progress import progress_detail, job_event
from .job_history import JobHistory, read_saved_job, summary as job_summary
from .catalog import get_catalog
from .parameters import get_parameter_schema
from .performance import PROFILES, device_capabilities, apply_performance_mode
from .demo import SUPPORTED, create_demo
from .task_control import WorkflowCancelled, checkpoint, task_context
from .operations import IMAGE_EXTENSIONS, RAW_EXTENSIONS, WORKFLOWS, run_workflow, WorkflowError, validate_parameters, read_image, colmap_binary

ROOT = Path(os.environ.get('PRL_WORKSPACE', './workspace')).resolve()
UPLOADED, OUTPUTS, LIBRARY = (ROOT / f for f in ('uploads', 'outputs', 'library'))
for folder in (UPLOADED, OUTPUTS, LIBRARY):
    folder.mkdir(parents=True, exist_ok=True)
JOBS: dict[str, dict] = {}
FUTURES: dict[str, Any] = {}
SETS: dict[str, dict] = {}
MUTEX = threading.RLock()
PREVIEW_MUTEX = threading.Lock()
EXECUTOR = ThreadPoolExecutor(max_workers=1)
MAX_BYTES_PER_FILE = 200 * 1024 * 1024
MAX_FILES = 600
TOKEN_RE = re.compile(r'^[a-f0-9]{16}$')
JOB_HISTORY = JobHistory(TOKEN_RE)
ASSETS = AssetStore(ROOT)
from .edit_preview import PreviewService
EDIT_PREVIEWS = PreviewService(ROOT / 'cache' / 'edit-previews')
from .model_manager import ModelManager
MODELS = ModelManager(ROOT / 'private' / 'models')
from .sample_installer import SampleInstaller
SAMPLES = SampleInstaller()

@asynccontextmanager
async def lifespan(app):
    yield
    # Request cooperative cancellation before shutting down preview/model work;
    # Siril's polling loop observes the same checkpoint and reaps its subprocess.
    with MUTEX:
        for job, state in JOBS.items():
            if state['status'] in {'queued', 'running'}:
                future = FUTURES.get(job)
                if future and future.cancel():
                    _update(job, status='cancelled', progress='退出时停止排队任务')
                else:
                    _update(job, cancel_requested=True, progress='正在退出，停止计算')
    EDIT_PREVIEWS.close()
    MODELS.close()
    SAMPLES.close()


app = FastAPI(lifespan=lifespan, title='PhotoStudio', version='1.2.0a1', docs_url='/api/docs')


@app.middleware('http')
async def block_cross_site_mutations(request: Request, call_next):
    """Reject cross-site browser writes to the loopback-only local workstation.

    Browser CORS is not a CSRF control; other sites can submit HTML forms
    to loopback addresses. CLI clients without Origin remain supported.
    """
    if request.method in {'POST', 'PUT', 'PATCH', 'DELETE'}:
        origin = request.headers.get('origin', '')
        if origin:
            parsed = urlparse(origin)
            if parsed.scheme not in {'http', 'https'} or parsed.hostname not in {'localhost', '127.0.0.1', '::1'}:
                return JSONResponse(status_code=403, content={'detail': '本地服务不接受其他网站发起的写入请求'})
        if request.headers.get('sec-fetch-site', '') == 'cross-site':
            return JSONResponse(status_code=403, content={'detail': '拒绝跨站调用本地处理引擎'})
    return await call_next(request)

STUDIO_ROOT = Path(os.environ.get('PRL_STUDIO_ROOT', str(Path(__file__).resolve().parents[3] / 'apps' / 'studio-web'))).resolve()


@app.middleware('http')
async def revalidate_application_sources(request: Request, call_next):
    response = await call_next(request)
    if request.url.path in {'/', '/legacy'} or (
        request.url.path.startswith('/studio-assets/src/') and request.url.path.endswith(('.js', '.css'))
    ):
        response.headers['Cache-Control'] = 'no-cache'
    return response


if STUDIO_ROOT.is_dir():
    app.mount('/studio-assets', StaticFiles(directory=str(STUDIO_ROOT)), name='studio-assets')
app.mount('/static', StaticFiles(directory=str(Path(__file__).parent / 'static')), name='static')
app.mount('/outputs', StaticFiles(directory=str(OUTPUTS)), name='outputs')
app.mount('/library', StaticFiles(directory=str(LIBRARY)), name='library')


@app.get('/')
def index():
    if STUDIO_ROOT.is_dir():
        return FileResponse(STUDIO_ROOT / 'index.html')
    return FileResponse(Path(__file__).parent / 'static' / 'studio.html')


@app.get('/legacy')
def legacy_studio():
    return FileResponse(Path(__file__).parent / 'static' / 'studio.html')


def _example_catalog():
    manifest = STUDIO_ROOT / 'assets' / 'examples' / 'manifest.json'
    if not manifest.is_file():
        return []
    return json.loads(manifest.read_text(encoding='utf8'))['items']



@app.get('/api/sample-packs')
def sample_pack_catalog():
    return SAMPLES.catalog()


@app.get('/api/sample-packs/{pack_id}/preview')
def sample_pack_preview(pack_id: str):
    from . import sample_packs
    pack=sample_packs.entry(pack_id)
    if not sample_packs.installed(pack):
        raise HTTPException(409,'请先下载此示例的原始序列')
    frame=pack['files'][0]
    return _preview_file(sample_packs.folder(pack)/frame['name'],ROOT/'cache'/'sample-previews',frame['sha256'],850,False)


@app.get('/api/algorithm-examples')
def algorithm_example_catalog():
    from . import sample_packs
    data=sample_packs.algorithm_examples()
    return {**data,'items':[{**e,'installed':sample_packs.installed(sample_packs.entry(e['pack_id'])),
                            'requirements':sample_packs.requirements(sample_packs.entry(e['pack_id']),e['method'],e.get('settings',{}).get('parameters'))} for e in data['items']]}


@app.post('/api/algorithm-examples/{method}/import')
def import_algorithm_example(method: str):
    from . import sample_packs
    example=next((e for e in sample_packs.algorithm_examples()['items'] if e['method']==method),None)
    if example is None:
        raise HTTPException(404,'此算法示例不存在')
    result=sample_packs.import_pack(example['pack_id'],ASSETS,_inspect_one,selection=example['files'])
    batch=ASSETS.batch([i['id'] for i in result['items']])
    return {**result,'batch_id':batch['batch_id'],'recipe':example}


@app.get('/api/sample-packs/installations')
def sample_installation_status():
    return SAMPLES.statuses()


@app.post('/api/sample-packs/{pack_id}/install')
def install_sample_pack(pack_id: str):
    return SAMPLES.install(pack_id)


@app.post('/api/sample-packs/{pack_id}/pause')
def pause_sample_pack(pack_id: str):
    return SAMPLES.pause(pack_id)


@app.post('/api/sample-packs/{pack_id}/import')
def import_sample_pack(pack_id: str):
    from .sample_packs import import_pack
    return import_pack(pack_id,ASSETS,_inspect_one)


@app.get('/api/examples')
def examples():
    return {'items':[{**item, 'poster_url':'/studio-assets/assets/examples/' + item['poster'],
                      'download_url':'/studio-assets/assets/examples/' + item['file']} for item in _example_catalog()]}


@app.post('/api/examples/{example_id}/import')
def import_example(example_id: str):
    example = next((item for item in _example_catalog() if item['id'] == example_id), None)
    if not example:
        raise HTTPException(404, '示例不存在')
    path = STUDIO_ROOT / 'assets' / 'examples' / example['file']
    item = ASSETS.add(path, example['file'], 'example:' + example_id, 'example:' + example_id)
    item = ASSETS.detail(item['id'], _inspect_one)
    ASSETS.trash([item['id']], False)
    return {'item':dict(item, trashed=0), 'example':example}


@app.get('/api/workflows')
def workflows():
    return [{'id': k, 'name': v['label'], 'min': v['min']} for k, v in WORKFLOWS.items()]


@app.get('/api/catalog')
def catalog():
    return get_catalog()


@app.get('/api/parameters')
def parameter_contract():
    return {'schema_version': '1.1', 'methods': get_parameter_schema()}


@app.get('/api/edit/schema')
def edit_contract():
    from .parameters import get_edit_schema
    return get_edit_schema()


@app.get('/api/performance')
def performance_information():
    return device_capabilities()


@app.get('/api/cache')
def decoded_cache_status():
    from .geometry_cache import cache_stats
    from .decode_cache import stats
    from .precision import LinearDecodeCache
    root = ROOT / 'cache' / 'decoded8'
    return {'decoded8': stats(root), 'geometry': cache_stats(ROOT / 'cache' / 'registered'), 'linear16': {
        'frames': len(list((ROOT / 'cache' / 'linear16').glob('*.npy'))) if (ROOT / 'cache' / 'linear16').exists() else 0,
        'location': 'private-local-cache'}}


@app.delete('/api/cache')
def clear_decode_cache():
    from .decode_cache import stats
    # Jobs run in a singleton worker; disallow deletion while a job can still read it.
    with MUTEX:
        if any(item.get('status') in {'queued','running'} for item in JOBS.values()):
            raise HTTPException(409, '任务执行中，请稍后清理缓存')
    for root in [ROOT / 'cache' / 'decoded8', ROOT / 'cache' / 'linear16', ROOT / 'cache' / 'registered']:
        if root.is_dir():
            shutil.rmtree(root)
    return {'cleared': True, 'decoded8': stats(ROOT / 'cache' / 'decoded8')}


@app.get('/api/system')
def system():
    try:
        import rawpy  # type: ignore
        raw = True
    except ImportError:
        raw = False
    return {'application':'PhotoStudio', 'version':'1.2.0a1',
            'workspace_id': ASSETS.workspace_id,
            'desktop_session':os.environ.get('PRL_DESKTOP_SESSION', ''),
            'platform': platform.system(), 'machine': platform.machine(),
            'raw': raw, 'colmap': bool(colmap_binary()),
            'mac_m_series': platform.system() == 'Darwin' and platform.machine() == 'arm64',
            'max_file_mb': MAX_BYTES_PER_FILE // 1024**2,
            'precision_16bit': {'raw_requires_optional_rawpy': True,
                                'raw_available': raw, 'linear_tiff16_available': True,
                                'fully_colour_managed': False, 'develop_colour_pipeline':'linear-sRGB-float32 / LittleCMS RGB float / embedded sRGB export'}}


def _new_id():
    return uuid.uuid4().hex[:16]


def _validate_token(token: str):
    if not TOKEN_RE.fullmatch(token):
        raise HTTPException(404, '没有找到这批素材')
    return token


async def _save_files(files: list[UploadFile]) -> dict:
    if not 1 <= len(files) <= MAX_FILES:
        raise HTTPException(400, f'一次最多 {MAX_FILES} 张')
    token = _new_id()
    folder = UPLOADED / token
    folder.mkdir(parents=True)
    stored: list[Path] = []
    try:
        for i, photo in enumerate(files):
            original = Path(photo.filename or '').name
            if Path(original).suffix.lower() not in IMAGE_EXTENSIONS:
                raise HTTPException(400, f'暂不支持：{original}')
            safe = re.sub(r'[^\w.\-]', '_', original, flags=re.UNICODE)[:110] or 'untitled.jpg'
            dest = folder / f'{i:04d}_{safe}'
            length = 0
            with dest.open('wb') as target:
                while content := await photo.read(1024 * 1024):
                    length += len(content)
                    if length > MAX_BYTES_PER_FILE:
                        raise HTTPException(413, f'单张文件超过 200 MB：{original}')
                    target.write(content)
            stored.append(dest)
    except Exception:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    with MUTEX:
        SETS[token] = {'paths': stored, 'kind': 'upload'}
    return {'batch_id': token, 'count': len(stored), 'names': [p.name.split('_',1)[-1] for p in stored]}


@app.post('/api/import')
async def upload(files: list[UploadFile] = File(...)):
    return await _save_files(files)


@app.post('/api/demo/{method}')
def demo(method: str):
    if method not in SUPPORTED:
        raise HTTPException(404, '暂无这一玩法的内置练习素材')
    token = _new_id()
    folder = UPLOADED / token
    paths = create_demo(method, folder)
    with MUTEX:
        SETS[token] = {'paths': paths, 'kind': 'synthetic'}
    return {'batch_id': token, 'count': len(paths), 'names': [p.name for p in paths], 'demo': True}


def _get_batch(token: str) -> dict:
    _validate_token(token)
    with MUTEX:
        item = SETS.get(token)
    if item:
        return item
    durable = ASSETS.resolve_batch(token)
    if durable:
        return durable
    # Working set lookup after server restart: only previously staged own directories.
    folder = UPLOADED / token
    if folder.is_dir():
        paths = sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXTENSIONS)
        if paths:
            receipt = folder / 'preparation.json'
            if receipt.is_file():
                try:
                    return {'paths': paths, 'kind': 'prepared', 'preparation': json.loads(receipt.read_text(encoding='utf8'))}
                except (OSError, ValueError):
                    raise HTTPException(409, '已确认批次记录损坏，请重新确认阶段')
            return {'paths': paths, 'kind': 'upload'}
    raise HTTPException(404, '素材已失效，请重新导入')


def _inspect_one(p: Path) -> dict:
    result = {'name': p.name.split('_', 1)[-1], 'type': p.suffix.lower().lstrip('.'),
              'bytes': p.stat().st_size}
    if p.suffix.lower() in {'.fits','.fit','.fts'}:
        try:
            from .editing import fits_metadata
            return {**result, **fits_metadata(p)}
        except Exception as exc:
            return {**result, 'invalid':True, 'reason':str(exc)}
    if p.suffix.lower() in RAW_EXTENSIONS:
        result['raw'] = True
        try:
            import rawpy
            with rawpy.imread(str(p)) as raw:
                result.update(width=raw.sizes.width, height=raw.sizes.height, source_bit_depth=math.ceil(math.log2(raw.white_level + 1)))
        except Exception as exc:
            return {**result, 'invalid':True, 'reason':f'RAW 无法读取：{exc}'}
        # EXIF can be read without demosaicing on supported RAW containers.

    try:
        with Image.open(p) as im:
            if not result.get('raw'):
                result['width'], result['height'] = ImageOps.exif_transpose(im).size
            if p.suffix.lower() in {'.tif','.tiff'}:
                bits=im.tag_v2.get(258, ())
                if bits:
                    result['source_bit_depth']=max(int(b) for b in bits)
            result.setdefault('source_bit_depth', 16 if '16' in im.mode else 8)
            exif = dict(im.getexif())
            try:
                exif.update(im.getexif().get_ifd(34665))
            except Exception:
                pass
            for tag, key in [(271,'make'),(272,'camera'),(42036,'lens'),(34855,'iso'),(37386,'focal_length'),(33437,'aperture')]:
                if exif.get(tag) is not None:
                    value = exif[tag]
                    result[key] = str(value) if isinstance(value, (str, bytes)) else float(value)
            exp = exif.get(33434)
            ev = exif.get(37380)
            shot = exif.get(36867) or exif.get(306)
            if exp is not None:
                try:
                    result['exposure_time'] = round(float(exp), 7)
                except (ValueError, TypeError, ZeroDivisionError):
                    pass
            if ev is not None:
                try:
                    result['exposure_bias'] = round(float(ev), 2)
                except (ValueError, TypeError):
                    pass
            if shot:
                result['datetime'] = str(shot)
    except Exception:
        if not result.get('raw'):
            result['invalid'] = True
    return result


@app.get('/api/import/{batch_id}')
def batch_information(batch_id: str):
    batch = _get_batch(batch_id)
    paths = batch['paths']
    ids = batch.get('asset_ids')
    if ids is None:
        ids = [ASSETS.add(p, p.name.split('_', 1)[-1], 'previous-import',
                         str(p.relative_to(UPLOADED)))['id'] for p in paths]
    return {'batch_id':batch_id, 'count':len(paths), 'asset_ids':ids,
            'names':batch.get('names') or [p.name.split('_', 1)[-1] for p in paths],
            'annotations':batch.get('annotations', [])}


@app.get('/api/import/{batch_id}/preview/{index}')
def preview(batch_id: str, index: int, edge: int = 850, linear: bool = False):
    paths = _get_batch(batch_id)['paths']
    if not 0 <= index < len(paths):
        raise HTTPException(404, '没有这张预览')
    if not 160 <= edge <= 3200:
        raise HTTPException(400, '预览尺寸应为 160–3200 px')
    return _preview_file(paths[index], UPLOADED / batch_id / 'previews', str(index), edge, linear)


def _preview_file(photo, folder, key, edge, linear):
    # Always produce a bounded preview, including JPEGs, to avoid decoding
    # dozens of full-resolution photos in the browser's filmstrip.
    import cv2
    from .decode_cache import CACHE_VERSION
    folder.mkdir(parents=True, exist_ok=True)
    transfer = 'linear-srgb-v1' if linear else CACHE_VERSION
    target = folder / f'{key}-{edge}-{transfer}.jpg'
    if not target.is_file():
        # A filmstrip may request several RAW decodes at once. Serialize new
        # previews so their full-resolution decode buffers do not accumulate.
        with PREVIEW_MUTEX:
            if not target.is_file():
                try:
                    if linear:
                        from .precision import read_linear16, _linear_to_srgb8
                        image, _ = read_linear16(photo, edge, assume_linear_tiff=True)
                        image = _linear_to_srgb8(image)
                    else:
                        image = read_image(photo, edge)
                    temporary = target.with_name(target.stem + '.tmp.jpg')
                    from .image_io import imwrite
                    if not imwrite(temporary, image, [cv2.IMWRITE_JPEG_QUALITY, 85]):
                        raise ValueError('无法生成缩略图')
                    temporary.replace(target)
                except Exception as exc:
                    raise HTTPException(422, f'暂时无法预览此文件：{type(exc).__name__}') from exc
    return FileResponse(target, media_type='image/jpeg')


@app.get('/api/import/{batch_id}/check')
def check(batch_id: str, method: str = 'hdr_fusion', parameters: str | None = None):
    if method not in WORKFLOWS:
        raise HTTPException(400, '没有这个处理模块')
    try:
        checked_parameters = validate_parameters(method, json.loads(parameters) if parameters else {})
    except (ValueError, TypeError, WorkflowError) as exc:
        raise HTTPException(400, str(exc)) from exc
    from .processing_policy import geometry_settings, processing_plan
    batch = _get_batch(batch_id)
    paths = batch['paths']
    meta = ([ASSETS.detail(asset_id, _inspect_one) for asset_id in batch['asset_ids']]
            if batch.get('asset_ids') else [_inspect_one(p) for p in paths])
    notes = []
    errors = []
    if len(paths) < WORKFLOWS[method]['min']:
        errors.append(f'需要至少 {WORKFLOWS[method]["min"]} 张，目前只有 {len(paths)} 张')
    if method=='min':
        if checked_parameters.get('dark_robust','off')!='off' and len(paths)<3:
            errors.append('第二暗值或空间孤立暗点保护至少需要三张照片')
        notes.append('暗值秩差不是冷像素证明；第二暗值会减弱真实暗色运动，孤立模式仍需检查细小暗点和实际替换图')
    if method in {'develop','clahe','astro_stretch','channel_align','deblur','super_resolution'} and len(paths) != 1:
        errors.append('此模块每次处理一张照片，请仅选择当前照片')
    if any(d.get('invalid') for d in meta):
        errors.append('部分文件无法读取，请移除损坏照片')
    sizes = {(d['width'], d['height']) for d in meta if 'width' in d}
    linear_stretch = method == 'astro_stretch' and all(
        p.suffix.lower() in RAW_EXTENSIONS | {'.fits','.fit','.fts','.tif','.tiff'} for p in paths)
    if len(sizes)>1 and method in {'hdr_fusion','focus','moon','median','average','max','min','denoise','motion_trail','gradient_blend','timeslice','timelapse','deflicker'}:
        ratios = [w/h for w,h in sizes]
        import statistics
        r = statistics.median(ratios)
        if any(abs(v/r-1)>.04 for v in ratios):
            errors.append('照片长宽比差异过大（超过 4%）；请先统一构图再导入')
        else:
            notes.append('检测到尺寸不一致；可使用自动尺寸匹配进行等比例缩放与少量居中裁切')
    if not linear_stretch and method not in {'precision_average','develop','astro_stack','super_resolution'} and any(d.get('source_bit_depth',8)>8 for d in meta):
        notes.append('注意：普通处理模式会转换 16 位 TIFF 至 8 位工作图像；如需保留精度请选独立高位深模式')
    raw_count = sum(d.get('raw', False) for d in meta)
    if method == 'precision_average':
        bad = [p.name for p in paths if p.suffix.lower() not in RAW_EXTENSIONS | {'.tif','.tiff'}]
        if bad:
            errors.append('高精度模式不接受 JPEG/PNG 等 8 位输入；不允许伪造原始位深')
        for source in paths:
            if source.suffix.lower() in {'.tif','.tiff'}:
                try:
                    with Image.open(source) as im:
                        bits=im.tag_v2.get(258, ())
                        if not bits or any(int(b)!=16 for b in bits) or len(bits)!=3:
                            errors.append(f'{source.name}: 需要三通道 16 位 TIFF')
                        if im.info.get('icc_profile'):
                            errors.append(f'{source.name}: 输入含 ICC；当前模式无法证明它是线性光数据')
                except Exception:
                    errors.append(f'{source.name}: 无法解析 TIFF 位深')
        try:
            import rawpy
        except ImportError:
            if any(p.suffix.lower() in RAW_EXTENSIONS for p in paths):
                errors.append('该模式需要安装 rawpy 才能读取 16 位 RAW')
        notes.append('高精度默认不自动对齐；如为轻微手持位移，可在处理参数中主动开启「16 位平移配准」并检查诊断报告；不支持透视/视差；线性 TIFF 仍需明确确认')
    if raw_count:
        notes.append(f'{raw_count} 张 RAW：'+('16 位线性解码' if linear_stretch or method in {'precision_average','develop','astro_stack','super_resolution'} else '8 位计算路径'))
        if any(d.get('invalid') for d in meta if not d.get('raw')):
            errors.append('部分图像读取失败')
    if method == 'astro_stretch':
        if not linear_stretch and checked_parameters.get('astro_denoise_strength',0) > 0:
            errors.append('线性天文降噪需要 RAW、FITS 或已确认编码的 TIFF；JPEG/PNG 请将线性降噪强度设为 0')
        if linear_stretch:
            notes.append('32 位线性浮点处理，16 位 sRGB TIFF 导出；背景修正与降噪 FITS 分别保留，检查后可从原始线性输入重做')
    if method == 'super_resolution':
        from .resolution import model_status
        status = model_status()
        if checked_parameters.get('sr_strength', .9) > 0 and checked_parameters.get('sr_stage') != 'prepare':
            if not status['runtime_installed']:
                errors.append('缺少 torch 超分辨率运行时')
            scale = int(checked_parameters.get('sr_scale', '2'))
            if not any(item['installed'] and item['scale'] == scale for item in status['items']):
                errors.append(f'尚未安装 EDSR {scale}× 超分辨率权重')
        if any(p.suffix.lower() in {'.fits','.fit','.fts'} for p in paths):
            errors.append('请先将 FITS 校准和拉伸为显示用 TIFF')
        notes.append('放大已限制输入边长后的照片；原尺寸处理使用 max_edge=0；输出上限 100 MP，检查文字与重复纹理')
    if method=='deblur' and checked_parameters.get('mode')=='restormer':
        from .blind_restoration import model_status
        status=model_status()
        if checked_parameters.get('strength',.65)>0:
            if not status['runtime_installed']:errors.append('缺少 torch 盲去模糊运行时')
            if not status['items'][0]['installed']:errors.append('尚未安装 Restormer 盲去模糊权重')
        notes.append('Restormer 使用近似分块注意力；上下文边长影响结果，先检查原尺寸颜色、文字、纹理与接缝')
    if method=='moon' and checked_parameters.get('moon_backend')=='pss':
        from .lunar_pss import require_pss
        try:require_pss()
        except ValueError as exc:errors.append(str(exc))
        notes.append('PSS 自行执行全局和局部几何并可能额外裁边；输入为显示域8位，输出16位候选，无内部贡献图，请先预览检查')
    if method == 'motion_trail' and checked_parameters.get('motion_selection') == 'sam2':
        from .motion_video import verified_sam2
        try:verified_sam2()
        except ValueError as exc:errors.append(str(exc))
        notes.append('SAM2 在 CPU 上分割连续同一主体；先确认配准和裁切坐标，再逐帧检查掩膜；无需安装 DINO')
    if method == 'hdr_fusion':
        biases = {d['exposure_bias'] for d in meta if 'exposure_bias' in d}
        times = {d['exposure_time'] for d in meta if 'exposure_time' in d}
        if len(biases) <= 1 and len(times) <= 1:
            notes.append('未检测到明确的曝光变化：请确认这是同场景不同曝光的照片')
    if method in ('focus','moon'):
        notes.append('主体移动或焦点呼吸会影响合成，请检查细节边缘')
    if method == 'colmap3d':
        if not colmap_binary() and checked_parameters.get('colmap_stage')!='preview':
            errors.append('缺少 COLMAP；Mac 可用 brew install colmap 安装')
        notes.append('预览只冻结视角与相机信息，确认后才运行COLMAP；保留真实视差，不执行二维配准或裁切。最终输出稀疏点云与相机位姿')
    if method == 'spin360':
        notes.append('360° 是交互照片序列：无法仅凭图像相似度证明真实一整圈覆盖；输出会检查疑似重复、漏拍、曝光跳变')
    if method in ('timeslice','timelapse'):
        notes.append('按所选文件顺序处理；可指定自然文件名或 EXIF 顺序')
    if method != 'precision_average':
        if method not in {'develop','max','astro_stack','photo_cull','frame_select','clahe','deblur','astro_stretch','channel_align','super_resolution'}:
            notes.append('配准检查会评估重叠区域与可用纹理')
    suggested_align, suggested_crop, suggested_size = geometry_settings(method)
    plan = processing_plan(method, checked_parameters)
    notes.append(plan['inspection'])
    return {'batch_id': batch_id, 'method': method, 'count': len(meta), 'files': meta[:50],
            'errors': errors, 'warnings': notes, 'ready': not errors,
            'synthetic': batch['kind'] in {'synthetic','synthetic_reference'}, 'prepared': batch['kind'] == 'prepared',
            'processing_plan': plan,
            'defaults': {'auto_align': suggested_align, 'auto_crop': suggested_crop, 'size_match': suggested_size}}


def _job_log(job: str, message: str) -> None:
    moment = datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')
    with (OUTPUTS / job / 'process.log').open('a', encoding='utf8') as stream:
        stream.write(f'[{moment}] {message}\n')


def _update(job: str, **changes):
    with MUTEX:
        if changes.get('status') in {'running', 'finished'} and (
                JOBS[job].get('cancel_requested') or JOBS[job]['status'] == 'cancelled'):
            raise WorkflowCancelled('用户取消任务')
        JOBS[job].update(changes)
        JOBS[job]['revision'] = JOBS[job].get('revision', 0) + 1
        JOBS[job]['progress_detail'] = progress_detail(JOBS[job]['status'], JOBS[job].get('progress', ''))
        payload = json.dumps(JOBS[job], ensure_ascii=False, indent=2)
        target = OUTPUTS / job / 'job.json'
        temp = target.with_suffix('.json.tmp')
        temp.write_text(payload, encoding='utf8')
        temp.replace(target)
        if changes.get('progress'):
            _job_log(job, changes['progress'])


def _job_checkpoint(job: str, message=None):
    with MUTEX:
        if JOBS[job].get('cancel_requested'):
            raise WorkflowCancelled('用户取消任务')
        if message:
            _update(job, progress=message)


def _finish_cancel(job: str):
    # The worker has unwound its scratch contexts before removing products.
    for path in (OUTPUTS / job).iterdir():
        if path.name not in {'job.json', 'process.log'}:
            if path.is_dir():
                shutil.rmtree(path)
            else:
                path.unlink(missing_ok=True)
    _update(job, status='cancelled', progress='已取消', result=None,
            finished_at=datetime.now(timezone.utc).isoformat())


def _execute(job: str, method: str, files: list[Path], settings: dict):
    with MUTEX:
        if JOBS[job]['status'] == 'cancelled':
            return
    try:
        _update(job, status='running', progress='开始处理', started_at=datetime.now(timezone.utc).isoformat())
        wall_start = time.perf_counter()
        output = OUTPUTS / job
        profile = apply_performance_mode(settings.get('performance_mode', 'auto'))
        algorithm_settings = {k: v for k, v in settings.items() if k not in {'performance_mode','scene','preparation'}}
        from .decode_cache import cache_context
        with task_context(lambda message: _job_checkpoint(job, message)), cache_context(ROOT / 'cache' / 'decoded8'):
            if settings.get('preparation'):
                review_state = _verify_reviewed_batch({'paths':files,'preparation':settings['preparation']})
                if method == 'focus':
                    # Use the approved pose, including exclusions and legacy
                    # receipts that did not store the reference themselves.
                    algorithm_settings['geometry_reference_index'] = review_state.get(
                        'prepared_reference_index', review_state['geometry']['reference_index'])
            scene = settings.get('scene')
            analysis = None
            if scene:
                from .scenes import analyze, save_report
                analysis = analyze(files, method, scene['id'], algorithm_settings['parameters'])
                save_report(analysis, output)
                algorithm_settings['parameters'] = analysis['parameters']
                _update(job, analysis=analysis)
            if scene and scene.get('analysis_only'):
                data = {'outputs':['scene_analysis.json'],'analysis':analysis,'method':method,'inputs':len(files)}
            else:
                if method == 'develop' and analysis:
                    recipe = dict(algorithm_settings.get('edit_recipe') or {})
                    proposed = next((r['value'] for r in analysis['reasons'] if r['parameter']=='exposure'),0)
                    if 'exposure' not in scene.get('manual_edit_keys',[]):
                        recipe['adjustments'] = {**recipe.get('adjustments',{}),'exposure':proposed}
                    algorithm_settings['edit_recipe'] = recipe
                data = run_workflow(method, files, output, **algorithm_settings, log=lambda msg: _update(job, progress=msg))
                if analysis:
                    data['analysis']=analysis
                    data['outputs'].append('scene_analysis.json')
            checkpoint()
        if settings.get('preparation'):
            data['preparation'] = settings['preparation']
        data['device_execution'] = {**profile, **({'backend': data['execution_backend']} if data.get('execution_backend') else {})}
        data['elapsed_seconds'] = round(time.perf_counter() - wall_start, 3)
        manifest = output / 'manifest.json'
        if manifest.is_file():
            manifest.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf8')
        data['outputs'] = [{'name': f, 'url': f'/outputs/{job}/{f}'} for f in data['outputs']]
        _update(job, status='finished', progress='处理完成', finished_at=datetime.now(timezone.utc).isoformat(), result=data)
    except WorkflowCancelled:
        _finish_cancel(job)
    except Exception as exc:
        if JOBS[job].get('cancel_requested'):
            _finish_cancel(job)
        else:
            _update(job, status='failed', progress='处理失败', finished_at=datetime.now(timezone.utc).isoformat(), error=str(exc))
    finally:
        with MUTEX:
            FUTURES.pop(job, None)


def _start(method: str, paths: list[Path], max_edge: int, fps: int,
           auto_align: bool | None = None, auto_crop: bool | None = None, size_match: bool = True,
           parameters: dict | None = None, batch_id: str = '', performance_mode: str = 'auto', context: dict | None = None,
           edit_recipe: dict | None = None, scene: dict | None = None, astro_options: dict | None = None):
    if method not in WORKFLOWS:
        raise HTTPException(400, '未知处理模块')
    if performance_mode not in PROFILES:
        raise HTTPException(400, '未知设备计算策略')
    if not (0 <= max_edge <= 12000 and 1 <= fps <= 60):
        raise HTTPException(400, '分辨率或帧率无效')
    if not WORKFLOWS[method]['min'] <= len(paths) <= MAX_FILES:
        raise HTTPException(400, f'至少需要 {WORKFLOWS[method]["min"]} 张素材')
    if method in {'develop','clahe','astro_stretch','channel_align','deblur','super_resolution'} and len(paths) != 1:
        raise HTTPException(400, '此模块每次处理一张照片，请仅选择当前照片')
    if method == 'precision_average' and len(paths) > 200:
        raise HTTPException(400, '16 位高精度平均暂不支持超过 200 张照片')
    try:
        parameters = validate_parameters(method, parameters or {})
    except WorkflowError as exc:
        raise HTTPException(400, str(exc)) from exc
    if method == 'precision_average' and (auto_align or auto_crop) and parameters.get('precision_align','off') == 'off':
        raise HTTPException(400, '高位深处理请关闭自动对齐/裁切，或明确开启 16 位平移配准')
    from .processing_policy import geometry_settings
    auto_align, auto_crop, size_match = geometry_settings(method, auto_align, auto_crop, size_match)
    preparation = None
    if batch_id:
        batch = _get_batch(batch_id)
        preparation = batch.get('preparation')
        if preparation:
            from .review_workflow import METHODS
            if method not in METHODS:
                raise HTTPException(400, '当前模块需要原始素材，不能使用已转换为 8 位的配准批次')
            if preparation.get('method') and preparation['method'] != method:
                raise HTTPException(409, '已确认准备批次属于另一处理模块，请从原片为当前模块重新准备')
            if max_edge != preparation['max_edge']:
                raise HTTPException(409, '输出分辨率与已确认阶段不同，请按新分辨率重新配准')
            if auto_align or auto_crop:
                # None defaults above normally enable these. Reviewed batches
                # always carry their approved geometry, regardless of defaults.
                auto_align, auto_crop = False, False
            size_match = False
            _verify_reviewed_batch(batch)
            if method=='denoise' and 'selected_frames' in preparation and parameters.get('denoise_reference_frame',-1)==-1:
                # Exclusions can move the reference away from the middle of the
                # retained list. Automatic fusion should protect that same pose.
                parameters={**parameters,'denoise_reference_frame':preparation['reference_index']}
            if preparation.get('sequence_order'):
                if parameters.get('sequence_order', 'import') != preparation['sequence_order']:
                    raise HTTPException(409, '时间顺序与已确认阶段不同，请重新准备')
                parameters = {**parameters, 'sequence_order': 'import'}
    settings = {'max_edge': max_edge, 'fps': fps, 'auto_align': bool(auto_align),
                'auto_crop': bool(auto_crop), 'size_match': bool(size_match), 'parameters': parameters,
                'performance_mode': performance_mode}
    if preparation:
        settings['preparation'] = preparation
    manual_edit_keys=list((edit_recipe or {}).get('adjustments',{}))
    if edit_recipe is not None or method == 'develop':
        from .editing import validate_recipe
        try: settings['edit_recipe'] = validate_recipe(edit_recipe)
        except WorkflowError as exc: raise HTTPException(400,str(exc)) from exc
    if astro_options is not None or method=='astro_stack':
        from .astronomy import validate_options
        try:settings['astro_options']=validate_options(astro_options,len(paths))
        except WorkflowError as exc:raise HTTPException(400,str(exc)) from exc
    if scene:
        from .scenes import scene_for
        if scene.get('id') != scene_for(method):
            raise HTTPException(400, '当前模块与场景不匹配')
        settings['scene'] = {**scene,'manual_edit_keys':scene.get('manual_edit_keys',manual_edit_keys)}
    job = _new_id()
    (OUTPUTS / job).mkdir(parents=True, exist_ok=True)
    with MUTEX:
        JOBS[job] = {'id': job, 'method': method, 'name': WORKFLOWS[method]['label'],
                     'status': 'queued', 'progress': '已加入队列', 'count': len(paths),
                     'created_at': datetime.now(timezone.utc).isoformat(),
                     'batch_id': batch_id, 'settings': settings, **(context or {})}
    _update(job)
    with MUTEX:
        future = EXECUTOR.submit(_execute, job, method, paths, settings)
        FUTURES[job] = future
    return {'job_id': job, 'status': 'queued'}


class TaskContext(BaseModel):
    client_task_id: str = Field(default='', max_length=80)
    task_name: str = Field(default='', max_length=80)
    run_number: int = Field(default=1, ge=1, le=1_000_000)

    def context(self):
        return self.model_dump(include={'client_task_id', 'task_name', 'run_number'})


class PreprocessRequest(TaskContext):
    batch_id: str
    max_edge: int = 1600
    algorithm: str = 'auto'
    auto_crop: bool = True
    size_match: bool = True


class ReviewRequest(TaskContext):
    batch_id: str
    method: str | None = None
    max_edge: int = Field(default=1600, ge=0, le=12000)
    algorithm: str = 'auto'
    size_match: bool = True
    reference_index: int | None = Field(default=None, ge=0)
    local_refine: bool = False
    parameters: dict[str, Any] = {}


class ReviewConfirmation(BaseModel):
    revision: int = Field(ge=1)
    stage: str
    accept_warnings: bool = False


class ReviewCrop(BaseModel):
    revision: int = Field(ge=1)
    rect: list[Annotated[int, Field(strict=True)]] = Field(min_length=4, max_length=4)


class ReviewFrames(BaseModel):
    revision: int = Field(ge=1)
    keep_frames: list[Annotated[int, Field(strict=True)]] = Field(min_length=2, max_length=600)


def _review_state(job):
    from .review_workflow import load_state
    item = _saved_job(job)
    if item.get('method') != 'review_registration':
        raise HTTPException(404, '阶段流程不存在')
    if item['status'] != 'finished':
        raise HTTPException(409, '请等待当前阶段完成；失败或取消后需要重新创建流程')
    try:
        return item, load_state(OUTPUTS/job)
    except WorkflowError as exc:
        raise HTTPException(409, str(exc)) from exc


def _verify_reviewed_batch(batch):
    from .review_workflow import load_state, verify, fingerprints
    receipt = batch['preparation']
    try:
        job = receipt['review_id']
        _validate_token(job)
        item, state = _review_state(job)
        if state['stage'] != 'approved' or state['revision'] != receipt['revision']:
            raise WorkflowError('阶段确认记录已失效，请重新创建流程')
        original = _get_batch(item['batch_id'])['paths']
        verify(OUTPUTS/job, original, state, cropped=True)
        if fingerprints(batch['paths']) != state['cropped_hashes']:
            raise WorkflowError('已确认批次已改变，请重新确认')
    except (OSError, KeyError, ValueError, WorkflowError) as exc:
        raise HTTPException(409, str(exc)) from exc
    return state


def _execute_review(job, paths, settings, crop_state=None, rect=None):
    try:
        with MUTEX:
            if JOBS[job]['status'] == 'cancelled':
                return
        _update(job, status='running', progress='处理待确认阶段')
        from . import review_workflow
        with task_context(lambda message: _job_checkpoint(job, message)):
            if crop_state is None:
                result = review_workflow.register(paths, OUTPUTS/job, settings)
            else:
                result = review_workflow.crop(paths, OUTPUTS/job, crop_state, rect)
            checkpoint()
        result['outputs'] = [{'name':n,'url':f'/outputs/{job}/{n}'} for n in result['outputs']]
        _update(job, status='finished', progress='阶段已完成，等待确认',
                finished_at=datetime.now(timezone.utc).isoformat(), result=result)
    except WorkflowCancelled:
        _finish_cancel(job)
    except Exception as exc:
        if JOBS[job].get('cancel_requested'):
            _finish_cancel(job)
        else:
            _update(job, status='failed', progress='阶段处理失败', error=str(exc))
    finally:
        with MUTEX:
            FUTURES.pop(job, None)


@app.post('/api/reviews')
def create_review(req: ReviewRequest):
    from .processing_policy import REVIEW_METHODS
    if req.algorithm not in {'auto','ecc','orb','none'}:
        raise HTTPException(400, '未知配准算法')
    if req.local_refine and (req.method!='denoise' or req.algorithm=='none'):
        raise HTTPException(400, '局部修正仅用于连拍降噪，须先启用全局配准；请检查修正后再确认公共裁切')
    if req.method is not None and req.method not in REVIEW_METHODS:
        raise HTTPException(400, '此模块需要原始素材及专属几何流程，不可转换为 8 位配准批次')
    if req.max_edge != 0 and req.max_edge < 160:
        raise HTTPException(400, '准备阶段边长应为 0（原尺寸）或 160–12000 px')
    try:
        validated = validate_parameters(req.method, req.parameters) if req.method else {}
    except WorkflowError as exc:
        raise HTTPException(400, str(exc)) from exc
    batch = _get_batch(req.batch_id)
    if batch.get('preparation') or batch['kind'] == 'prepared':
        raise HTTPException(400, '请从原始素材开始，避免反复重采样')
    maximum=MAX_FILES if req.method in {'timelapse','deflicker'} and req.algorithm=='none' else 120
    if not 2 <= len(batch['paths']) <= maximum:
        raise HTTPException(400, f'此准备方式需要 2–{maximum} 张照片')
    if req.reference_index is not None and req.reference_index >= len(batch['paths']):
        raise HTTPException(400, '参考帧序号超出输入范围')
    if req.method=='denoise' and validated.get('denoise_reference_frame',-1)>=len(batch['paths']):
        raise HTTPException(400, '降噪参考帧序号超出输入范围')
    job = _new_id()
    (OUTPUTS/job).mkdir(parents=True, exist_ok=False)
    settings = req.model_dump(include={'max_edge','algorithm','size_match','reference_index','method','local_refine'})
    settings['parameters'] = validated
    with MUTEX:
        JOBS[job] = {'id':job,'method':'review_registration','name':'分步配准与裁切确认',
                     'status':'queued','progress':'已加入队列','batch_id':req.batch_id,
                     'count':len(batch['paths']),'created_at':datetime.now(timezone.utc).isoformat(),
                     'settings':settings,**req.context()}
        _update(job)
        FUTURES[job] = EXECUTOR.submit(_execute_review,job,list(batch['paths']),settings)
    return {'job_id':job,'status':'queued'}


@app.get('/api/reviews/{job}')
def get_review(job: str):
    from .review_workflow import public_state
    with MUTEX:
        _, state = _review_state(job)
        return public_state(state)


@app.post('/api/reviews/{job}/crop')
def preview_review_crop(job: str, req: ReviewCrop):
    from .review_workflow import validate_crop
    with MUTEX:
        item, state = _review_state(job)
        if req.revision != state['revision'] or state['stage'] not in {'awaiting_crop','awaiting_crop_confirmation'}:
            raise HTTPException(409, '请先确认配准，并使用最新阶段版本')
        try:
            validate_crop(OUTPUTS/job,req.rect)
        except WorkflowError as exc:
            raise HTTPException(400,str(exc)) from exc
        paths = list(_get_batch(item['batch_id'])['paths'])
        # Completed review artifacts survive restarts; restore their live job
        # before queuing the next crop stage on that same job ID.
        JOBS.setdefault(job,item)
        _update(job, status='queued', progress='生成裁切预览')
        FUTURES[job] = EXECUTOR.submit(_execute_review,job,paths,item['settings'],state,req.rect)
    return {'job_id':job,'status':'queued'}


@app.post('/api/reviews/{job}/frames')
def select_review_frames(job: str, req: ReviewFrames):
    from .review_workflow import select_frames
    with MUTEX:
        item,state=_review_state(job)
        if req.revision!=state['revision'] or state['stage']!='awaiting_registration_confirmation':
            raise HTTPException(409,'请在确认配准前选择保留帧，并使用最新阶段版本')
        paths=list(_get_batch(item['batch_id'])['paths'])
        try:
            public=select_frames(paths,OUTPUTS/job,state,req.keep_frames)
        except (OSError,WorkflowError) as exc:
            raise HTTPException(409,str(exc)) from exc
        result={**item['result'],'review':public,'geometry':state['geometry'],
                'detail':f'保留{len(req.keep_frames)}/{len(paths)}帧，参考与原帧序不变；公共有效区域已更新，待确认配准和单独裁切'}
        if not any(output['name']=='frame_selection.json' for output in result['outputs']):
            result['outputs']=[*result['outputs'],{'name':'frame_selection.json','url':f'/outputs/{job}/frame_selection.json'}]
        JOBS.setdefault(job,item)
        _update(job,progress='保留帧与公共有效区域已更新，请检查后确认配准',result=result)
        return public


@app.post('/api/reviews/{job}/confirm')
def confirm_review(job: str, req: ReviewConfirmation):
    from .review_workflow import verify, save_state, public_state
    with MUTEX:
        item, state = _review_state(job)
        expected = {'registration':'awaiting_registration_confirmation','crop':'awaiting_crop_confirmation'}
        if req.revision != state['revision'] or state['stage'] != expected.get(req.stage):
            raise HTTPException(409, '阶段或版本已改变，请重新检查后确认')
        if req.stage == 'registration' and state['needs_review'] and not req.accept_warnings:
            raise HTTPException(409, '部分帧的配准需要检查；确认接受诊断警告后才能继续')
        paths = list(_get_batch(item['batch_id'])['paths'])
        try:
            products = verify(OUTPUTS/job,paths,state,cropped=req.stage=='crop')
        except (OSError, WorkflowError) as exc:
            raise HTTPException(409, str(exc)) from exc
        if req.stage == 'registration':
            state.update(stage='awaiting_crop',revision=state['revision']+1)
        else:
            prepared_id = _new_id()
            target = UPLOADED/prepared_id
            target.mkdir()
            try:
                for product in products:
                    try:
                        os.link(product,target/product.name)
                    except OSError:
                        shutil.copy2(product,target/product.name)
                state.update(stage='approved',revision=state['revision']+1,prepared_batch_id=prepared_id)
                receipt = {'review_id':job,'revision':state['revision'],
                           'max_edge':state['settings']['max_edge'],'crop_rect':state['crop_rect'],
                           'resampling':'registered once; integer crop; 8-bit PNG',
                           'method':state['settings'].get('method'),
                           'local_refinement':bool(state['settings'].get('local_refine',False)),
                           **state.get('selected_source_order',state.get('source_order', {}))}
                if 'selected_frames' in state:
                    receipt.update(selected_frames=state['selected_frames'],
                                   registration_reference_index=state['geometry']['reference_index'],
                                   reference_index=state['selected_frames'].index(state['geometry']['reference_index']))
                (target/'preparation.json').write_text(json.dumps(receipt),encoding='utf8')
                SETS[prepared_id] = {'paths':sorted(target.glob('*.png')),'kind':'prepared','preparation':receipt}
            except Exception:
                shutil.rmtree(target,ignore_errors=True)
                raise
        JOBS.setdefault(job,item)
        save_state(OUTPUTS/job,state)
        _update(job,progress='阶段已确认',result={**item['result'],'review':public_state(state)})
        return public_state(state)


def _execute_preprocess(job: str, paths: list[Path], opts: dict):
    with MUTEX:
        if JOBS[job]['status'] == 'cancelled':
            return
    prepared_id = None
    try:
        from .advanced import register_sequence
        _update(job, status='running', progress='正在估计相机位移', started_at=datetime.now(timezone.utc).isoformat())
        with task_context(lambda message: _job_checkpoint(job, message)):
            result = register_sequence(paths, OUTPUTS/job, **opts)
            checkpoint()
        prepared_id = _new_id()
        target = UPLOADED/prepared_id
        target.mkdir(parents=True,exist_ok=False)
        try:
            for index, source in enumerate(sorted((OUTPUTS/job/'aligned').glob('*.png')), start=1):
                _job_checkpoint(job, f'复制对齐结果 {index}')
                shutil.copy2(source,target/source.name)
            with MUTEX:
                SETS[prepared_id] = {'paths':sorted(target.glob('*.png')), 'kind':'prepared'}
        except Exception:
            shutil.rmtree(target,ignore_errors=True)
            raise
        result.pop('registration_dir',None)
        result['prepared_batch_id'] = prepared_id
        result['outputs'] = [{'name':n,'url':f'/outputs/{job}/{n}'} for n in result['outputs']]
        _update(job,status='finished',progress='配准完成',finished_at=datetime.now(timezone.utc).isoformat(),result=result)
    except WorkflowCancelled:
        if prepared_id:
            with MUTEX:
                SETS.pop(prepared_id, None)
            shutil.rmtree(UPLOADED / prepared_id, ignore_errors=True)
        _finish_cancel(job)
    except Exception as exc:
        with MUTEX:
            cancelled = JOBS[job].get('cancel_requested')
            if prepared_id:
                SETS.pop(prepared_id, None)
        if prepared_id:
            shutil.rmtree(UPLOADED / prepared_id, ignore_errors=True)
        if cancelled:
            _finish_cancel(job)
        else:
            _update(job,status='failed',progress='配准失败',finished_at=datetime.now(timezone.utc).isoformat(),error=str(exc))
    finally:
        with MUTEX:
            FUTURES.pop(job, None)


@app.post('/api/preprocess')
def preprocess(req: PreprocessRequest):
    if req.algorithm not in {'auto','ecc','orb'}:
        raise HTTPException(400,'未知配准算法')
    if not 160 <= req.max_edge <= 3200:
        raise HTTPException(400,'独立配准最大边长应为 160–3200 px')
    batch = _get_batch(req.batch_id)
    if not 2 <= len(batch['paths']) <= 120:
        raise HTTPException(400,'配准需要 2–120 张照片')
    job = _new_id()
    (OUTPUTS/job).mkdir(parents=True,exist_ok=False)
    opts={'max_edge':req.max_edge,'algorithm':req.algorithm,'auto_crop':req.auto_crop,'size_match':req.size_match}
    with MUTEX:
        JOBS[job]={'id':job,'name':'序列配准与叠加检查','method':'registration','status':'queued',
                   'progress':'已加入队列','batch_id':req.batch_id,'created_at':datetime.now(timezone.utc).isoformat(),
                   'count':len(batch['paths']),'settings':opts,**req.context()}
    _update(job)
    with MUTEX:
        future=EXECUTOR.submit(_execute_preprocess,job,list(batch['paths']),opts)
        FUTURES[job]=future
    return {'job_id':job,'status':'queued'}


@app.post('/api/jobs')
async def create_job(method: str = Form(...), max_edge: int = Form(3200), fps: int = Form(24),
                     auto_align: bool | None = Form(None), auto_crop: bool | None = Form(None),
                     size_match: bool = Form(True), files: list[UploadFile] = File(...)):
    batch = await _save_files(files)
    return _start(method, _get_batch(batch['batch_id'])['paths'], max_edge, fps,
                  auto_align, auto_crop, size_match, batch_id=batch['batch_id'])


class RunRequest(TaskContext):
    batch_id: str
    method: str
    max_edge: int = 3200
    fps: int = 24
    auto_align: bool | None = None
    auto_crop: bool | None = None
    size_match: bool = True
    parameters: dict[str, Any] = {}
    performance_mode: str = 'auto'
    edit_recipe: dict[str, Any] | None = None
    astro_options: dict[str, Any] | None = None


@app.post('/api/run')
def run(req: RunRequest):
    item = _get_batch(req.batch_id)
    report = check(req.batch_id, req.method, json.dumps(req.parameters))
    if report['errors']:
        raise HTTPException(400, '；'.join(report['errors']))
    return _start(req.method, item['paths'], req.max_edge, req.fps,
                  req.auto_align, req.auto_crop, req.size_match, req.parameters, req.batch_id, req.performance_mode, req.context(),req.edit_recipe,astro_options=req.astro_options)



class SceneRequest(RunRequest):
    scene_id: str = Field(max_length=40)


@app.get('/api/scenes')
def scene_catalog():
    from .scenes import catalog
    return catalog()


def _scene_start(req, analysis_only):
    item = _get_batch(req.batch_id)
    report = check(req.batch_id, req.method, json.dumps(req.parameters))
    if report['errors']:
        raise HTTPException(400, '；'.join(report['errors']))
    return _start(req.method,item['paths'],req.max_edge,req.fps,req.auto_align,req.auto_crop,
        req.size_match,req.parameters,req.batch_id,req.performance_mode,req.context(),req.edit_recipe,
        {'id':req.scene_id,'analysis_only':analysis_only},req.astro_options)


@app.post('/api/scenes/analyze')
def analyze_scene(req: SceneRequest):
    return _scene_start(req,True)


@app.post('/api/scenes/run')
def run_scene(req: SceneRequest):
    return _scene_start(req,False)



@app.get('/api/resolution/models')
def resolution_models():
    from .resolution import model_status
    return model_status()


@app.get('/api/restoration/models')
def restoration_models():
    from .blind_restoration import model_status
    return model_status()


@app.get('/api/models')
def model_status():
    return MODELS.status()


@app.post('/api/models/{model_id}/install')
def install_model(model_id: str):
    return MODELS.install(model_id)


@app.post('/api/models/{model_id}/cancel')
def cancel_model_download(model_id: str):
    return MODELS.cancel(model_id)


@app.delete('/api/models/{model_id}')
def uninstall_model(model_id: str):
    return MODELS.uninstall(model_id)


class ModelTestRequest(BaseModel):
    backend: str = 'cpu'


@app.post('/api/models/self-test')
def model_self_test(req: ModelTestRequest):
    try:return MODELS.self_test(req.backend)
    except HTTPException:raise
    except Exception as exc:raise HTTPException(422,'识别自检未通过：'+str(exc)) from exc


class SegmentPoint(BaseModel):
    x: float = Field(ge=0,le=1)
    y: float = Field(ge=0,le=1)
    label: int = Field(ge=0,le=1)


class SegmentRequest(BaseModel):
    asset_id: str
    target: str = 'sky'
    backend: str = 'cpu'
    points: list[SegmentPoint] = Field(default_factory=list,max_length=64)
    task_id: str = Field(default='',max_length=80)
    revision: int = Field(default=0,ge=0)


@app.post('/api/edit/segment')
def segment_image(req: SegmentRequest):
    import base64
    from .mask_store import save
    _validate_token(req.asset_id)
    if req.target not in {'sky','subject'}:raise HTTPException(400,'选择天空或主体')
    try:
        result=MODELS.infer(ASSETS.path(req.asset_id),req.target,[p.model_dump() for p in req.points],req.backend)
        reference=save(base64.b64decode(result.pop('mask_png'),validate=True))
        return {**result,'reference':reference,'task_id':req.task_id,'revision':req.revision}
    except HTTPException:raise
    except Exception as exc:raise HTTPException(422,'选区识别未完成：'+str(exc)) from exc


class EditPreviewRequest(BaseModel):
    asset_id: str
    recipe: dict[str, Any] = {}
    edge: int = Field(default=1280,ge=160,le=2400)
    task_id: str = Field(default='',max_length=80)
    revision: int = Field(default=0,ge=0)
    mask_id: str = Field(default='',max_length=80)


@app.post('/api/edit/preview')
def edit_preview(req: EditPreviewRequest):
    from .editing import validate_recipe
    _validate_token(req.asset_id)
    try:
        recipe=validate_recipe(req.recipe)
        target=EDIT_PREVIEWS.preview(ASSETS.path(req.asset_id),recipe,req.edge,req.mask_id)
    except WorkflowError as exc:raise HTTPException(400,str(exc)) from exc
    return FileResponse(target,media_type='image/png' if req.mask_id else 'image/jpeg',headers={'X-Task-Id':req.task_id,'X-Revision':str(req.revision)})


def _saved_job(job: str) -> dict:
    _validate_token(job)
    with MUTEX:
        state = JOBS.get(job)
        if state:
            return dict(state)
    path = OUTPUTS / job / 'job.json'
    if path.is_file():
        try:
            return read_saved_job(path)
        except (OSError, ValueError) as exc:
            raise HTTPException(500, '无法读取项目记录') from exc
    raise HTTPException(404, '任务不存在')


@app.get('/api/jobs')
def list_jobs(limit: int = 60, status: str = ''):
    if not 1 <= limit <= 200:
        raise HTTPException(400, '数量范围应为 1–200')
    if status and status not in {'queued', 'running', 'finished', 'failed', 'cancelled', 'interrupted'}:
        raise HTTPException(400, '无效的任务状态')
    with MUTEX:
        live = {job: job_summary(item) for job, item in JOBS.items() if TOKEN_RE.fullmatch(job)}
    records = JOB_HISTORY.records(OUTPUTS, live)
    if status:
        records = [item for item in records if item['status'] == status]
    records.sort(key=lambda x: x.get('created_at') or '', reverse=True)
    return {'items': records[:limit], 'total': len(records),
            'active': sum(x['status'] in ('queued', 'running') for x in records)}


@app.get('/api/events')
async def job_events(request: Request):
    async def events():
        known = {}
        heartbeat = time.monotonic()
        yield 'event: connected\ndata: {}\n\n'
        while not await request.is_disconnected():
            with MUTEX:
                records = [job_event(item) for item in JOBS.values()]
            changed = [item for item in records if known.get(item['id']) != item['revision']]
            if changed:
                known.update((item['id'], item['revision']) for item in changed)
                yield 'event: jobs\ndata: ' + json.dumps({'items':changed}, ensure_ascii=False) + '\n\n'
                heartbeat = time.monotonic()
            elif time.monotonic() - heartbeat > 15:
                yield ': heartbeat\n\n'
                heartbeat = time.monotonic()
            await asyncio.sleep(.25)
    return StreamingResponse(events(), media_type='text/event-stream', headers={'Cache-Control':'no-cache','X-Accel-Buffering':'no'})


@app.get('/api/jobs/{job}')
def get_job(job: str):
    result = _saved_job(job)
    result['progress_detail'] = progress_detail(result['status'], result.get('progress', ''))
    if result['status'] == 'queued':
        with MUTEX:
            queued = sorted((x for x in JOBS.values() if x.get('status') == 'queued'), key=lambda x:x['created_at'])
        result['queue_position'] = next((i+1 for i,x in enumerate(queued) if x['id']==job), None)
    return result


@app.get('/api/jobs/{job}/log')
def get_job_log(job: str):
    _saved_job(job)
    path = OUTPUTS / job / 'process.log'
    if not path.is_file():
        return {'lines': []}
    return {'lines': path.read_text(encoding='utf8', errors='replace').splitlines()[-300:]}


@app.post('/api/jobs/{job}/cancel')
def cancel_job(job: str):
    _saved_job(job)
    with MUTEX:
        state = JOBS.get(job)
        if not state or state['status'] not in {'queued', 'running'}:
            raise HTTPException(409, '任务已结束')
        future = FUTURES.get(job)
        if future is not None and future.cancel():
            _update(job, status='cancelled', progress='已取消', finished_at=datetime.now(timezone.utc).isoformat())
            FUTURES.pop(job, None)
            return {'status': 'cancelled'}
        _update(job, cancel_requested=True, progress='正在取消，等待当前计算步骤结束')
        return {'status': 'cancelling'}


@app.post('/api/jobs/{job}/retry')
def retry_job(job: str, context: TaskContext | None = None):
    item = _saved_job(job)
    if item['status'] in ('queued', 'running'):
        raise HTTPException(409, '任务仍在进行')
    task_context = context.context() if context is not None else {
        key: item[key] for key in ('client_task_id', 'task_name', 'run_number') if key in item
    }
    route = _confirmation_retries().get(item['method'])
    if route:
        handler, model, fields = route
        settings = item['settings']
        payload = {key: settings[key] if default is ... else settings.get(key, default)
                   for key, default in fields.items()}
        return handler(settings['source_job'], model(**payload, **task_context))
    token = item.get('batch_id')
    if not token:
        raise HTTPException(404, '旧任务没有原始素材记录')
    batch = _get_batch(token)
    settings = item.get('settings', {})
    if item['method'] == 'review_registration':
        return create_review(ReviewRequest(batch_id=token, **settings, **task_context))
    if item['method'] == 'registration':
        return preprocess(PreprocessRequest(batch_id=token,**settings,**task_context))
    return _start(item['method'], batch['paths'], settings.get('max_edge', 3200),
                  settings.get('fps', 24), settings.get('auto_align', True),
                  settings.get('auto_crop', True), settings.get('size_match', True),
                  settings.get('parameters', {}), token, settings.get('performance_mode', 'auto'),
                  task_context, settings.get('edit_recipe'), settings.get('scene'),settings.get('astro_options'))



@app.post('/api/jobs/{job}/edit-source')
def edit_source(job: str):
    item=_saved_job(job)
    if item['status']!='finished':raise HTTPException(409,'任务完成后可进入精修')
    outputs=item.get('result',{}).get('outputs',[])
    names=[o['name'] if isinstance(o,dict) else o for o in outputs]
    name=next((n for n in names if Path(n).suffix.lower() in {'.tif','.tiff'}),None)
    if name is None:name=next((n for n in names if Path(n).suffix.lower() in {'.png','.jpg','.jpeg'}),None)
    if name is None:raise HTTPException(400,'当前结果没有静态照片')
    base=(OUTPUTS/job).resolve();path=(base/name).resolve()
    if not path.is_relative_to(base) or not path.is_file():raise HTTPException(404,'结果文件缺失')
    asset=ASSETS.add(path,Path(name).name,'result:'+job,'result:'+job+':'+name)
    ASSETS.trash([asset['id']],False)
    return {'item':asset,'source_job':job}


def _queue_confirmation(source_job, req, receipt, worker, *args, method, name,
                        count=None, settings=None):
    """Publish a validated child stage and submit it to the single work queue."""
    child = _new_id()
    (OUTPUTS / child).mkdir(parents=True, exist_ok=False)
    with MUTEX:
        JOBS[child] = {
            'id': child, 'method': method, 'name': name, 'status': 'queued',
            'progress': '已加入队列', 'created_at': datetime.now(timezone.utc).isoformat(),
            'settings': {'source_job': source_job, **(settings or {})}, **req.context(),
        }
        if count is not None:
            JOBS[child]['count'] = count
        _update(child)
        FUTURES[child] = EXECUTOR.submit(worker, child, source_job, receipt, *args)
    return {'job_id': child, 'status': 'queued'}


def _execute_confirmation(job, process, *, running, finished, failed):
    """Run a reviewed stage with the same cancellation and publication lifecycle."""
    try:
        with MUTEX:
            if JOBS[job]['status'] == 'cancelled':
                return
        _update(job, status='running', progress=running,
                started_at=datetime.now(timezone.utc).isoformat())
        start = time.perf_counter()
        with task_context(lambda message: _job_checkpoint(job, message)):
            data = process()
            data['elapsed_seconds'] = round(time.perf_counter() - start, 3)
            (OUTPUTS / job / 'manifest.json').write_text(
                json.dumps(data, ensure_ascii=False, indent=2), encoding='utf8')
            checkpoint()
        data['outputs'] = [{'name': name, 'url': f'/outputs/{job}/{name}'}
                           for name in data['outputs']]
        _update(job, status='finished', progress=finished,
                finished_at=datetime.now(timezone.utc).isoformat(), result=data)
    except WorkflowCancelled:
        _finish_cancel(job)
    except Exception as exc:
        if JOBS[job].get('cancel_requested'):
            _finish_cancel(job)
        else:
            _update(job, status='failed', progress=failed, error=str(exc))
    finally:
        with MUTEX:
            FUTURES.pop(job, None)


def _execute_hdr_fusion(job,source_job,receipt):
    def process():
        from .hdr_review import fuse_confirmed
        return fuse_confirmed(OUTPUTS / source_job, receipt, OUTPUTS / job, source_job)

    _execute_confirmation(
        job, process,
        running='融合已确认曝光输入',
        finished='曝光融合已完成',
        failed='曝光确认融合失败',
    )


@app.post('/api/jobs/{job}/hdr-fusion')
def confirm_hdr_fusion(job: str,req: TaskContext):
    item=_saved_job(job)
    if item['status']!='finished' or item['method']!='hdr_fusion':
        raise HTTPException(409,'请先完成曝光预览并检查参考帧与运动保护')
    receipt=item.get('result',{}).get('hdr_preparation')
    if receipt is None:raise HTTPException(409,'此任务缺少已保存输入，请使用预览阶段重新处理')
    from .hdr_review import reviewed_inputs
    try:data=reviewed_inputs(OUTPUTS/job,receipt)
    except (ValueError,OSError,KeyError) as exc:raise HTTPException(409,str(exc)) from exc
    return _queue_confirmation(
        job, req, receipt, _execute_hdr_fusion,
        method='hdr_confirm', name='曝光预览确认融合',
        count=data['frames'],
    )


def _execute_denoise_export(job,source_job,receipt):
    def process():
        from .denoise_review import export_confirmed
        return export_confirmed(OUTPUTS / source_job, receipt, OUTPUTS / job, source_job)

    _execute_confirmation(
        job, process,
        running='导出已确认降噪候选',
        finished='降噪成片已确认导出',
        failed='降噪确认导出失败',
    )


@app.post('/api/jobs/{job}/denoise-export')
def confirm_denoise_export(job: str,req: TaskContext):
    item=_saved_job(job)
    if item['status']!='finished' or item['method']!='denoise':
        raise HTTPException(409,'请先完成降噪预览并检查参考姿态与细节')
    receipt=item.get('result',{}).get('denoise_preparation')
    if receipt is None:raise HTTPException(409,'此任务缺少候选确认记录，请使用预览阶段重新处理')
    from .denoise_review import reviewed_candidate
    try:reviewed_candidate(OUTPUTS/job,receipt)
    except (ValueError,OSError,KeyError) as exc:raise HTTPException(409,str(exc)) from exc
    return _queue_confirmation(
        job, req, receipt, _execute_denoise_export,
        method='denoise_confirm', name='降噪候选确认导出',
        count=1,
    )


def _execute_dark_export(job,source_job,receipt):
    def process():
        from .dark_review import export_confirmed
        return export_confirmed(OUTPUTS / source_job, receipt, OUTPUTS / job, source_job)

    _execute_confirmation(
        job, process,
        running='导出已确认暗值合成',
        finished='暗值候选已确认导出',
        failed='暗值确认失败',
    )


@app.post('/api/jobs/{job}/dark-export')
def confirm_dark_export(job: str,req: TaskContext):
    item=_saved_job(job)
    if item['status']!='finished' or item['method']!='min':raise HTTPException(409,'请先完成暗值预览并检查来源、运动和替换区域')
    receipt=item.get('result',{}).get('dark_preparation')
    if receipt is None:raise HTTPException(409,'此任务缺少暗值候选，请重新预览')
    from .dark_review import reviewed_candidate
    try:reviewed_candidate(OUTPUTS/job,receipt)
    except (ValueError,OSError,KeyError) as exc:raise HTTPException(409,str(exc)) from exc
    return _queue_confirmation(
        job, req, receipt, _execute_dark_export,
        method='dark_confirm', name='暗值候选确认导出',
        count=1,
    )


def _execute_average_export(job,source_job,receipt):
    def process():
        from .average_review import export_confirmed
        return export_confirmed(OUTPUTS / source_job, receipt, OUTPUTS / job, source_job)

    _execute_confirmation(
        job, process,
        running='导出已确认时间平均',
        finished='时间平均已确认导出',
        failed='时间平均确认失败',
    )


@app.post('/api/jobs/{job}/average-export')
def confirm_average_export(job: str,req: TaskContext):
    item=_saved_job(job)
    if item['status']!='finished' or item['method']!='average':raise HTTPException(409,'请先完成时间平均预览并检查运动、曝光及活动图')
    receipt=item.get('result',{}).get('average_preparation')
    if receipt is None:raise HTTPException(409,'此任务缺少时间平均候选，请重新预览')
    from .average_review import reviewed_candidate
    try:reviewed_candidate(OUTPUTS/job,receipt)
    except (ValueError,OSError,KeyError) as exc:raise HTTPException(409,str(exc)) from exc
    return _queue_confirmation(
        job, req, receipt, _execute_average_export,
        method='average_confirm', name='时间平均确认导出',
        count=1,
    )


def _execute_temporal_export(job,source_job,receipt):
    def process():
        from .temporal_review import export_confirmed
        return export_confirmed(OUTPUTS / source_job, receipt, OUTPUTS / job, source_job)

    _execute_confirmation(
        job, process,
        running='导出已确认时域候选',
        finished='时域成片已确认导出',
        failed='时域确认导出失败',
    )


@app.post('/api/jobs/{job}/temporal-export')
def confirm_temporal_export(job: str,req: TaskContext):
    item=_saved_job(job)
    if item['status']!='finished' or item['method'] not in {'timeslice','gradient_blend'}:
        raise HTTPException(409,'请先完成时域预览并检查时间顺序、来源与混合边界')
    receipt=item.get('result',{}).get('temporal_preparation')
    if receipt is None:raise HTTPException(409,'此任务缺少候选确认记录，请使用预览阶段重新处理')
    from .temporal_review import reviewed_candidate
    try:reviewed_candidate(OUTPUTS/job,receipt)
    except (ValueError,OSError,KeyError) as exc:raise HTTPException(409,str(exc)) from exc
    return _queue_confirmation(
        job, req, receipt, _execute_temporal_export,
        method='temporal_confirm', name='时域候选确认导出',
        count=1,
    )


def _execute_contrast_export(job,source_job,receipt):
    def process():
        from .contrast_review import export_confirmed
        return export_confirmed(OUTPUTS / source_job, receipt, OUTPUTS / job, source_job)

    _execute_confirmation(
        job, process,
        running='导出已确认局部对比候选',
        finished='局部对比成片已确认导出',
        failed='局部对比确认导出失败',
    )


@app.post('/api/jobs/{job}/contrast-export')
def confirm_contrast_export(job: str,req: TaskContext):
    item=_saved_job(job)
    if item['status']!='finished' or item['method']!='clahe':
        raise HTTPException(409,'请先完成局部对比预览并检查噪声、色彩与处理区域')
    receipt=item.get('result',{}).get('contrast_preparation')
    if receipt is None:raise HTTPException(409,'此任务缺少候选确认记录，请使用预览阶段重新处理')
    from .contrast_review import reviewed_candidate
    try:reviewed_candidate(OUTPUTS/job,receipt)
    except (ValueError,OSError,KeyError) as exc:raise HTTPException(409,str(exc)) from exc
    return _queue_confirmation(
        job, req, receipt, _execute_contrast_export,
        method='contrast_confirm', name='局部对比候选确认导出',
        count=1,
    )


def _execute_background_export(job,source_job,receipt):
    def process():
        from .background_review import export_confirmed
        return export_confirmed(OUTPUTS / source_job, receipt, OUTPUTS / job, source_job)

    _execute_confirmation(
        job, process,
        running='导出已确认背景候选',
        finished='背景成片已确认导出',
        failed='背景确认导出失败',
    )


@app.post('/api/jobs/{job}/background-export')
def confirm_background_export(job: str,req: TaskContext):
    item=_saved_job(job)
    if item['status']!='finished' or item['method']!='median':
        raise HTTPException(409,'请先完成背景预览并检查时间一致性、贡献与遮挡')
    receipt=item.get('result',{}).get('background_preparation')
    if receipt is None:raise HTTPException(409,'此任务缺少候选确认记录，请使用预览阶段重新处理')
    from .background_review import reviewed_candidate
    try:reviewed_candidate(OUTPUTS/job,receipt)
    except (ValueError,OSError,KeyError) as exc:raise HTTPException(409,str(exc)) from exc
    return _queue_confirmation(
        job, req, receipt, _execute_background_export,
        method='background_confirm', name='背景候选确认导出',
        count=1,
    )


def _execute_restoration_export(job,source_job,receipt):
    def process():
        from .restoration_review import export_confirmed
        return export_confirmed(OUTPUTS / source_job, receipt, OUTPUTS / job, source_job)

    _execute_confirmation(
        job, process,
        running='导出已确认恢复候选',
        finished='恢复成片已确认导出',
        failed='恢复确认导出失败',
    )



class ResolutionExportRequest(TaskContext):
    strength: Annotated[float, Field(strict=True, ge=0, le=1, allow_inf_nan=False)] | None = None
    rect: list[Annotated[int, Field(strict=True)]] | None = Field(default=None, min_length=4, max_length=4)


class ResolutionInferRequest(TaskContext):
    parameters: dict[str, Any] = Field(default_factory=dict)
    rect: list[Annotated[int, Field(strict=True)]] | None = Field(default=None, min_length=4, max_length=4)


def _execute_resolution_infer(job, source_job, receipt, parameters, rect):
    def process():
        from .resolution_input import infer_confirmed
        return infer_confirmed(OUTPUTS / source_job, receipt, OUTPUTS / job, source_job, parameters, rect)

    _execute_confirmation(
        job, process,
        running='放大已确认输入与裁切区域',
        finished='放大候选就绪，请检查后确认导出',
        failed='已确认输入推理失败',
    )


@app.post('/api/jobs/{job}/resolution-infer')
def confirm_resolution_input(job: str, req: ResolutionInferRequest):
    item=_saved_job(job)
    receipt=item.get('result',{}).get('resolution_input_preparation')
    if item['status']!='finished' or item['method']!='super_resolution' or receipt is None:
        raise HTTPException(409,'请先完成超分辨率输入准备，检查降噪、细纹和裁切')
    from .resolution_input import reviewed_input
    try:reviewed_input(OUTPUTS/job,receipt,req.parameters,req.rect,verify_pixels=False)
    except (ValueError,OSError,KeyError,WorkflowError) as exc:raise HTTPException(409,str(exc)) from exc
    return _queue_confirmation(
        job, req, receipt, _execute_resolution_infer, req.parameters, req.rect,
        method='resolution_infer', name='超分辨率输入确认推理',
        settings={'parameters': req.parameters, 'rect': req.rect},
    )


def _execute_resolution_export(job, source_job, receipt, strength, rect):
    def process():
        from .resolution_review import export_confirmed
        return export_confirmed(OUTPUTS / source_job, receipt, OUTPUTS / job, source_job, strength, rect)

    _execute_confirmation(
        job, process,
        running='从浮点候选确认超分辨率输出',
        finished='超分辨率成片已确认导出',
        failed='超分辨率确认失败',
    )


@app.post('/api/jobs/{job}/resolution-export')
def confirm_resolution_export(job: str, req: ResolutionExportRequest):
    item=_saved_job(job)
    if item['status']!='finished' or item['method'] not in {'super_resolution','resolution_infer'}:
        raise HTTPException(409,'请先完成超分辨率预览并检查细节、插值对照与振铃')
    receipt=item.get('result',{}).get('resolution_preparation')
    if receipt is None:raise HTTPException(409,'此任务没有冻结浮点候选，请重新预览')
    from .resolution_review import reviewed
    try:reviewed(OUTPUTS/job,receipt,req.strength,req.rect,verify_pixels=False)
    except (ValueError,OSError,KeyError) as exc:raise HTTPException(409,str(exc)) from exc
    return _queue_confirmation(
        job, req, receipt, _execute_resolution_export, req.strength, req.rect,
        method='resolution_confirm', name='超分辨率候选确认导出',
        settings={'strength': req.strength, 'rect': req.rect},
    )


@app.post('/api/jobs/{job}/restoration-export')
def confirm_restoration_export(job: str,req: TaskContext):
    item=_saved_job(job)
    if item['status']!='finished' or item['method']!='deblur':
        raise HTTPException(409,'请先完成恢复预览并检查处理区域、细节与振铃')
    receipt=item.get('result',{}).get('restoration_preparation')
    if receipt is None:raise HTTPException(409,'此任务缺少候选确认记录，请使用预览阶段重新处理')
    from .restoration_review import reviewed_candidate
    try:reviewed_candidate(OUTPUTS/job,receipt)
    except (ValueError,OSError,KeyError) as exc:raise HTTPException(409,str(exc)) from exc
    return _queue_confirmation(
        job, req, receipt, _execute_restoration_export,
        method='restoration_confirm', name='恢复候选确认导出',
        count=1,
    )


def _execute_moon_export(job,source_job,receipt):
    def process():
        from .lunar_review import export_confirmed
        return export_confirmed(OUTPUTS / source_job, receipt, OUTPUTS / job, source_job)

    _execute_confirmation(
        job, process,
        running='导出已确认月面候选',
        finished='月面成片已确认导出',
        failed='月面确认导出失败',
    )


@app.post('/api/jobs/{job}/moon-export')
def confirm_moon_export(job: str,req: TaskContext):
    item=_saved_job(job)
    if item['status']!='finished' or item['method']!='moon':
        raise HTTPException(409,'请先完成月面预览并检查筛帧和局部细节')
    receipt=item.get('result',{}).get('moon_preparation')
    if receipt is None:raise HTTPException(409,'此任务缺少候选确认记录，请使用月面预览阶段重新处理')
    from .lunar_review import reviewed_candidate
    try:reviewed_candidate(OUTPUTS/job,receipt)
    except (ValueError,OSError,KeyError) as exc:raise HTTPException(409,str(exc)) from exc
    return _queue_confirmation(
        job, req, receipt, _execute_moon_export,
        method='moon_confirm', name='月面候选确认导出',
        count=1,
    )


class SelectionExportRequest(TaskContext):
    keep_frames: list[Annotated[int,Field(strict=True,ge=0,le=499)]] | None = Field(default=None,min_length=1,max_length=500)


def _execute_selection_export(job,source_job,receipt,keep_frames):
    def process():
        from .selection_review import export_confirmed
        return export_confirmed(OUTPUTS / source_job, receipt, keep_frames, OUTPUTS / job, source_job)

    _execute_confirmation(
        job, process,
        running='导出已确认选片原文件',
        finished='已确认选片导出完成',
        failed='选片确认导出失败',
    )


@app.post('/api/jobs/{job}/selection-export')
def confirm_selection_export(job: str,req: SelectionExportRequest):
    item=_saved_job(job)
    if item['status']!='finished' or item['method'] not in {'frame_select','photo_cull'}:
        raise HTTPException(409,'请先完成选片预览并检查排名与分组')
    receipt=item.get('result',{}).get('selection_preparation')
    if receipt is None:raise HTTPException(409,'此任务缺少选片预览记录，请重新预览')
    from .selection_review import reviewed_selection
    try:reviewed_selection(OUTPUTS/job,receipt,req.keep_frames)
    except (ValueError,OSError,KeyError) as exc:raise HTTPException(409,str(exc)) from exc
    return _queue_confirmation(
        job, req, receipt, _execute_selection_export, req.keep_frames,
        method='selection_confirm', name='选片确认导出',
        count=1,
        settings={'keep_frames': req.keep_frames},
    )


class MotionCompositeRequest(TaskContext):
    keep_frames: list[Annotated[int,Field(strict=True,ge=0,le=119)]] | None = Field(default=None,min_length=1,max_length=120)


def _execute_motion_composite(job,source_job,receipt,keep_frames):
    def process():
        from .motion_review import composite_confirmed
        return composite_confirmed(OUTPUTS / source_job, receipt, keep_frames, OUTPUTS / job, source_job)

    _execute_confirmation(
        job, process,
        running='合成已确认主体图层',
        finished='运动轨迹合成已完成',
        failed='运动轨迹确认失败',
    )


@app.post('/api/jobs/{job}/motion-composite')
def confirm_motion_composite(job: str,req: MotionCompositeRequest):
    item=_saved_job(job)
    if item['status']!='finished' or item['method']!='motion_trail':
        raise HTTPException(409,'请先完成运动掩膜预览并逐帧检查')
    receipt=item.get('result',{}).get('motion_preparation')
    if receipt is None:raise HTTPException(409,'此任务缺少已保存图层，请使用预览阶段重新处理')
    from .motion_review import reviewed_layers
    try:_,keep=reviewed_layers(OUTPUTS/job,receipt,req.keep_frames)
    except (ValueError,OSError,KeyError) as exc:raise HTTPException(409,str(exc)) from exc
    return _queue_confirmation(
        job, req, receipt, _execute_motion_composite, keep,
        method='motion_composite', name='运动掩膜确认合成',
        count=len(keep),
        settings={'keep_frames': keep},
    )


class PanoramaCropRequest(TaskContext):
    rect: list[Annotated[int,Field(strict=True)]] = Field(min_length=4,max_length=4)


class StartrailExportRequest(TaskContext):
    rect: list[Annotated[int,Field(strict=True)]] | None = Field(default=None,min_length=4,max_length=4)


class TurntableExportRequest(TaskContext):
    keep_frames: list[Annotated[int,Field(strict=True)]] | None = Field(default=None,min_length=4,max_length=600)
    rect: list[Annotated[int,Field(strict=True)]] | None = Field(default=None,min_length=4,max_length=4)


class ReconstructionStartRequest(TaskContext):
    keep_frames: list[Annotated[int,Field(strict=True)]] | None = Field(default=None,min_length=12,max_length=600)


class PrecisionExportRequest(TaskContext):
    rect: list[Annotated[int,Field(strict=True)]] | None = Field(default=None,min_length=4,max_length=4)


class DeepSkyStackRequest(TaskContext):
    keep_frames: list[Annotated[int,Field(strict=True,ge=0,le=599)]] | None = Field(default=None,min_length=3,max_length=600)
    rect: list[Annotated[int,Field(strict=True)]] | None = Field(default=None,min_length=4,max_length=4)


def _execute_deep_sky_stack(job,source_job,receipt,keep,rect):
    def process():
        from .deep_sky_review import stack_confirmed
        return stack_confirmed(OUTPUTS / source_job, receipt, OUTPUTS / job, source_job, keep, rect)

    _execute_confirmation(
        job, process,
        running='堆叠已确认深空亮场',
        finished='已确认亮场堆叠完成',
        failed='深空确认堆叠失败',
    )


@app.post('/api/jobs/{job}/deep-sky-stack')
def confirm_deep_sky_stack(job:str,req:DeepSkyStackRequest):
    item=_saved_job(job)
    if item['status']!='finished' or item['method']!='astro_stack':raise HTTPException(409,'请先完成深空亮场配准预览')
    receipt=item.get('result',{}).get('deep_sky_preparation')
    if receipt is None:raise HTTPException(409,'此任务没有冻结深空配准亮场，请重新预览')
    from .deep_sky_review import reviewed
    try:reviewed(OUTPUTS/job,receipt,req.keep_frames,req.rect,verify_frames=False)
    except (ValueError,OSError,KeyError) as exc:raise HTTPException(409,str(exc)) from exc
    return _queue_confirmation(
        job, req, receipt, _execute_deep_sky_stack, req.keep_frames, req.rect,
        method='deep_sky_confirm', name='深空亮场确认堆叠',
        settings={'keep_frames': req.keep_frames, 'rect': req.rect},
    )


class VideoExportRequest(TaskContext):
    fps: Annotated[int,Field(strict=True,ge=1,le=120)] | None = None
    keep_frames: list[Annotated[int,Field(strict=True,ge=0,le=2999)]] | None = Field(default=None,min_length=2,max_length=3000)
    rect: list[Annotated[int,Field(strict=True)]] | None = Field(default=None,min_length=4,max_length=4)


def _execute_video_export(job,source_job,receipt,options):
    def process():
        from .video_review import export_confirmed
        return export_confirmed(OUTPUTS / source_job, receipt, OUTPUTS / job, source_job, **options, preparation=_saved_job(source_job).get('result', {}).get('preparation'))

    _execute_confirmation(
        job, process,
        running='编码已确认视频工作帧',
        finished='视频已确认导出',
        failed='视频确认编码失败',
    )


@app.post('/api/jobs/{job}/video-export')
def confirm_video_export(job:str,req:VideoExportRequest):
    item=_saved_job(job)
    if item['status']!='finished' or item['method'] not in {'timelapse','deflicker'}:raise HTTPException(409,'请先完成延时视频或去闪烁预览')
    receipt=item.get('result',{}).get('video_preparation')
    if receipt is None:raise HTTPException(409,'此任务没有冻结视频工作帧，请重新预览')
    from .video_review import reviewed
    options={k:getattr(req,k) for k in ('fps','keep_frames','rect')}
    # Validate small diagnostics/options at admission; all PNG hashes are checked
    # in the cancellable queue worker, not in the HTTP request thread.
    try:reviewed(OUTPUTS/job,receipt,**options,verify_frames=False)
    except (ValueError,OSError,KeyError) as exc:raise HTTPException(409,str(exc)) from exc
    return _queue_confirmation(
        job, req, receipt, _execute_video_export, options,
        method='video_confirm', name='视频工作帧确认导出',
        settings={**options},
    )


class FocusRegion(BaseModel):
    frame: Annotated[int,Field(strict=True,ge=0,le=199)]
    rect: list[Annotated[int,Field(strict=True)]] = Field(min_length=4,max_length=4)
    feather: Annotated[int,Field(strict=True,ge=0,le=64)] = 0


class FocusExportRequest(TaskContext):
    patches: list[FocusRegion] | None = Field(default=None,max_length=20)


def _execute_focus_export(job,source_job,receipt,patches):
    def process():
        from .focus_review import export_confirmed
        return export_confirmed(OUTPUTS / source_job, receipt, OUTPUTS / job, source_job, patches, preparation=_saved_job(source_job).get('result', {}).get('preparation'))

    _execute_confirmation(
        job, process,
        running='导出已确认焦点候选',
        finished='焦点候选已确认导出',
        failed='焦点确认失败',
    )


@app.post('/api/jobs/{job}/focus-export')
def confirm_focus_export(job:str,req:FocusExportRequest):
    item=_saved_job(job)
    if item['status']!='finished' or item['method']!='focus':raise HTTPException(409,'请先完成焦点候选预览并检查原帧及来源')
    receipt=item.get('result',{}).get('focus_preparation')
    if receipt is None:raise HTTPException(409,'此任务没有冻结焦点候选，请重新预览')
    patches=[p.model_dump() for p in req.patches] if req.patches else None
    from .focus_review import reviewed
    try:reviewed(OUTPUTS/job,receipt,patches)
    except (ValueError,OSError,KeyError) as exc:raise HTTPException(409,str(exc)) from exc
    return _queue_confirmation(
        job, req, receipt, _execute_focus_export, patches,
        method='focus_confirm', name='焦点候选与局部来源确认',
        settings={'patches': patches},
    )


def _execute_astro_stretch_export(job,source_job,receipt):
    def process():
        from .astro_stretch_review import export_confirmed
        return export_confirmed(OUTPUTS / source_job, receipt, OUTPUTS / job, source_job)

    _execute_confirmation(
        job, process,
        running='导出已确认天文拉伸',
        finished='天文拉伸已确认导出',
        failed='天文拉伸确认失败',
    )


@app.post('/api/jobs/{job}/astro-stretch-export')
def confirm_astro_stretch(job:str,req:TaskContext):
    item=_saved_job(job)
    if item['status']!='finished' or item['method']!='astro_stretch':raise HTTPException(409,'请先完成天文拉伸预览并检查候选和曲线')
    receipt=item.get('result',{}).get('astro_stretch_preparation')
    if receipt is None:raise HTTPException(409,'此任务没有天文拉伸候选，请重新预览')
    from .astro_stretch_review import reviewed
    try:reviewed(OUTPUTS/job,receipt)
    except (ValueError,OSError,KeyError) as exc:raise HTTPException(409,str(exc)) from exc
    return _queue_confirmation(
        job, req, receipt, _execute_astro_stretch_export,
        method='astro_stretch_confirm', name='天文拉伸确认导出',
    )


def _execute_precision_export(job,source_job,receipt,rect):
    def process():
        from .precision_review import export_confirmed
        return export_confirmed(OUTPUTS / source_job, receipt, OUTPUTS / job, source_job, rect)

    _execute_confirmation(
        job, process,
        running='导出已确认16位候选',
        finished='16位候选已确认导出',
        failed='16位确认失败',
    )


@app.post('/api/jobs/{job}/precision-export')
def confirm_precision_export(job:str,req:PrecisionExportRequest):
    item=_saved_job(job)
    if item['status']!='finished' or item['method']!='precision_average':raise HTTPException(409,'请先完成16位候选预览并检查贡献及配准')
    receipt=item.get('result',{}).get('precision_preparation')
    if receipt is None:raise HTTPException(409,'此任务没有16位冻结候选，请重新预览')
    from .precision_review import reviewed
    try:reviewed(OUTPUTS/job,receipt,req.rect)
    except (ValueError,OSError,KeyError) as exc:raise HTTPException(409,str(exc)) from exc
    return _queue_confirmation(
        job, req, receipt, _execute_precision_export, req.rect,
        method='precision_confirm', name='16位候选与裁切确认',
        settings={'rect': req.rect},
    )


def _execute_reconstruction(job,source_job,receipt,keep):
    def process():
        from .reconstruction_preparation import reconstruct_confirmed
        return reconstruct_confirmed(OUTPUTS / source_job, receipt, OUTPUTS / job, source_job, keep, log=lambda message: _job_checkpoint(job, message))

    _execute_confirmation(
        job, process,
        running='复用已确认视角启动重建',
        finished='三维重建完成',
        failed='三维重建失败',
    )


@app.post('/api/jobs/{job}/reconstruction-start')
def confirm_reconstruction(job:str,req:ReconstructionStartRequest):
    item=_saved_job(job)
    if item['status']!='finished' or item['method']!='colmap3d':raise HTTPException(409,'请先完成三维准备预览并检查视角及相机信息')
    receipt=item.get('result',{}).get('reconstruction_preparation')
    if receipt is None:raise HTTPException(409,'此任务没有冻结三维视角，请重新预览')
    if not colmap_binary():
        raise HTTPException(409,'请先安装 COLMAP，再检查运行环境。已确认的视角会保留。')
    from .reconstruction_preparation import reviewed
    try:reviewed(OUTPUTS/job,receipt,req.keep_frames)
    except (ValueError,OSError,KeyError) as exc:raise HTTPException(409,str(exc)) from exc
    return _queue_confirmation(
        job, req, receipt, _execute_reconstruction, req.keep_frames,
        method='reconstruction_confirm', name='确认视角并启动三维重建',
        count=len(req.keep_frames) if req.keep_frames else receipt['frame_count'],
        settings={'keep_frames': req.keep_frames},
    )


def _execute_turntable_export(job,source_job,receipt,keep,rect):
    def process():
        from .turntable_review import export_confirmed
        return export_confirmed(OUTPUTS / source_job, receipt, OUTPUTS / job, source_job, keep, rect)

    _execute_confirmation(
        job, process,
        running='导出已确认转台视角',
        finished='转台序列已确认导出',
        failed='转台确认失败',
    )


@app.post('/api/jobs/{job}/turntable-export')
def confirm_turntable_export(job: str,req: TurntableExportRequest):
    item=_saved_job(job)
    if item['status']!='finished' or item['method']!='spin360':raise HTTPException(409,'请先完成转台预览并检查视角、颜色及帧序')
    receipt=item.get('result',{}).get('turntable_preparation')
    if receipt is None:raise HTTPException(409,'此任务缺少冻结转台候选，请重新预览')
    from .turntable_review import reviewed
    try:reviewed(OUTPUTS/job,receipt,req.keep_frames,req.rect)
    except (ValueError,OSError,KeyError) as exc:raise HTTPException(409,str(exc)) from exc
    return _queue_confirmation(
        job, req, receipt, _execute_turntable_export, req.keep_frames, req.rect,
        method='turntable_confirm', name='转台视角确认导出',
        count=len(req.keep_frames) if req.keep_frames else receipt['frame_count'],
        settings={'keep_frames': req.keep_frames, 'rect': req.rect},
    )


def _execute_startrail_export(job,source_job,receipt,rect):
    def process():
        from .startrail_review import export_confirmed
        return export_confirmed(OUTPUTS / source_job, receipt, OUTPUTS / job, source_job, rect)

    _execute_confirmation(
        job, process,
        running='导出已确认线性星轨',
        finished='线性星轨已确认导出',
        failed='星轨确认失败',
    )


@app.post('/api/jobs/{job}/startrail-export')
def confirm_startrail_export(job: str,req: StartrailExportRequest):
    item=_saved_job(job)
    if item['status']!='finished' or item['method']!='max':raise HTTPException(409,'请先完成线性星轨预览并检查轨迹、颜色和高光')
    receipt=item.get('result',{}).get('startrail_preparation')
    if receipt is None:raise HTTPException(409,'此任务缺少线性星轨候选，请重新预览')
    from .startrail_review import reviewed_candidate
    try:reviewed_candidate(OUTPUTS/job,receipt,req.rect)
    except (ValueError,OSError,KeyError) as exc:raise HTTPException(409,str(exc)) from exc
    return _queue_confirmation(
        job, req, receipt, _execute_startrail_export, req.rect,
        method='startrail_confirm', name='线性星轨确认导出',
        count=1,
        settings={'rect': req.rect},
    )


def _execute_panorama_crop(job,source_job,receipt,rect):
    def process():
        from .panorama_review import crop_confirmed
        return crop_confirmed(OUTPUTS / source_job, receipt, rect, OUTPUTS / job, source_job)

    _execute_confirmation(
        job, process,
        running='核对并裁切已确认全景',
        finished='全景裁切已完成',
        failed='全景裁切失败',
    )


@app.post('/api/jobs/{job}/panorama-crop')
def confirm_panorama_crop(job: str,req: PanoramaCropRequest):
    item=_saved_job(job)
    if item['status']!='finished' or item['method']!='panorama':
        raise HTTPException(409,'请先完成全景拼接并检查完整画面与裁切建议')
    receipt=item.get('result',{}).get('panorama_preparation')
    if receipt is None:raise HTTPException(409,'此旧全景缺少有效区域，请重新拼接后确认裁切')
    from .panorama_review import reviewed_inputs
    try:reviewed_inputs(OUTPUTS/job,receipt,req.rect)
    except (ValueError,OSError,KeyError) as exc:raise HTTPException(409,str(exc)) from exc
    return _queue_confirmation(
        job, req, dict(receipt), _execute_panorama_crop, req.rect,
        method='panorama_crop', name='全景裁切确认',
        count=1,
        settings={'rect': req.rect},
    )


def _execute_channel_crop(job,source_job,receipt,rect):
    def process():
        from .channel_review import crop_confirmed
        return crop_confirmed(OUTPUTS / source_job, receipt, rect, OUTPUTS / job, source_job)

    _execute_confirmation(
        job, process,
        running='核对并裁切已确认 RGB',
        finished='RGB 裁切已完成',
        failed='RGB 裁切失败',
    )


@app.post('/api/jobs/{job}/channel-crop')
def confirm_channel_crop(job: str,req: PanoramaCropRequest):
    item=_saved_job(job)
    if item['status']!='finished' or item['method']!='channel_align':
        raise HTTPException(409,'请先完成通道配准并检查完整画面、有效掩膜与裁切建议')
    receipt=item.get('result',{}).get('channel_preparation')
    if receipt is None:raise HTTPException(409,'此旧作业缺少有效区域，请重新通道配准')
    from .channel_review import reviewed_inputs
    try:reviewed_inputs(OUTPUTS/job,receipt,req.rect)
    except (ValueError,OSError,KeyError) as exc:raise HTTPException(409,str(exc)) from exc
    return _queue_confirmation(
        job, req, dict(receipt), _execute_channel_crop, req.rect,
        method='channel_crop', name='RGB 通道裁切确认',
        count=1,
        settings={'rect': req.rect},
    )


def _confirmation_retries():
    # Resolve handlers at call time, matching the direct endpoint and its model.
    # Defaults reproduce the persisted retry payload of every existing stage.
    return {
        'panorama_crop': (confirm_panorama_crop, PanoramaCropRequest, {'rect': ...}),
        'channel_crop': (confirm_channel_crop, PanoramaCropRequest, {'rect': ...}),
        'motion_composite': (confirm_motion_composite, MotionCompositeRequest, {'keep_frames': None}),
        'hdr_confirm': (confirm_hdr_fusion, TaskContext, {}),
        'denoise_confirm': (confirm_denoise_export, TaskContext, {}),
        'temporal_confirm': (confirm_temporal_export, TaskContext, {}),
        'average_confirm': (confirm_average_export, TaskContext, {}),
        'dark_confirm': (confirm_dark_export, TaskContext, {}),
        'turntable_confirm': (confirm_turntable_export, TurntableExportRequest, {'keep_frames': None, 'rect': None}),
        'reconstruction_confirm': (confirm_reconstruction, ReconstructionStartRequest, {'keep_frames': None}),
        'precision_confirm': (confirm_precision_export, PrecisionExportRequest, {'rect': None}),
        'astro_stretch_confirm': (confirm_astro_stretch, TaskContext, {}),
        'focus_confirm': (confirm_focus_export, FocusExportRequest, {'patches': None}),
        'video_confirm': (confirm_video_export, VideoExportRequest, {'fps': None, 'keep_frames': None, 'rect': None}),
        'deep_sky_confirm': (confirm_deep_sky_stack, DeepSkyStackRequest, {'keep_frames': None, 'rect': None}),
        'startrail_confirm': (confirm_startrail_export, StartrailExportRequest, {'rect': None}),
        'contrast_confirm': (confirm_contrast_export, TaskContext, {}),
        'background_confirm': (confirm_background_export, TaskContext, {}),
        'restoration_confirm': (confirm_restoration_export, TaskContext, {}),
        'resolution_confirm': (confirm_resolution_export, ResolutionExportRequest, {'strength': None, 'rect': None}),
        'resolution_infer': (confirm_resolution_input, ResolutionInferRequest, {'parameters': {}, 'rect': None}),
        'moon_confirm': (confirm_moon_export, TaskContext, {}),
        'selection_confirm': (confirm_selection_export, SelectionExportRequest, {'keep_frames': None}),
    }


@app.delete('/api/jobs/{job}')
def delete_job(job: str):
    with MUTEX:
        item = _saved_job(job)
        if item['status'] in ('queued', 'running'):
            raise HTTPException(409, '请在任务完成后删除')
        records = list(JOBS.values())
        for path in OUTPUTS.glob('*/job.json'):
            if path.parent.name in JOBS or not TOKEN_RE.fullmatch(path.parent.name):
                continue
            try:
                records.append(read_saved_job(path))
            except (OSError, ValueError):
                continue
        for state in records:
            settings = state.get('settings', {})
            if state.get('id') == job or (settings.get('source_job') != job and
                                         settings.get('preparation', {}).get('review_id') != job):
                continue
            if state.get('status') in {'queued', 'running'}:
                raise HTTPException(409, '此记录正用于处理，请在处理完成后删除')
            raise HTTPException(409, '此记录关联后续结果，请先删除后续运行记录')
        folder = OUTPUTS / job
        if folder.is_symlink() or not folder.resolve().is_relative_to(OUTPUTS.resolve()):
            raise HTTPException(400, '无效的任务文件夹')
        try:
            if folder.exists():
                shutil.rmtree(folder)
        except OSError as exc:
            raise HTTPException(409, '无法删除任务文件夹，请关闭占用文件后重试') from exc
        JOBS.pop(job, None)
        FUTURES.pop(job, None)
    return {'deleted': job, 'note': '运行记录与生成文件已删除'}


@app.post('/api/jobs/{job}/open-folder')
def open_job_folder(job: str):
    _saved_job(job)
    from .local_folders import open_folder
    try:
        open_folder(OUTPUTS / job, OUTPUTS)
    except WorkflowError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {'opened': job}


class AssetSelection(BaseModel):
    asset_ids: list[str]
    trashed: bool = True


class CollectionName(BaseModel):
    name: str


@app.get('/api/assets')
def list_assets(q: str = '', format: str = '', collection: str = '', trash: bool = False,
                sort: str = 'newest', offset: int = 0, limit: int = 60, rating: int = 0, flag: str = '', tag: str = '',
                direction: str = ''):
    ASSETS.migrate(UPLOADED, IMAGE_EXTENSIONS)
    return ASSETS.listing(q, format, collection, trash, sort, offset, limit,rating,flag,tag,direction=direction)


@app.post('/api/assets/import')
async def import_assets(files: list[UploadFile] = File(...)):
    if not 1 <= len(files) <= MAX_FILES:
        raise HTTPException(400, f'一次需要 1–{MAX_FILES} 张素材')
    # Validate and stage the complete request before publishing library entries.
    with tempfile.TemporaryDirectory(dir=ASSETS.root) as temp:
        staged = []
        for index, photo in enumerate(files):
            name = Path(photo.filename or '').name
            suffix = Path(name).suffix.lower()
            if suffix not in IMAGE_EXTENSIONS:
                raise HTTPException(400, f'暂不支持：{name}')
            dest = Path(temp) / (str(index) + suffix)
            length = 0
            with dest.open('wb') as stream:
                while content := await photo.read(1024 * 1024):
                    length += len(content)
                    if length > MAX_BYTES_PER_FILE:
                        raise HTTPException(413, f'单张文件超过 200 MB：{name}')
                    stream.write(content)
            if not length:
                raise HTTPException(400, f'文件为空：{name}')
            staged.append((dest, name))
        def publish():
            items = []
            for path, name in staged:
                entry = ASSETS.add(path, name)
                items.append(ASSETS.detail(entry['id'], _inspect_one))
            return items
        items = await asyncio.to_thread(publish)
    return {'items':items, 'count':len(items)}


@app.patch('/api/assets')
def trash_assets(req: AssetSelection):
    return ASSETS.trash(req.asset_ids, req.trashed)


class AssetAnnotations(BaseModel):
    asset_ids: list[str] = Field(min_length=1,max_length=600)
    changes: dict[str, Any]


@app.patch('/api/assets/annotations')
def annotate_assets(req: AssetAnnotations):
    return ASSETS.annotate(req.asset_ids,req.changes)


@app.post('/api/assets/batches')
def asset_batch(req: AssetSelection):
    batch = ASSETS.batch(req.asset_ids)
    return {k:v for k,v in batch.items() if k not in {'paths','kind'}}


@app.get('/api/assets/{asset_id}')
def asset_detail(asset_id: str):
    _validate_token(asset_id)
    result=ASSETS.detail(asset_id, _inspect_one)
    if result.get('source','').startswith('example:'):
        result['attribution']=next((i for i in _example_catalog() if result['source']=='example:'+i['id']),None)
    return result


@app.get('/api/assets/{asset_id}/preview')
def asset_preview(asset_id: str, edge: int = 240, linear: bool = False):
    _validate_token(asset_id)
    if not 160 <= edge <= 3200:
        raise HTTPException(400, '预览尺寸应为 160–3200 px')
    return _preview_file(ASSETS.path(asset_id), ASSETS.root / 'previews', ASSETS.get(asset_id)['digest'], edge, linear)


@app.get('/api/collections')
def list_collections():
    return ASSETS.collections()


@app.post('/api/collections')
def create_collection(req: CollectionName):
    return ASSETS.collection(req.name)


@app.patch('/api/collections/{collection_id}')
def rename_collection(collection_id: str, req: CollectionName):
    return ASSETS.collection(req.name, collection_id)


@app.delete('/api/collections/{collection_id}')
def remove_collection(collection_id: str):
    return ASSETS.delete_collection(collection_id)


@app.post('/api/collections/{collection_id}/members')
def collection_members(collection_id: str, req: AssetSelection):
    return ASSETS.members(collection_id, req.asset_ids)


@app.delete('/api/collections/{collection_id}/members')
def remove_collection_members(collection_id: str, req: AssetSelection):
    return ASSETS.members(collection_id, req.asset_ids, remove=True)


class TextOnlyParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
    def handle_data(self, data):
        self.parts.append(data)


def _plain_html(s: str) -> str:
    parser = TextOnlyParser()
    parser.feed(s or '')
    return ' '.join(''.join(parser.parts).split())[:280]


def _wikimedia_get(params: dict):
    url = 'https://commons.wikimedia.org/w/api.php?' + urlencode(params)
    req = Request(url, headers={'User-Agent': 'PhotoRecipeLab/0.2 (local photography education; Wikimedia Commons API)'})
    with urlopen(req, timeout=12) as response:
        if response.status != 200:
            raise ValueError('远程图片服务暂不可用')
        return json.load(response)


@app.get('/api/materials/search')
def material_search(q: str, limit: int = 9):
    q = q.strip()[:100]
    if not q or not 1 <= limit <= 12:
        raise HTTPException(400, '请输入检索词')
    params = {'action':'query','format':'json','generator':'search','gsrsearch': q,
              'gsrnamespace':6,'gsrlimit':limit,'prop':'imageinfo',
              'iiprop':'url|size|extmetadata','iiurlwidth':480,
              'iiextmetadatafilter':'LicenseShortName|Artist|Credit|UsageTerms'}
    try:
        payload = _wikimedia_get(params)
    except Exception as exc:
        raise HTTPException(502, f'Wikimedia Commons 暂时无法访问：{type(exc).__name__}') from exc
    found = []
    for page in sorted(payload.get('query',{}).get('pages',{}).values(), key=lambda p: p.get('index',999)):
        info = next(iter(page.get('imageinfo',[])),{})
        mime = info.get('mime','')
        url = info.get('url','')
        if not url.lower().endswith(('.jpg','.jpeg','.png','.webp','.tif','.tiff')):
            continue
        meta = info.get('extmetadata',{})
        prop = lambda name: _plain_html(meta.get(name,{}).get('value',''))
        found.append({'title':page.get('title','').replace('File:',''),
                      'thumb':info.get('thumburl') or url, 'url':url,
                      'page':info.get('descriptionurl',''), 'author':prop('Artist'),
                      'license':prop('LicenseShortName') or '请查看原始页面',
                      'credit':prop('Credit'), 'size':info.get('size',0)})
    return {'items':found,'source':'Wikimedia Commons','note':'图库主要用于示例参考；不同照片不能直接当成同一场景的包围曝光或堆栈序列。'}


class SaveReference(BaseModel):
    title: str
    url: str
    page: str = ''
    license: str = ''
    author: str = ''


@app.post('/api/materials/save')
def save_reference(ref: SaveReference):
    # Avoid arbitrary URL downloads / SSRF. Only files originating from Wikimedia upload domain.
    uri = urlparse(ref.url)
    if uri.scheme != 'https' or uri.hostname != 'upload.wikimedia.org' or not uri.path.startswith('/wikipedia/commons/'):
        raise HTTPException(400, '只允许保存 Wikimedia Commons 的图片')
    if not uri.path.lower().endswith(('.jpg','.jpeg','.png','.webp')):
        raise HTTPException(400, '不支持该图片格式')
    token = _new_id()
    suffix = Path(uri.path).suffix.lower()
    target = LIBRARY / f'{token}{suffix}'
    try:
        req = Request(ref.url, headers={'User-Agent':'PhotoRecipeLab/0.2 (local teaching downloader)'})
        size = 0
        with urlopen(req,timeout=20) as source, target.open('wb') as dest:
            final = urlparse(source.geturl())
            if final.scheme != 'https' or final.hostname != 'upload.wikimedia.org':
                raise ValueError('图片来源已重定向，不予下载')
            while piece := source.read(1024*1024):
                size += len(piece)
                if size > 30*1024*1024:
                    raise ValueError('原图超过 30 MB，请到文件页面下载')
                dest.write(piece)
        with Image.open(target) as im:
            im.verify()
    except Exception as exc:
        target.unlink(missing_ok=True)
        raise HTTPException(502, f'无法保存原图：{str(exc)[:100]}') from exc
    (LIBRARY / f'{token}.json').write_text(json.dumps(ref.model_dump(),ensure_ascii=False,indent=2),encoding='utf8')
    return {'url':f'/library/{target.name}','name':ref.title,'license':ref.license,
            'author':ref.author,'page':ref.page}


@app.post('/api/materials/simulate')
def simulate_reference(ref: SaveReference):
    """User-selected Commons photograph -> clearly marked simulated registration frames.

    Not genuine bracketing, burst, focus-shift or physically different viewpoints.
    The original file and attribution metadata remain available in the library.
    """
    import cv2
    import numpy as np
    saved=save_reference(ref)
    source=LIBRARY / Path(saved['url']).name
    img=read_image(source,1200)
    if min(img.shape[:2]) < 200:
        raise HTTPException(422,'参考图片尺寸太小，无法制作练习素材')
    token=_new_id()
    folder=UPLOADED/token
    folder.mkdir(parents=True,exist_ok=False)
    motions=[(-12,7),(-6,4),(0,0),(7,-5),(13,-8)]
    files=[]
    for i,(dx,dy) in enumerate(motions):
        matrix=np.float32([[1,0,dx],[0,1,dy]])
        out=cv2.warpAffine(img,matrix,(img.shape[1],img.shape[0]),borderMode=cv2.BORDER_REFLECT_101)
        file=folder/f'{i:04d}.png'
        from .image_io import imwrite
        if not imwrite(file,out):
            raise HTTPException(500,'生成模拟素材失败')
        files.append(file)
    meta={'derived_from': ref.model_dump(),'original_file':saved['url'],
          'type':'single-real-photo-with-simulated-translations',
          'notice':'模拟素材：在一张真实照片上人工添加位移。不是实际连拍、包围曝光或多视角照片。'}
    (folder/'provenance.json').write_text(json.dumps(meta,ensure_ascii=False,indent=2),encoding='utf8')
    with MUTEX:
        SETS[token]={'paths':files,'kind':'synthetic_reference'}
    return {'batch_id':token,'count':len(files),'demo':True,
            'notice':meta['notice'],'source':{'page':ref.page,'author':ref.author,'license':ref.license}}


if __name__ == '__main__':
    import uvicorn
    uvicorn.run('photorecipelab.app:app', host='127.0.0.1', port=8765, reload=False)
