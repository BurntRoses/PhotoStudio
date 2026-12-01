#!/usr/bin/env python3
"""Build on the target OS/architecture. No cross-compilation or signing claims."""
import argparse
import json
import os
import shutil
from pathlib import Path
import subprocess
import sys
from desktop_notices import collect_notices

ROOT = Path(__file__).resolve().parents[1]


def stage_studio(target):
    source = ROOT / 'apps' / 'studio-web'
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True)
    for name in ('index.html', 'manifest.webmanifest'):
        shutil.copy2(source / name, target / name)
    for name in ('assets', 'src'):
        shutil.copytree(source / name, target / name)
    return target


def stage_samples(sample_root, staged, packs):
    """Copy only manifest entries; never include an adjacent development workspace."""
    from photorecipelab.model_manager import sha256
    if staged.exists():shutil.rmtree(staged)
    staged.mkdir(parents=True)
    for pack in packs:
        if pack.get('release_bundle') is False:
            continue
        source=sample_root.resolve()/pack['id']/pack['version']
        if not source.exists():
            continue
        target=staged/pack['id']/pack['version'];target.mkdir(parents=True)
        for item in pack['files']:
            path=(source/item['name']).resolve()
            if not path.is_relative_to(source.resolve()) or not path.is_file():
                raise ValueError('Invalid sample path: '+item['name'])
            if sha256(path)!=item['sha256']:raise ValueError('Sample checksum failed: '+item['name'])
            dest=target/item['name'];dest.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(path,dest)
        shutil.copy2(source/'verified.json',target/'verified.json')
        (target/'ATTRIBUTION.json').write_text(json.dumps(pack,ensure_ascii=False,indent=2), encoding='utf8')
    return staged


def pin_macos_cms(output):
    """Keep the ICC extension paired with its wheel's LittleCMS library."""
    app = output / 'PhotoStudio.app'
    folder = app / 'Contents' / 'Frameworks' / 'imagecodecs'
    extensions = list(folder.glob('_cms*.so'))
    if not extensions or not (folder / '.dylibs' / 'liblcms2.2.dylib').is_file():
        raise RuntimeError('Frozen imagecodecs LittleCMS runtime is missing')
    # PyInstaller rewrites wheel paths to @rpath. Rawpy/Pillow may ship an
    # older library with the same basename, which cannot serve newer symbols.
    for extension in extensions:
        subprocess.run(['install_name_tool', '-change', '@rpath/liblcms2.2.dylib',
            '@loader_path/.dylibs/liblcms2.2.dylib', str(extension)], check=True)
        subprocess.run(['codesign', '--force', '--sign', '-', str(extension)], check=True)
    # Restore the local ad-hoc signature after changing a bundled Mach-O.
    subprocess.run(['codesign', '--force', '--deep', '--sign', '-', str(app)], check=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, default=ROOT / 'dist' / 'desktop')
    parser.add_argument('--samples', type=Path, help='Verified versioned sample root; large assets remain outside Git')
    parser.add_argument('--runtimes', type=Path, help='Platform runtime directory with runtime.json and third-party notices/sources')
    parser.add_argument('--model-runtime', action='store_true', help='Bundle installed optional torch/transformers runtime; weights download separately')
    args = parser.parse_args()
    output = args.output.resolve()
    notices = collect_notices(output / '.notices', ROOT, models=args.model_runtime)
    studio = stage_studio(output / '.studio-web')
    icon = ROOT / 'apps' / 'desktop' / ('PhotoStudio.icns' if sys.platform == 'darwin' else 'PhotoStudio.ico')
    command = [sys.executable, '-m', 'PyInstaller', '--noconfirm', '--clean', '--windowed', '--onedir',
        '--name', 'PhotoStudio', '--distpath', str(output), '--workpath', str(output / '.build'),
        '--specpath', str(output / '.spec'), '--paths', str(ROOT / 'apps' / 'engine'),
        '--add-data', f'{studio}:studio-web',
        '--add-data', f'{ROOT / "packages" / "contracts"}:packages/contracts',
        '--add-data', f'{notices}:third-party',
        '--collect-all', 'webview', '--collect-all', 'photorecipelab',
        '--collect-all', 'imageio_ffmpeg', '--collect-all', 'rawpy',
        '--hidden-import', 'imagecodecs._cms', '--hidden-import', 'imagecodecs._shared_cython',
        '--collect-submodules', 'uvicorn', '--additional-hooks-dir', str(ROOT/'scripts'/'pyinstaller-hooks'),
        '--recursive-copy-metadata', 'photorecipelab',
        '--copy-metadata', 'pywebview', '--icon', str(icon)]
    if args.samples:
        sys.path.insert(0,str(ROOT/'apps'/'engine'))
        from photorecipelab.sample_packs import manifest, installed
        os.environ['PRL_SAMPLE_ROOT']=str(args.samples.resolve())
        # A release can contain a subset. Present, eligible packs still need
        # valid receipts; excluded non-commercial datasets never enter it.
        missing=[p['id'] for p in manifest()['packs'] if p.get('release_bundle') is not False
                 and (args.samples/p['id']/p['version']).exists() and not installed(p)]
        if missing:parser.error('Sample verification receipts invalid: '+', '.join(missing))
        staged=stage_samples(args.samples,output/'.samples',manifest()['packs'])
        command += ['--add-data', f'{staged}:samples']
    if args.runtimes:
        folder=args.runtimes.resolve()
        config=json.loads((folder/'runtime.json').read_text(encoding='utf8'))
        if not (folder/'THIRD_PARTY.md').is_file():parser.error('Runtime THIRD_PARTY.md is required')
        if config.get('siril') and not (folder/'sources').is_dir():parser.error('Siril corresponding sources and build instructions are required in sources/')
        for key in ('siril','colmap'):
            if config.get(key):
                path=(folder/config[key]).resolve()
                if not path.is_relative_to(folder) or not path.is_file():parser.error('Invalid runtime '+key)
        command += ['--add-data', f'{folder}:runtimes']
    if args.model_runtime:
        command += ['--collect-all','torch','--collect-all','torchvision','--collect-all','transformers','--collect-all','safetensors']
    else:
        command += ['--exclude-module','torch','--exclude-module','torchvision','--exclude-module','transformers','--exclude-module','safetensors']
    if sys.platform == 'darwin':
        command += ['--osx-bundle-identifier', 'org.photostudio.desktop']
    if sys.platform not in {'darwin', 'win32'}:
        parser.error('Native packages are currently configured for macOS and Windows.')
    command.append(str(ROOT / 'apps' / 'desktop' / 'entry.py'))
    engine_source = str(ROOT / 'apps' / 'engine')
    subprocess.run(command, cwd=ROOT, check=True, env={**os.environ, 'PYTHONPATH': engine_source})
    if sys.platform == 'darwin':
        pin_macos_cms(output)
    print(f'Built {output}. Signing/notarization and platform acceptance remain separate release steps.')


if __name__ == '__main__':
    main()
