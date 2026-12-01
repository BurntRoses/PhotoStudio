"""Bounded HTTPS range reader for pinned archive members; cancellable and cached."""
from concurrent.futures import ThreadPoolExecutor
import io
from pathlib import Path
import threading
import httpx
from .model_manager import DownloadCancelled


class RemoteZip(io.RawIOBase):
    def __init__(self, url, size, cache, cancel=None, progress=None):
        self.url, self.size, self.pos = url, size, 0
        self.cache = Path(cache)
        self.cache.mkdir(parents=True, exist_ok=True)
        self.cancel = cancel or threading.Event()
        self.progress = progress or (lambda received: None)
        self.chunk_size = 1024 * 1024
        self.locks, self.mutex = {}, threading.Lock()
        self.received = 0
        for path in self.cache.iterdir():
            if not path.name.isdecimal():
                continue
            expected = min(self.chunk_size, self.size-int(path.name)*self.chunk_size)
            if expected > 0 and path.stat().st_size == expected:
                self.received += expected
            else:
                path.unlink()
        self.pool = ThreadPoolExecutor(4)
        self.client = httpx.Client(follow_redirects=True, timeout=15, headers={
            'User-Agent':'PhotoStudio/1.2 (https://github.com/BurntRoses/PhotoStudio; sample acquisition)'})
        self.progress(self.received)

    def checkpoint(self):
        if self.cancel.is_set():
            raise DownloadCancelled()

    def seekable(self):
        return True

    def seek(self, offset, whence=0):
        self.pos = offset if whence == 0 else self.pos + offset if whence == 1 else self.size + offset
        if self.pos < 0:
            raise ValueError('Negative archive offset')
        return self.pos

    def tell(self):
        return self.pos

    def chunk(self, index):
        self.checkpoint()
        start = index * self.chunk_size
        end = min(self.size, start + self.chunk_size) - 1
        path = self.cache / str(index)
        with self.mutex:
            lock = self.locks.setdefault(index, threading.Lock())
        with lock:
            if path.exists() and path.stat().st_size == end - start + 1:
                return path.read_bytes()
            for attempt in range(4):
                self.checkpoint()
                try:
                    with self.client.stream('GET', self.url, headers={'Range': f'bytes={start}-{end}'}) as response:
                        response.raise_for_status()
                        if response.url.scheme != 'https' or response.status_code != 206 or response.headers.get('content-range') != f'bytes {start}-{end}/{self.size}':
                            raise ValueError('Invalid archive range')
                        data = bytearray()
                        for block in response.iter_bytes(64 * 1024):
                            self.checkpoint()
                            data.extend(block)
                            if len(data) > end - start + 1:
                                raise ValueError('Invalid archive range length')
                    if len(data) != end - start + 1:
                        raise ValueError('Incomplete archive range')
                    temp = path.with_suffix('.part')
                    temp.write_bytes(data)
                    temp.replace(path)
                    with self.mutex:
                        self.received += len(data)
                        self.progress(self.received)
                    return bytes(data)
                except (httpx.HTTPError, ValueError):
                    if attempt == 3:
                        raise
                    if self.cancel.wait(attempt + 1):
                        raise DownloadCancelled()

    def read(self, n=-1):
        self.checkpoint()
        n = min(self.size - self.pos, n if n >= 0 else self.size - self.pos)
        if n <= 0:
            return b''
        start, end = self.pos, self.pos + n
        data = b''.join(self.pool.map(self.chunk, range(start // self.chunk_size, (end - 1) // self.chunk_size + 1)))
        self.pos = end
        return data[start % self.chunk_size:start % self.chunk_size + n]

    def close(self):
        self.pool.shutdown(wait=True)
        self.client.close()
        super().close()
