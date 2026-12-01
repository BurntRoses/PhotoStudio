#!/usr/bin/env python3
import argparse
from importlib.metadata import version
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description='Package a native PhotoStudio build.')
    parser.add_argument('--build', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    build = args.build.resolve()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    if sys.platform == 'darwin':
        app = build / 'PhotoStudio.app'
        if not app.is_dir():
            parser.error('PhotoStudio.app not found')
        subprocess.run(['codesign', '--verify', '--deep', '--strict', str(app)], check=True)
        installer = output / f'PhotoStudio-macOS-{platform.machine()}.dmg'
        with tempfile.TemporaryDirectory(prefix='photostudio-dmg-') as directory:
            staging = Path(directory)
            subprocess.run(['ditto', str(app), str(staging / app.name)], check=True)
            (staging / 'Applications').symlink_to('/Applications', target_is_directory=True)
            subprocess.run(['hdiutil', 'create', '-ov', '-volname', 'PhotoStudio', '-srcfolder',
                            directory, '-format', 'UDZO', str(installer)], check=True)
    elif sys.platform == 'win32' and platform.machine().lower() in {'amd64', 'x86_64'}:
        if not (build / 'PhotoStudio' / 'PhotoStudio.exe').is_file():
            parser.error('PhotoStudio.exe not found')
        compiler = shutil.which('ISCC.exe') or Path(os.environ['ProgramFiles(x86)']) / 'Inno Setup 6' / 'ISCC.exe'
        if not Path(compiler).is_file():
            parser.error('Inno Setup 6 is required')
        subprocess.run([str(compiler), f'/DBuildRoot={build}', f'/DPhotoStudioVersion={version("photorecipelab")}',
                        f'/O{output}', str(ROOT / 'apps' / 'desktop' / 'PhotoStudio.iss')], check=True)
        installer = output / 'PhotoStudio-Windows-x64-Setup.exe'
    else:
        parser.error('Build on macOS or 64-bit Windows')
    if not installer.is_file():
        raise RuntimeError(f'Installer not generated: {installer}')
    print(installer)


if __name__ == '__main__':
    main()
