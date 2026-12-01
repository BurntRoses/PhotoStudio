"""Collect installed dependency licenses beside a local desktop build."""
from importlib.metadata import distribution
import json
from pathlib import Path
import shutil
import subprocess
import sysconfig

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name


def collect_notices(target: Path, root: Path, models=False):
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True, exist_ok=True)
    pending = ['photorecipelab', 'pywebview', 'rawpy', 'pyinstaller']
    seen = set()
    packages = []
    while pending:
        name = canonicalize_name(pending.pop())
        if name in seen:
            continue
        seen.add(name)
        dist = distribution(name)
        licenses = []
        for entry in dist.files or []:
            if any(word in Path(entry).name.lower() for word in ('license', 'copying', 'notice')):
                source = Path(dist.locate_file(entry))
                if source.is_file() and source.suffix.lower() in {'', '.txt', '.md', '.rst'}:
                    destination = target / 'licenses' / name / str(entry)
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(source, destination)
                    licenses.append(str(destination.relative_to(target)))
        packages.append({'name': dist.metadata['Name'], 'version': dist.version,
                         'license': dist.metadata.get('License-Expression') or dist.metadata.get('License'),
                         'project_urls': dist.metadata.get_all('Project-URL') or [], 'files': licenses})
        for raw in dist.requires or []:
            dependency = Requirement(raw)
            if not dependency.marker or any(dependency.marker.evaluate({'extra': extra})
                                            for extra in ('', 'desktop', 'raw', 'package', *(['models'] if models else []))):
                pending.append(dependency.name)
    (target / 'dependencies.json').write_text(json.dumps(sorted(packages, key=lambda p: p['name']),
                                                        ensure_ascii=False, indent=2), encoding='utf8')
    import imageio_ffmpeg
    ffmpeg = subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), '-L'], capture_output=True,
                            text=True, check=True)
    (target / 'FFMPEG-BUILD.txt').write_text(ffmpeg.stdout + ffmpeg.stderr, encoding='utf8')
    shutil.copy2(root / 'LICENSE', target / 'PhotoStudio-LICENSE')
    shutil.copy2(root / 'packages/contracts/licenses/EDSR-PyTorch-MIT.txt', target / 'EDSR-PyTorch-MIT.txt')
    shutil.copy2(root / 'packages/contracts/licenses/Restormer-MIT.txt', target / 'Restormer-MIT.txt')
    python_license = Path(sysconfig.get_path('stdlib')) / 'LICENSE.txt'
    if python_license.is_file():
        shutil.copy2(python_license, target / 'Python-LICENSE.txt')
    shutil.copy2(root / 'docs' / 'operations' / 'DESKTOP_THIRD_PARTY.md', target / 'README.md')
    shutil.copy2(root / 'apps' / 'studio-web' / 'assets' / 'examples' / 'LICENSES.md', target / 'EXAMPLE-LICENSES.md')
    return target
