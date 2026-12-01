"""Background sample downloads. Only the shipped, hash-pinned manifest is accepted."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
import hashlib
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import threading
import time
import zipfile

from fastapi import HTTPException
import httpx
from . import sample_packs
from .model_manager import DownloadCancelled, sha256
from .sample_archive import RemoteZip

ACTIVE = {'queued', 'downloading', 'extracting', 'verifying', 'pausing'}


def checkpoint(cancel):
    if cancel.is_set():
        raise DownloadCancelled()


def transfer_plan(pack):
    source = pack['source_archive']
    partial = bool(source.get('selected_members'))
    # Selected-member transfer includes aligned range blocks and ZIP headers.
    index_bytes = source.get('index_bytes', 8 * 1024**2)
    download = min(source['bytes'], pack['original_bytes'] + len(pack['files']) * 2 * 1024**2 + index_bytes) if partial else source['bytes']
    return {'download_bytes': download, 'download_is_upper_bound': partial,
            'installed_bytes': pack['original_bytes'],
            'required_disk_bytes': download + pack['original_bytes'] + 16 * 1024**2}


def download_archive(source, target, cancel, progress):
    """Stream bounded ranges, resume partial bytes, verify before publication."""
    size, checksum = source['bytes'], source['sha256']
    if target.is_file() and target.stat().st_size == size and sha256(target) == checksum:
        progress(size)
        return
    part = target.with_name(target.name + '.part')
    if part.exists() and part.stat().st_size > size:
        part.unlink()
    with httpx.Client(follow_redirects=True, timeout=15, headers={
        'User-Agent': 'PhotoStudio/0.1 (https://github.com/BurntRoses/PhotoStudio; sample acquisition)',
    }) as client:
        attempts = 0
        while (offset := part.stat().st_size if part.exists() else 0) < size:
            checkpoint(cancel)
            end = min(size, offset + 4 * 1024**2) - 1
            try:
                with client.stream('GET', source['url'], headers={'Range': f'bytes={offset}-{end}'}) as response:
                    response.raise_for_status()
                    if response.url.scheme != 'https':
                        raise ValueError('下载地址需要 HTTPS')
                    if response.status_code == 200 and offset == 0:
                        expected = size
                    elif response.status_code == 206 and response.headers.get('content-range') == f'bytes {offset}-{end}/{size}':
                        expected = end - offset + 1
                    else:
                        raise ValueError('下载源不支持此续传范围，请重试')
                    received = 0
                    with part.open('ab') as out:
                        for block in response.iter_bytes(64 * 1024):
                            checkpoint(cancel)
                            received += len(block)
                            if received > expected:
                                raise ValueError('下载长度超过样片索引')
                            out.write(block)
                            progress(offset + received)
                    if received != expected:
                        raise ValueError('下载中断，请继续下载')
                attempts = 0
            except (httpx.HTTPError, ValueError):
                attempts += 1
                if attempts >= 4:
                    raise
                if cancel.wait(attempts):
                    raise DownloadCancelled()
    checkpoint(cancel)
    if sha256(part) != checksum:
        part.unlink(missing_ok=True)
        raise ValueError('下载文件校验失败，请重新下载')
    part.replace(target)


def extract_channel_plate(archive, staging, extraction):
    """Assemble actual B/G/R exposures from a historical three-panel scan.

    No artificial shift/blur is introduced. Each exposure keeps its measured
    geometry, so this is a real channel-registration example, not a simulation.
    """
    import cv2
    from .image_io import imread, imwrite
    scan=imread(archive,cv2.IMREAD_GRAYSCALE)
    if scan is None:
        raise ValueError('三色分离底片无法解码')
    border=extraction['border']
    if type(border) is not int or not 0<border<min(scan.shape)//12:
        raise ValueError('三色底片边框参数无效')
    height=scan.shape[0]//3
    channels=[scan[i*height+border:(i+1)*height-border,border:-border] for i in range(3)]
    _name=extraction['output']
    if Path(_name).name!=_name or '/' in _name or '\\' in _name:
        raise ValueError('三色底片输出文件名无效')
    if not imwrite(staging/_name,cv2.merge(channels)):
        raise ValueError('无法写入三色底片示例')


def install_pack(pack, output, cancel, update):
    """Never expose a ready receipt until every declared file passes SHA-256."""
    output = Path(output)
    source = pack['source_archive']
    dest = output / pack['id'] / pack['version']
    if sample_packs._verified(dest, pack) and all(sha256(dest / f['name']) == f['sha256'] for f in pack['files']):
        update(status='installed', completed_files=len(pack['files']), error=None)
        return
    identity = hashlib.sha256(json.dumps(source, sort_keys=True).encode()).hexdigest()[:16]
    cache = output / '.downloads' / (pack['id'] + '-' + identity)
    cache.mkdir(parents=True, exist_ok=True)
    staging = output / '.staging' / (pack['id'] + '-' + pack['version'])
    staging.mkdir(parents=True, exist_ok=True)
    update(status='downloading', completed_files=0)
    checkpoint(cancel)
    if source.get('type') == 'files':
        received = 0
        for index, file in enumerate(pack['files']):
            checkpoint(cancel)
            name = file['name']
            if Path(name).name != name or '/' in name or '\\' in name:
                raise ValueError('样片索引文件名无效')
            if not file['url'].startswith('https://'):
                raise ValueError('下载地址需要 HTTPS')
            download_archive(file, staging / name, cancel, lambda n: update(received=received+n))
            received += file['bytes']
            update(completed_files=index+1)
        handle = None
    elif source.get('selected_members'):
        handle = RemoteZip(source['url'], source['bytes'], cache / 'ranges', cancel, lambda n: update(received=n))
    else:
        archive = cache / ('source.mp4' if source.get('type') == 'video' else 'source.zip')
        download_archive(source, archive, cancel, lambda n: update(received=n))
        handle = nullcontext(archive)
    if source.get('type') == 'channel_plate':
        update(status='extracting')
        extract_channel_plate(archive,staging,pack['extraction'])
    elif source.get('type') == 'video':
        import imageio_ffmpeg
        pattern = pack.get('extraction', {}).get('pattern', 'canopus-%04d.png')
        if not re.fullmatch(r'[a-zA-Z0-9_-]+-%04d\.(png|jpg)', pattern):
            raise ValueError('样片视频输出文件名无效')
        quality = pack.get('extraction', {}).get('jpeg_quality', 2)
        if type(quality) is not int or not 1 <= quality <= 31:
            raise ValueError('样片 JPEG 质量参数无效')
        encode_options = ['-q:v', str(quality)] if pattern.endswith('.jpg') else []
        update(status='extracting')
        logfile = cache / 'decode.log'
        with logfile.open('w') as log:
            process = subprocess.Popen([imageio_ffmpeg.get_ffmpeg_exe(), '-nostdin', '-loglevel', 'error', '-y', '-i', str(archive),
                '-vf', pack['extraction']['filter'].replace(chr(92)*2, chr(92)), '-fps_mode', 'vfr', *encode_options, str(staging / pattern)],
                stdout=log, stderr=log)
            try:
                while process.poll() is None:
                    if cancel.wait(.1):
                        raise DownloadCancelled()
                    update(completed_files=min(len(pack['files']), sum(1 for _ in staging.glob('*.' + pattern.rsplit('.',1)[1]))))
                if process.returncode:
                    raise ValueError('视频解码失败，请重试或从原始来源获取样片')
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
    elif source.get('type') != 'files':
        with handle as stream, zipfile.ZipFile(stream) as archive:
            for index, file in enumerate(pack['files']):
                checkpoint(cancel)
                name = file['name']
                if Path(name).name != name or '/' in name or '\\' in name:
                    raise ValueError('样片索引文件名无效')
                path = staging / name
                if path.is_file() and path.stat().st_size == file['bytes'] and sha256(path) == file['sha256']:
                    update(completed_files=index+1)
                    continue
                info = archive.getinfo(file['archive_path'])
                if info.file_size != file['bytes']:
                    raise ValueError('压缩包内容与样片索引不符')
                part = path.with_name(name + '.part')
                with archive.open(info) as src, part.open('wb') as target:
                    written = 0
                    while block := src.read(64 * 1024):
                        checkpoint(cancel)
                        written += len(block)
                        if written > file['bytes']:
                            raise ValueError('样片展开大小超过索引')
                        target.write(block)
                part.replace(path)
                update(status='downloading' if source.get('selected_members') else 'extracting', completed_files=index+1)
    update(status='verifying', completed_files=0)
    for index, file in enumerate(pack['files']):
        checkpoint(cancel)
        path = staging / file['name']
        if path.stat().st_size != file['bytes'] or sha256(path) != file['sha256']:
            path.unlink(missing_ok=True)
            raise ValueError('样片校验失败：' + file['name'] + '，请重试下载')
        update(completed_files=index+1)
    checkpoint(cancel)
    (staging / 'ATTRIBUTION.json').write_text(json.dumps(pack, ensure_ascii=False, indent=2), encoding='utf8')
    (staging / 'verified.json').write_text(json.dumps({'version': pack['version'], 'hashes': [f['sha256'] for f in pack['files']]}), encoding='utf8')
    dest.parent.mkdir(parents=True, exist_ok=True)
    # Only an incomplete installation can exist here; ready packs are skipped.
    if dest.exists():
        shutil.rmtree(dest)
    staging.replace(dest)
    shutil.rmtree(cache, ignore_errors=True)
    update(status='installed', completed_files=len(pack['files']), error=None)


class SampleInstaller:
    def __init__(self, root=None):
        self.root = Path(root) if root is not None else sample_packs.sample_root()
        self.root.mkdir(parents=True, exist_ok=True)
        self.state_root = self.root / '.install-state'
        self.state_root.mkdir(exist_ok=True)
        self.lock = threading.RLock()
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='Sample download')
        self.jobs, self.events, self.futures, self.last_write = {}, {}, {}, {}
        for pack in sample_packs.manifest()['packs']:
            try:
                state = json.loads((self.state_root / (pack['id'] + '.json')).read_text(encoding='utf8'))
                if state.get('status') in ACTIVE:
                    state.update(status='paused', error=None)
                self.jobs[pack['id']] = state
            except (OSError, ValueError):
                pass

    def status(self, pack_id):
        with self.lock:
            return dict(self.jobs.get(pack_id, {}))

    def installed(self, pack):
        return sample_packs._verified(self.root / pack['id'] / pack['version'], pack) or (self.root == sample_packs.sample_root() and sample_packs.installed(pack))

    def catalog(self):
        data = sample_packs.catalog()
        free = shutil.disk_usage(self.root).free
        for pack in data['items']:
            pack.update(installed=self.installed(pack), installation=self.status(pack['id']), transfer=transfer_plan(pack))
        data['disk_free_bytes'] = free
        return data

    def statuses(self):
        with self.lock:
            return {'items': [{'id': pack_id, **state} for pack_id, state in self.jobs.items()]}

    def install(self, pack_id):
        pack = sample_packs.entry(pack_id)
        with self.lock:
            if self.installed(pack):
                return {'status': 'installed'}
            if self.jobs.get(pack_id, {}).get('status') in ACTIVE:
                return self.status(pack_id)
            if shutil.disk_usage(self.root).free < transfer_plan(pack)['required_disk_bytes']:
                raise HTTPException(507, '磁盘空间不足，请释放空间后重试')
            self.jobs[pack_id] = {'status': 'queued', 'received': 0, 'completed_files': 0, 'error': None}
            event = threading.Event()
            self.events[pack_id] = event
            self._write(pack_id)
            self.futures[pack_id] = self.executor.submit(self._run, pack, event)
            return self.status(pack_id)

    def _write(self, pack_id):
        path = self.state_root / (pack_id + '.json')
        part = path.with_suffix('.tmp')
        part.write_text(json.dumps(self.jobs[pack_id], ensure_ascii=False), encoding='utf8')
        os.replace(part, path)

    def _run(self, pack, cancel):
        pack_id = pack['id']
        def update(**changes):
            with self.lock:
                previous = self.jobs[pack_id].get('status')
                if self.jobs[pack_id].get('status') == 'pausing' and changes.get('status') not in {'installed', 'failed', 'paused'}:
                    changes['status'] = 'pausing'
                self.jobs[pack_id].update(changes)
                now = time.monotonic()
                if previous != self.jobs[pack_id].get('status') or now-self.last_write.get(pack_id, 0) > .25:
                    self._write(pack_id)
                    self.last_write[pack_id] = now
        try:
            install_pack(pack, self.root, cancel, update)
        except DownloadCancelled:
            update(status='paused', error=None)
        except Exception as exc:
            update(status='failed', error=str(exc))

    def pause(self, pack_id):
        sample_packs.entry(pack_id)
        with self.lock:
            state = self.jobs.get(pack_id, {})
            if state.get('status') in ACTIVE:
                self.events[pack_id].set()
                state['status'] = 'paused' if self.futures[pack_id].cancel() else 'pausing'
                self._write(pack_id)
            return dict(state)

    def close(self):
        with self.lock:
            for event in self.events.values():
                event.set()
        self.executor.shutdown(wait=True, cancel_futures=True)
