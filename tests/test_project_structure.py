"""Verify the supported project entry points and documentation."""
from __future__ import annotations
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_entrypoints_and_canonical_docs_present():
    required = (
        'README.md', 'docs/operations/DESKTOP.md',
        'docs/architecture/TECHNICAL_BLUEPRINT.md',
        'docs/operations/LOCAL_DEV.md', 'docs/quality/ACCEPTANCE_MATRIX.md',
        'apps/studio-web/index.html', 'apps/engine/photorecipelab/app.py',
        '启动 PhotoStudio.command',
    )
    assert all((ROOT / x).is_file() for x in required)


def test_doctor_json_does_not_emit_private_paths():
    completed = subprocess.run([sys.executable, str(ROOT/'scripts/doctor.py'), '--json'],
                               capture_output=True, check=True, text=True, timeout=20)
    report = json.loads(completed.stdout)
    assert report['product'] == 'PhotoStudio'
    assert report['host']['python']
    assert 'required_dependencies' in report
    assert 'PhotoStudio_Mac_Acceptance' not in completed.stdout


def test_old_import_overwrite_script_retired():
    assert not (ROOT / '同步到 PhotoStudio.command').exists()
    assert not (ROOT / 'scripts/import-source.sh').exists()


def test_pages_build_keeps_only_the_editor_download(tmp_path):
    subprocess.run([sys.executable, str(ROOT / 'scripts/build_intro.py'), str(tmp_path)],
                   check=True, timeout=20)

    assert {file.name for file in tmp_path.glob('*.html')} == {
        'index.html', 'photo.html', 'PhotoStudio-Browser.html',
    }
    assert 'href="./photo.html"' in (tmp_path / 'index.html').read_text(encoding='utf-8')
    assert 'href="./PhotoStudio-Browser.html" download' in (tmp_path / 'photo.html').read_text(encoding='utf-8')
    offline = (tmp_path / 'PhotoStudio-Browser.html').read_text(encoding='utf-8')
    assert '<script src=' not in offline
    assert '<link rel="stylesheet"' not in offline
    assert 'src="data:image/svg+xml;base64,' in offline
    assert 'async function generatePreview()' in offline
    assert (tmp_path / 'browser-workbench.js').is_file()
    assert (tmp_path / 'intro-controls.js').is_file()
    assert (tmp_path / 'scroll-scenes.js').is_file()
    sequence = tmp_path / 'assets' / 'intro-refined'
    assert len(list(sequence.glob('turntable-?.webp'))) == 10
    assert not list(sequence.glob('orbit-*'))
