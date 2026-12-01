"""Shared CLI for the HTTP-based browser acceptance entry points."""
import argparse
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory


def run(script: str, description: str):
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument('--url', default='http://127.0.0.1:8765')
    parser.add_argument('--output-dir', type=Path,
                        help='显式保留截图与报告；默认使用结束即清理的临时目录')
    parser.add_argument('--input', type=Path, nargs='*', default=[])
    args = parser.parse_args()
    node = shutil.which('node')
    if not node:
        parser.error('需要 Node.js 和 Playwright；设置 PATH 与 NODE_PATH 后重试')
    # Explicit evidence paths remain caller-owned; ordinary smoke tests leave
    # no screenshots, reports or empty directories after success or failure.
    with TemporaryDirectory(prefix='photostudio-browser-') as temporary:
        output = args.output_dir or Path(temporary)
        subprocess.run([node, str(Path(__file__).with_name(script)), args.url,
                        str(output), *map(str, args.input)], check=True)
