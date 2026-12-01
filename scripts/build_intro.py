#!/usr/bin/env python3
"""Build the PhotoStudio GitHub Pages site."""

import argparse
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
    for filename in ('intro.css', 'intro.js', 'auto-playback.js'):
        shutil.copy2(INTRO / filename, output / filename)
    shutil.copytree(INTRO / 'LICENSES', output / 'LICENSES', dirs_exist_ok=True)
    shutil.copy2(INTRO.parent / 'assets' / 'app-icon.svg', output / 'app-icon.svg')

    editor = INTRO.parent / 'browser.html'
    browser = editor.read_text(encoding='utf-8')
    script_match = re.search(r'\n  <script>\n(.*?)\n  </script>', browser, re.S)
    if not script_match:
        raise ValueError('Browser editor script is missing')
    (output / 'browser.js').write_text(script_match.group(1) + '\n', encoding='utf-8')
    browser = browser[:script_match.start()] + '\n  <script src="./browser.js"></script>' + browser[script_match.end():]
    browser = browser.replace('  </header>', '    <a class="offline" href="./PhotoStudio-Browser.html" download>下载离线版</a>\n  </header>', 1)
    (output / 'photo.html').write_text(browser, encoding='utf-8')
    shutil.copy2(editor, output / 'PhotoStudio-Browser.html')

    html = html.replace('../assets/app-icon.svg', './app-icon.svg').replace(
        '<a class="chrome-cta" data-open-studio', '<a class="chrome-cta" href="./photo.html">浏览器修图</a>\n'
        '      <a class="chrome-cta" data-open-studio', 1)
    (output / 'index.html').write_text(html, encoding='utf-8')
    (output / '.nojekyll').touch()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    options = parser.parse_args()
    build(options.output)
