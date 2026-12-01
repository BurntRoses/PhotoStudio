#!/usr/bin/env python3
"""Build the PhotoStudio GitHub Pages site."""

import argparse
import base64
import json
import re
import shutil
from pathlib import Path


INTRO = Path(__file__).resolve().parents[1] / 'apps' / 'studio-web' / 'intro'
MEDIA = re.compile(r'(<script id="intro-media" type="application/json">)(.*?)(</script>)', re.S)


def build(output):
    html = (INTRO / 'index.html').read_text(encoding='utf-8')
    media_match, = MEDIA.finditer(html)
    media = json.loads(media_match[2])
    output.mkdir(parents=True, exist_ok=True)
    for relative in set(media.values()):
        source = (INTRO / relative).resolve()
        if not source.is_relative_to(INTRO) or not source.is_file():
            raise ValueError(f'Missing or invalid Intro asset: {relative}')
        destination = output / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
    for filename in ('intro.css', 'intro.js', 'auto-playback.js', 'intro-controls.js', 'turntable-motion.js'):
        shutil.copy2(INTRO / filename, output / filename)
    shutil.copytree(INTRO / 'LICENSES', output / 'LICENSES', dirs_exist_ok=True)
    shutil.copy2(INTRO.parent / 'assets' / 'app-icon.svg', output / 'app-icon.svg')

    editor = INTRO.parent
    browser = (editor / 'browser.html').read_text(encoding='utf-8')
    offline = browser
    for filename in ('src/tokens.css', 'browser-workbench.css', 'browser-workbench.js', 'assets/brand-mark.svg'):
        destination = output / filename
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(editor / filename, destination)
        if filename.endswith('.css'):
            link = f'<link rel="stylesheet" href="./{filename}">'
            offline = offline.replace(link, '<style>\n' + destination.read_text(encoding='utf-8') + '</style>')
        elif filename.endswith('.js'):
            script = destination.read_text(encoding='utf-8').replace('</script', r'<\/script')
            offline = offline.replace(f'<script src="./{filename}"></script>', f'<script>\n{script}</script>')
        else:
            icon = base64.b64encode(destination.read_bytes()).decode('ascii')
            offline = offline.replace(f'src="./{filename}"', f'src="data:image/svg+xml;base64,{icon}"')
    browser = browser.replace('<div class="top-actions">', '<div class="top-actions">\n      '
        '<a class="offline" href="./PhotoStudio-Browser.html" download>下载离线版</a>', 1)
    (output / 'photo.html').write_text(browser, encoding='utf-8')
    (output / 'PhotoStudio-Browser.html').write_text(offline, encoding='utf-8')

    html = html.replace('../assets/app-icon.svg', './app-icon.svg').replace(
        '<a class="chrome-cta" data-open-studio', '<a class="chrome-cta browser-cta" href="./photo.html">浏览器工作台</a>\n'
        '      <a class="chrome-cta" data-open-studio', 1).replace(
        '<div class="start-actions" data-reveal-beat>', '<div class="start-actions" data-reveal-beat>'
        '<a class="action" href="./photo.html">浏览器工作台<svg><use href="#arrow"/></svg></a>', 1)
    (output / 'index.html').write_text(html, encoding='utf-8')
    (output / '.nojekyll').touch()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    options = parser.parse_args()
    build(options.output)
