"""Native system-WebView host with a managed, isolated local engine process.

No Python bridge is exposed to page JavaScript. The browser UI and worker API
remain shared with the web edition; packaging alone does not accelerate OpenCV.
"""
from __future__ import annotations

import argparse
import atexit
import json
import os
from pathlib import Path
import socket
import signal
import subprocess
import sys
import time
import threading
import uuid
from urllib.request import build_opener, ProxyHandler


def data_directory() -> Path:
    if sys.platform == 'darwin':
        return Path.home() / 'Library' / 'Application Support' / 'PhotoStudio'
    if sys.platform == 'win32':
        return Path(os.environ.get('LOCALAPPDATA', Path.home() / 'AppData' / 'Local')) / 'PhotoStudio'
    return Path(os.environ.get('XDG_DATA_HOME', Path.home() / '.local' / 'share')) / 'photostudio'


def ui_directory() -> Path:
    if getattr(sys, 'frozen', False):
        return Path(sys._MEIPASS) / 'studio-web'
    return Path(__file__).resolve().parents[3] / 'apps' / 'studio-web'


class EngineProcess:
    def __init__(self, port: int, storage: Path):
        self.port = port
        self.storage = storage
        self.session = uuid.uuid4().hex
        self.process = None
        self.log = None
        self.url = f'http://127.0.0.1:{port}/'

    def start(self):
        # A stable port preserves IndexedDB origins. Never reuse or terminate an
        # unrelated listener, and never switch silently to a fresh empty origin.
        with socket.socket() as probe:
            try:
                probe.bind(('127.0.0.1', self.port))
            except OSError as exc:
                raise RuntimeError(f'端口 {self.port} 已被占用。请关闭已打开的 PhotoStudio 桌面版，或使用 --port 指定另一个固定端口。') from exc
        self.storage.mkdir(parents=True, exist_ok=True)
        logfile = self.storage / 'desktop-engine.log'
        if logfile.exists() and logfile.stat().st_size > 2 * 1024 * 1024:
            logfile.replace(logfile.with_suffix('.previous.log'))
        self.log = logfile.open('a', encoding='utf8')
        command = ([sys.executable] if getattr(sys, 'frozen', False) else
                   [sys.executable, '-m', 'photorecipelab.desktop']) + ['--engine', '--port', str(self.port), '--owner-pid', str(os.getpid())]
        env = {**os.environ, 'PRL_STUDIO_ROOT':str(ui_directory()), 'PRL_DESKTOP_SESSION':self.session,
               'PRL_WORKSPACE':os.environ.get('PRL_WORKSPACE', str(Path.home() / 'Pictures' / 'PhotoRecipeLab'))}
        runtime=Path(getattr(sys,'_MEIPASS',Path(__file__).resolve().parents[3]))/'runtimes'
        if (runtime/'runtime.json').is_file():
            config=json.loads((runtime/'runtime.json').read_text(encoding='utf8'))
            env['PATH']=str(runtime/'bin')+os.pathsep+env.get('PATH','')
            for key,variable in [('siril','PRL_SIRIL'),('colmap','PRL_COLMAP')]:
                if config.get(key):
                    binary=(runtime/config[key]).resolve()
                    if not binary.is_relative_to(runtime.resolve()) or not binary.is_file():
                        raise RuntimeError('计算运行时文件缺失：'+key)
                    env.setdefault(variable,str(binary))
        try:
            self.process = subprocess.Popen(command, env=env, stdin=subprocess.DEVNULL,
                stdout=self.log, stderr=self.log,
                creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0)
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline:
                if self.process.poll() is not None:
                    raise RuntimeError(f'引擎启动失败。请查看 {logfile}')
                try:
                    if self.read('api/system').get('desktop_session') == self.session:
                        return
                except (OSError, ValueError):
                    pass
                time.sleep(.15)
            raise RuntimeError(f'引擎启动超时。请查看 {logfile}')
        except Exception:
            self.stop()
            raise

    def read(self, endpoint):
        with build_opener(ProxyHandler({})).open(self.url + endpoint, timeout=2) as response:
            return json.load(response)

    def stop(self):
        if self.process and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=8)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=5)
        if self.log:
            self.log.close()
            self.log = None


def watch_owner(server, owner_pid):
    """Reap the engine even if a native event loop cannot run Python exit hooks."""
    if sys.platform == 'win32':
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel.WaitForSingleObject.restype = wintypes.DWORD
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel.OpenProcess(0x00100000, False, owner_pid)  # SYNCHRONIZE, no mutation rights
        try:
            while handle and kernel.WaitForSingleObject(handle, 500) == 0x102:
                pass
        finally:
            if handle:
                kernel.CloseHandle(handle)
    else:
        while os.getppid() == owner_pid:
            time.sleep(.5)
    server.should_exit = True
    # A blocked codec/worker cannot outlive the application indefinitely. Its
    # persisted running job is read as interrupted on the next launch.
    time.sleep(8)
    os._exit(0)


def main(argv=None):
    parser = argparse.ArgumentParser(description='PhotoStudio native desktop window')
    parser.add_argument('--port', type=int, default=8767, help='Stable desktop engine port (default: 8767)')
    parser.add_argument('--engine', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--owner-pid', type=int, default=0, help=argparse.SUPPRESS)
    parser.add_argument('--debug', action='store_true')
    args = parser.parse_args(argv)
    if not 1024 <= args.port <= 65535:
        parser.error('端口范围应为 1024–65535')
    if args.engine:
        os.environ.setdefault('PRL_STUDIO_ROOT', str(ui_directory()))
        import uvicorn
        from .app import app
        server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=args.port,
                    loop='asyncio', http='h11', ws='none', lifespan='on', timeout_graceful_shutdown=3, access_log=False))
        if args.owner_pid:
            threading.Thread(target=watch_owner, args=(server, args.owner_pid), daemon=True).start()
        server.run()
        return
    try:
        import webview
    except ImportError as exc:
        raise SystemExit("请先安装桌面依赖：python -m pip install -e './apps/engine[desktop,raw]'") from exc
    storage = data_directory()
    engine = EngineProcess(args.port, storage)
    previous_signals = {}
    if sys.platform != 'win32':
        # Cocoa may stay inside its native loop while locked. Let the OS deliver
        # termination immediately; the child watches this owner independently.
        for signum in (signal.SIGTERM, signal.SIGINT):
            previous_signals[signum] = signal.signal(signum, signal.SIG_DFL)
    try:
        engine.start()
        atexit.register(engine.stop)
        webview.settings['ALLOW_DOWNLOADS'] = True
        webview.settings['ALLOW_FILE_URLS'] = False
        window = webview.create_window('PhotoStudio', engine.url, width=1440, height=960,
            min_size=(780, 560), background_color='#202020', text_select=True)

        def closing():
            try:
                active = engine.read('api/jobs?limit=1').get('active', 0)
            except (OSError, ValueError):
                active = 0
            if active:
                return window.create_confirmation_dialog('退出 PhotoStudio', f'还有 {active} 项任务未完成。退出会停止计算，之后可从任务中心重试。现在退出？')
            return True

        window.events.closing += closing
        webview.start(private_mode=False, storage_path=str(storage / 'WebView'),
                      debug=args.debug, gui='edgechromium' if sys.platform == 'win32' else None)
    finally:
        engine.stop()
        for signum, handler in previous_signals.items():
            signal.signal(signum, handler)


if __name__ == '__main__':
    import multiprocessing
    multiprocessing.freeze_support()
    main()
