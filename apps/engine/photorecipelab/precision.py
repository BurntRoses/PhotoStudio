"""Isolated, non-destructive 16-bit precision pipeline.

This deliberately does NOT claim that the legacy OpenCV 8-bit algorithms became
RAW-native. RAW: LibRaw/rawpy 16-bit demosaiced, white-balanced, linear output;
TIFF: unsigned 16-bit only, manual declaration of linear sRGB primaries.
"""
from __future__ import annotations

from contextlib import ExitStack
from functools import lru_cache
import hashlib
import json
import os
import shutil
from pathlib import Path
import tempfile
import threading
import time

import cv2
import numpy as np
import tifffile

from .operations import RAW_EXTENSIONS, WorkflowError
from .task_control import checkpoint
from .image_io import imread, imwrite

TIFFS = {'.tif', '.tiff'}
_CACHE_LOCK = threading.RLock()
_CACHE_VERSION = 'linear16-srgb-sample-depth-v3'


def _read_tiff16(path: Path):
    """Decode stored uint16 RGB samples, then normalize TIFF orientation."""
    try:
        with tifffile.TiffFile(path) as tiff:
            page = tiff.pages[0]
            profile = page.tags.get('InterColorProfile')
            if profile is not None and profile.value:
                raise WorkflowError('输入 TIFF 嵌入了 ICC 配置文件；请使用无配置文件的 16 位线性 RGB TIFF')
            if page.photometric != tifffile.PHOTOMETRIC.RGB or page.samplesperpixel != 3:
                raise WorkflowError('该 TIFF 不是三通道 16 位 RGB 图像，请先导出线性 RGB TIFF')
            if page.bitspersample != 16:
                raise WorkflowError('该 TIFF 样本不是 16 位，请导出 16 位线性 RGB TIFF')
            orientation = int(page.tags['Orientation'].value) if 'Orientation' in page.tags else 1
            if orientation not in range(1, 9):
                raise WorkflowError('TIFF 方向标签无效，请重新导出照片')
            rgb = page.asarray()
            if page.planarconfig == 2:
                rgb = np.moveaxis(rgb, 0, -1)
    except WorkflowError:
        raise
    except Exception as exc:
        raise WorkflowError(f'无法读取 16 位 TIFF：{path.name}') from exc
    if rgb.dtype != np.uint16 or rgb.ndim != 3 or rgb.shape[2] != 3:
        raise WorkflowError('该 TIFF 不是三通道 16 位图像，请先导出线性 RGB TIFF')
    if orientation == 2:
        rgb = rgb[:, ::-1]
    elif orientation == 3:
        rgb = rgb[::-1, ::-1]
    elif orientation == 4:
        rgb = rgb[::-1]
    elif orientation == 5:
        rgb = rgb.transpose(1, 0, 2)
    elif orientation == 6:
        rgb = np.rot90(rgb, -1)
    elif orientation == 7:
        rgb = rgb.transpose(1, 0, 2)[::-1, ::-1]
    elif orientation == 8:
        rgb = np.rot90(rgb, 1)
    return np.ascontiguousarray(rgb[..., ::-1]), orientation


def read_linear16(path: Path, max_edge: int = 0, *, assume_linear_tiff: bool = False):
    """Returns unsigned 16-bit BGR and metadata. No uint8 conversion anywhere."""
    path = Path(path)
    if path.suffix.lower() in RAW_EXTENSIONS:
        try:
            import rawpy
        except ImportError as exc:
            raise WorkflowError('16 位 RAW 解码需要 rawpy，请执行 pip install -e ".[raw]"') from exc
        try:
            with rawpy.imread(str(path)) as raw:
                # The sRGB primaries plus gamma 1.0 should be regarded as an
                # explicitly UNTAGGED linear-light working representation.
                rgb = raw.postprocess(output_bps=16, gamma=(1, 1),
                    no_auto_bright=True, use_camera_wb=True,
                    output_color=rawpy.ColorSpace.sRGB)
        except Exception as exc:
            raise WorkflowError(f'RAW 16 位解码失败：{path.name}: {exc}') from exc
        meta = {'source': 'rawpy', 'encoding': 'camera-WB linear sRGB primaries',
                'demosaiced': True, 'nominal_bit_depth': 16}
        if rgb.dtype != np.uint16 or rgb.ndim != 3 or rgb.shape[2] != 3:
            raise WorkflowError('RAW 库未输出预期的 16 位 RGB 图像')
        img = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    elif path.suffix.lower() in TIFFS:
        if not assume_linear_tiff:
            raise WorkflowError('16 位 TIFF 无法从位深判断是否为线性光数据。请显式确认此文件是无 ICC 的线性 sRGB TIFF')
        img, orientation = _read_tiff16(path)
        meta = {'source': 'tiff16', 'encoding': 'user-confirmed linear sRGB primaries',
                'nominal_bit_depth': 16, 'assumption': True,
                'source_orientation': orientation, 'orientation_applied': orientation != 1}
    else:
        raise WorkflowError('高位深处理仅支持 RAW 或明确声明为线性光的 16 位 RGB TIFF；JPEG 不能恢复丢失的位深')
    h, w = img.shape[:2]
    if max(h, w) > 10000 or h*w > 64_000_000:
        raise WorkflowError('单张图像超出 64 MP 或 10000 px 上限，请分批降采样')
    if max_edge > 0 and max(h, w) > max_edge:
        scale = max_edge/max(h, w)
        img = cv2.resize(img, (max(1, round(w*scale)), max(1, round(h*scale))), interpolation=cv2.INTER_AREA)
    if img.dtype != np.uint16:
        raise WorkflowError('意外出现 8 位中间结果；已停止，避免假精度输出')
    return img, meta


def _source_key(path: Path, max_edge: int, assume_linear_tiff: bool):
    # Full-content digest; mtime alone is insufficient after photo replacement.
    digest = hashlib.sha256()
    with Path(path).open('rb') as handle:
        while block := handle.read(1 << 20):
            digest.update(block)
    return hashlib.sha256(f'{_CACHE_VERSION}:{path.suffix.lower()}:{max_edge}:{int(assume_linear_tiff)}:{digest.hexdigest()}'.encode()).hexdigest()


class LinearDecodeCache:
    """Bounded local disk cache with atomic writes and corruption recovery.

    Each key depends on full source bytes + precision settings. Cache is never
    the authoritative copy; content can be safely deleted any time.
    """
    def __init__(self, directory: Path, max_bytes: int = 512 * 1024 * 1024):
        self.root = Path(directory)
        self.root.mkdir(parents=True, exist_ok=True)
        self.max_bytes = max(0, int(max_bytes))

    def load(self, path: Path, max_edge=0, *, assume_linear_tiff=False):
        key = _source_key(path, max_edge, assume_linear_tiff)
        artifact = self.root / f'{key}.npy'
        with _CACHE_LOCK:
            if artifact.is_file():
                try:
                    data = np.load(artifact, allow_pickle=False)
                    if data.dtype == np.uint16 and data.ndim == 3 and data.shape[2] == 3:
                        os.utime(artifact, None)
                        return data, {'cache_hit': True, 'cache_key': key}
                except (ValueError, OSError, EOFError):
                    pass
                artifact.unlink(missing_ok=True)
        decoded, meta = read_linear16(path, max_edge, assume_linear_tiff=assume_linear_tiff)
        with _CACHE_LOCK:
            if self.max_bytes and decoded.nbytes <= self.max_bytes // 2:
                fd, name = tempfile.mkstemp(dir=self.root, suffix='.tmp')
                try:
                    with os.fdopen(fd, 'wb') as handle:
                        np.save(handle, decoded, allow_pickle=False)
                        handle.flush(); os.fsync(handle.fileno())
                    os.replace(name, artifact)
                    self.prune()
                finally:
                    Path(name).unlink(missing_ok=True)
        return decoded, {'cache_hit': False, 'cache_key': key, **meta}

    def prune(self):
        with _CACHE_LOCK:
            entries = sorted(self.root.glob('*.npy'), key=lambda p:p.stat().st_mtime)
            used = sum(p.stat().st_size for p in entries)
            for p in entries:
                if used <= self.max_bytes:
                    break
                size = p.stat().st_size
                p.unlink(missing_ok=True)
                used -= size


@lru_cache(maxsize=1)
def _srgb8_lut() -> np.ndarray:
    # uint16 has a finite domain. Evaluate the existing float32 transfer once
    # instead of retaining several full-resolution float images per preview.
    x = np.arange(65536, dtype=np.float32) / 65535.
    y = np.where(x <= .0031308, 12.92*x, 1.055*np.power(np.maximum(x, 0), 1/2.4) - .055)
    table = np.uint8(np.clip(y*255. + .5, 0, 255))
    table.flags.writeable = False
    return table


def _linear_to_srgb8(linear_bgr16: np.ndarray) -> np.ndarray:
    return _srgb8_lut()[linear_bgr16]


def precision_average(paths: list[Path], destination: Path, *, max_edge: int = 0,
                      assume_linear_tiff: bool = False, cache_dir: Path | None = None,
                      registration: str = 'off', crop_intersection: bool = True,
                      temporal_reject: str = 'off', clip_sigma: float = 3.0, stage='render'):
    """Float64, disk-mapped, 16-bit linear average with optional strict translation.

    High-bit registration is a separate explicit action. The only 32-bit pixels
    are low-resolution alignment proxies; source and output never become 8-bit.
    """
    from .precision_geometry import register_translation16, common_valid_rectangle
    if stage not in {'preview','render'}:raise WorkflowError('16位处理阶段无效')
    if not (2 <= len(paths) <= 200):
        raise WorkflowError('16 位平均至少需要 2 张，最多 200 张')
    if not (0 <= max_edge <= 10000):
        raise WorkflowError('最大边长无效')
    if temporal_reject not in {'off', 'mad'}:
        raise WorkflowError('高位深离群帧剔除模式无效')
    if temporal_reject == 'mad' and len(paths) < 5:
        raise WorkflowError('高位深稳健合成至少需要 5 张照片')
    if registration not in {'off', 'translation'}:
        raise WorkflowError('16 位仅支持显式平移配准，不支持自动透视或非刚性变换')
    if any(Path(p).suffix.lower() not in RAW_EXTENSIONS | TIFFS for p in paths):
        raise WorkflowError('混入不受支持或 8 位的素材；不会自动升级位深')
    destination = Path(destination); destination.mkdir(parents=True, exist_ok=True)
    cache = LinearDecodeCache(cache_dir) if cache_dir is not None else None
    frames = []
    staged = []
    staged_masks = []
    alignment_reports = []
    reference = None
    shared = None
    memmap = None
    counts = None
    shape = None
    from .performance import device_capabilities
    memory_gb = device_capabilities().get('memory_gb')
    # The memmap is backed by scratch disk, not an all-frame RAM accumulator.
    budget = min(2.5 * 1024**3, (memory_gb * 1024**3 * .28) if memory_gb else 1.5 * 1024**3)
    start = time.perf_counter()
    scratch_root = (destination.parent.parent / 'cache' / 'scratch') if cache_dir else (destination.parent / '.scratch')
    scratch_root.mkdir(parents=True, exist_ok=True)
    # Close every mapping before TemporaryDirectory removes its backing files.
    # Views retain their mappings after `del`; Windows also locks mapped files.
    with tempfile.TemporaryDirectory(prefix='precision-', dir=scratch_root) as scratch, ExitStack() as mappings:
        for index, path in enumerate(paths):
            checkpoint(f'解码与合成 {index + 1}/{len(paths)}')
            if cache:
                image, meta = cache.load(path, max_edge, assume_linear_tiff=assume_linear_tiff)
            else:
                image, meta = read_linear16(path, max_edge, assume_linear_tiff=assume_linear_tiff)
                meta['cache_hit'] = False
            if shape is None:
                shape = image.shape
                h,w=shape[:2]
                # Safe bound accounts for one decoded frame, output, temporary
                # interpolation frame and quality proxy. Mmap stripes are disk-backed.
                estimated_peak=h*w*(3*2*(3 if registration != 'off' or stage=='preview' else 2) + 9)
                if estimated_peak > budget:
                    raise WorkflowError(f'该设备高位深处理内存预算不足（估算 {estimated_peak/1024**3:.2f} GB）；建议降低最大边长')
                if temporal_reject == 'mad':
                    # Stage each aligned uint16 frame to disk so the robust
                    # estimate remains O(1) in image height and source count
                    # with respect to resident decoded-frame memory.
                    scratch_need = h * w * (6 * len(paths) + (len(paths) if registration != 'off' else 0) + 24)
                    scratch_need = int(scratch_need * 1.1) + 32 * 1024**2
                    if shutil.disk_usage(scratch_root).free < scratch_need:
                        raise WorkflowError(f'高位深稳健合成临时磁盘不足：约需 {scratch_need/1024**3:.2f} GB；请清理缓存或降低输出尺寸')
                reference = image.copy() if registration != 'off' or stage=='preview' else None
                if temporal_reject == 'off':
                    memmap=np.memmap(Path(scratch)/'sum.f64',dtype=np.float64,mode='w+',shape=shape)
                    mappings.callback(memmap._mmap.close)
                    memmap[:] = 0
                if registration != 'off':
                    counts=np.memmap(Path(scratch)/'counts.u16',dtype=np.uint16,mode='w+',shape=(h,w))
                    mappings.callback(counts._mmap.close)
                    counts[:] = 0
                    shared=np.ones((h,w), dtype=bool) if crop_intersection or stage=='preview' else None
            elif image.shape != shape:
                raise WorkflowError(f'第 {index+1} 张照片尺寸不一致。为保证 16 位精度，不进行隐式缩放')
            if registration != 'off' and index > 0:
                try:
                    image,valid,geometry=register_translation16(reference,image)
                except ValueError as exc:
                    raise WorkflowError(f'第 {index+1} 帧无法安全配准：{exc}') from exc
            else:
                valid=np.ones(shape[:2],bool) if counts is not None else None
                geometry={'method':'reference' if index == 0 else 'none',
                          'dx':0.0,'dy':0.0,'overlap':1.,'interpolated':False}
            if counts is not None:
                counts[:] += valid.astype(np.uint16)
                if shared is not None:
                    shared &= valid
            if temporal_reject == 'mad':
                # Staged memory maps allow a second temporal pass without
                # retaining the full stack in system RAM.
                staged_file = Path(scratch) / f'frame-{index:04d}.npy'
                writer = np.lib.format.open_memmap(staged_file, mode='w+', dtype=np.uint16, shape=shape)
                with ExitStack() as writing:
                    writing.callback(writer._mmap.close)
                    writer[:] = image
                    writer.flush()
                staged.append(np.load(staged_file, mmap_mode='r', allow_pickle=False))
                mappings.callback(staged[-1]._mmap.close)
                if valid is not None:
                    mask_file = Path(scratch) / f'mask-{index:04d}.npy'
                    mask_writer = np.lib.format.open_memmap(mask_file, mode='w+', dtype=bool, shape=shape[:2])
                    with ExitStack() as writing:
                        writing.callback(mask_writer._mmap.close)
                        mask_writer[:] = valid
                        mask_writer.flush()
                    staged_masks.append(np.load(mask_file, mmap_mode='r', allow_pickle=False))
                    mappings.callback(staged_masks[-1]._mmap.close)
            else:
                # Avoid a full float64 source-frame conversion: operate by stripes.
                for y in range(0,shape[0],128):
                    checkpoint()
                    end=min(shape[0],y+128)
                    if valid is None:
                        memmap[y:end] += image[y:end].astype(np.float64)
                    else:
                        memmap[y:end] += image[y:end].astype(np.float64)*valid[y:end,:,None]
            frames.append({'filename':Path(path).name, **meta})
            alignment_reports.append({'frame':index,'filename':Path(path).name, **geometry})
            del image
        rectangle=[0,0,shape[1],shape[0]]
        if shared is not None:
            if float(shared.mean()) < .75 and stage!='preview':
                raise WorkflowError('高位深序列公共有效区域低于 75%；拒绝不可靠裁剪')
            try:
                x0,y0,x1,y1=common_valid_rectangle(shared)
            except ValueError as exc:
                raise WorkflowError(str(exc)) from exc
            rectangle=[x0,y0,x1-x0,y1-y0]
        suggested_rectangle=rectangle.copy()
        if stage=='preview':rectangle=[0,0,shape[1],shape[0]]
        x0,y0,width,height=rectangle
        output=np.empty((height,width,3),np.uint16)
        accepted_counts=np.empty((height,width),np.uint16)
        available_counts=np.empty((height,width),np.uint16)
        temporal_stats = None
        if temporal_reject == 'mad':
            from .precision_robust import robust_mean16
            xslice = slice(x0, x0 + width); yslice = slice(y0, y0 + height)
            subsets = [arr[yslice, xslice] for arr in staged]
            mask_subsets = [arr[yslice, xslice] for arr in staged_masks] if staged_masks else None
            output, temporal_stats = robust_mean16(
                subsets, validity=mask_subsets, clip_sigma=clip_sigma, output=output,
                contribution_output=(accepted_counts,available_counts))
        else:
            for y in range(0,height,128):
                checkpoint()
                part=memmap[y0+y:y0+min(height,y+128),x0:x0+width]
                if counts is None:
                    denom=len(paths)
                else:
                    denom=np.maximum(1,np.asarray(counts[y0+y:y0+min(height,y+128),x0:x0+width]))[...,None]
                output[y:y+part.shape[0]] = np.uint16(np.clip(part/denom +.5,0,65535))
                available_counts[y:y+part.shape[0]]=len(paths) if counts is None else denom[...,0]
                accepted_counts[y:y+part.shape[0]]=available_counts[y:y+part.shape[0]]
    # Produce and verify the whole bundle *before* making it visible to users.
    from .precision_product import prepare_output_manifest, publish_checked, sha256_file
    with tempfile.TemporaryDirectory(prefix='.precision-product-', dir=scratch_root) as staging_string:
        checkpoint('写入并校验 16 位输出')
        staging=Path(staging_string)
        target=staging/('precision_candidate_16bit.tiff' if stage=='preview' else 'linear_average_16bit.tiff')
        if not imwrite(target,output):
            raise WorkflowError('无法写出 16-bit TIFF')
        preview=staging/'display_preview.jpg'
        if not imwrite(preview,_linear_to_srgb8(output),[cv2.IMWRITE_JPEG_QUALITY,92]):
            raise WorkflowError('无法生成 SDR 预览')
        for name,array in [('precision_accepted_count.tiff',accepted_counts),('precision_available_count.tiff',available_counts)]:
            if not imwrite(staging/name,array):raise WorkflowError('无法保存16位有效贡献图')
        rejected=np.empty((height,width),np.uint8)
        for y in range(0,height,128):
            part=slice(y,min(height,y+128))
            rejected[part]=np.uint8(np.clip(255*(1-accepted_counts[part].astype(np.float32)/available_counts[part])+.5,0,255))
        if not imwrite(staging/'precision_rejection.png',rejected):raise WorkflowError('无法保存16位剔除检查图')
        report={'algorithm':'linear-light-16bit-temporal-average', 'count':len(paths),
            'image_size':[width,height], 'source_dtype':'uint16',
            'accumulator_dtype':'float64', 'memory_strategy':'disk-mapped-128-row-stripes' if temporal_reject == 'off' else 'disk-staged-robust-adaptive-stripes',
            'temporal_rejection': temporal_reject, 'temporal_rejection_report': temporal_stats, 'output_dtype':'uint16',
            'space':'linear sRGB primaries (untagged TIFF; linear interpretation required)',
            'output':target.name,'display_preview':preview.name,
            'geometric_alignment':registration,'auto_crop_intersection':bool(registration!='off' and crop_intersection and stage!='preview'),
            'cropped_rectangle_xywh':rectangle,
            'stage':stage,'suggested_common_rectangle_xywh':suggested_rectangle,
            'common_valid_fraction':float(shared.mean()) if shared is not None else None,
            'requested_common_crop':bool(registration!='off' and crop_intersection),
            'contribution_semantics':'actual shared-RGB accepted observation count / geometrically available count; not confidence or independent information',
            'contribution_files':['precision_accepted_count.tiff','precision_available_count.tiff'],
            'raw_camera_white_balance':any(Path(p).suffix.lower() in RAW_EXTENSIONS for p in paths),
            'elapsed_seconds':round(time.perf_counter()-start,3), 'input_provenance':frames,
            'input_file_sha256':{f'{i:04d}_{Path(path).name}':sha256_file(path) for i,path in enumerate(paths)},
            'alignment_report':'precision_alignment.json' if registration!='off' else None,
            'warnings':['仅支持平移位移；复杂视差、旋转和遮挡必须改用专业局部配准',
                        '稳健时域剔除仅抑制短时异常；长期遮挡、运动人像不保证可恢复',
                        '若开启配准，uint16 像素通过双线性插值，保留 16-bit 精度但并非无损原样',
                        'SDR JPEG 预览为 8 位显示 gamma，不等同于线性 TIFF',
                        '不能仅凭 16bit TIFF 判断其 transfer function，须手动确认线性光',
                        '未完成相机 DCP/ICC、色适应、暗场校正和场景运动补偿']}
        if shared is not None and float(shared.mean())<.75:
            report['warnings'].append('公共有效区域低于75%，预览保留全幅；请检查位移与裁切建议后人工决定')
        (staging/'precision_report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        outputs=[target.name,preview.name,'precision_report.json']
        outputs+=['precision_accepted_count.tiff','precision_available_count.tiff','precision_rejection.png']
        if stage=='preview':
            if not imwrite(staging/'precision_reference_16bit.tiff',reference):raise WorkflowError('无法保存16位参考图')
            from .precision_review import comparison_preview
            comparison_preview(reference,output,rejected,staging/'precision_comparison.jpg')
            outputs+=['precision_reference_16bit.tiff','precision_comparison.jpg']
        if registration!='off':
          (staging/'precision_alignment.json').write_text(json.dumps({'frames':alignment_reports,
                       'valid_intersection_xywh':suggested_rectangle,'output_rectangle_xywh':rectangle},ensure_ascii=False,indent=2),encoding='utf8')
          outputs.append('precision_alignment.json')
        manifest_name=prepare_output_manifest(staging,outputs)
        outputs.append(manifest_name)
        # Re-open the file instead of trusting an in-memory checksum or dtype.
        decoded=imread(target,cv2.IMREAD_UNCHANGED)
        if decoded is None or decoded.dtype != np.uint16 or decoded.shape != output.shape or not np.array_equal(decoded,output):
            raise WorkflowError('16 位 TIFF 输出回读校验失败，拒绝发布不完整结果')
        publish_checked(staging,destination,outputs)
    result={'outputs':outputs,
            'detail':f'{len(paths)} 帧 16 位线性光平均；' + ('有限平移配准；' if registration!='off' else '') + '磁盘分块累积与 TIFF 精度输出',
            'precision':report}
    if stage=='preview':
        from .precision_review import make_receipt
        result['precision_preparation']=make_receipt(destination,outputs)
        result['detail']='先检查完整16位候选、参考、实际贡献与位移，再确认整数裁切和导出；不采用8位准备批次'
    return result
