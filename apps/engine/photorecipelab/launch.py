"""Start the localhost app and open the default browser on macOS."""
import threading
import time
import urllib.request
import webbrowser


def open_when_ready():
    url = 'http://127.0.0.1:8765/'
    for _ in range(60):
        try:
            with urllib.request.urlopen(url + 'api/system', timeout=1) as r:
                if r.status == 200:
                    webbrowser.open(url)
                    return
        except Exception:
            time.sleep(.5)


def main():
    import uvicorn
    print(' PhotoStudio 已启动： http://127.0.0.1:8765')
    print(' 关闭本窗口或按 Control + C 即可退出。\n')
    threading.Thread(target=open_when_ready, daemon=True).start()
    uvicorn.run('photorecipelab.app:app', host='127.0.0.1', port=8765, reload=False, access_log=False)

if __name__ == '__main__':
    main()
