#!/usr/bin/env python3
"""Archive a local development build, retaining macOS bundle symlinks."""
import argparse
import hashlib
from importlib.metadata import version
import json
from pathlib import Path
import platform
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--build', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    name = f'PhotoStudio-{version("photorecipelab")}-{platform.system().lower()}-{platform.machine().lower()}-dev'
    app = args.build.resolve() / ('PhotoStudio.app' if sys.platform == 'darwin' else 'PhotoStudio')
    executable = app / ('Contents/MacOS/PhotoStudio' if sys.platform == 'darwin' else 'PhotoStudio.exe')
    if not executable.is_file():
        parser.error('Native build executable missing: ' + str(executable))
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    archive = output / (name + '.zip')
    if sys.platform == 'darwin':
        subprocess.run(['ditto', '-c', '-k', '--sequesterRsrc', '--keepParent', str(app), str(archive)], check=True)
    elif sys.platform == 'win32':
        shutil.make_archive(str(archive.with_suffix('')), 'zip', root_dir=app.parent, base_dir=app.name)
    else:
        parser.error('Package on macOS or Windows')
    with archive.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    manifest = {'name': name, 'version': version('photorecipelab'), 'platform': platform.system(),
        'architecture': platform.machine(), 'channel': 'development', 'signed': False,
        'source_commit': subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip(),
        'source_dirty': bool(subprocess.check_output(['git', 'status', '--porcelain'], cwd=ROOT, text=True).strip()),
        'archive': archive.name, 'bytes': archive.stat().st_size, 'sha256': digest,
        'acceptance': 'See desktop-smoke.json for frozen engine checks; native window acceptance is separate',
        'optional_content': 'Versioned sample sequences, model runtime/weights, Siril and COLMAP require separate installation unless explicitly bundled'}
    (output / 'build-manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf8')
    (output / 'SHA256SUMS').write_text(f'{digest}  {archive.name}\n', encoding='utf8')
    print(json.dumps(manifest, ensure_ascii=False))


if __name__ == '__main__':
    main()
