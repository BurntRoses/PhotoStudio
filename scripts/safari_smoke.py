#!/usr/bin/env python3
"""Run the real Safari import/process/export flow against a local engine.

Install selenium in the development environment and enable Safari remote
automation. Inputs, screenshots and downloaded products stay outside Git.
"""
from __future__ import annotations

import argparse
from contextlib import suppress
import hashlib
import json
from pathlib import Path
from time import perf_counter
from urllib.parse import urlparse

import httpx
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.remote.file_detector import UselessFileDetector
from selenium.webdriver.remote.client_config import ClientConfig
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import Select, WebDriverWait


def run(args):
    inputs = [p.expanduser().resolve(strict=True) for p in args.input]
    if len(set(inputs)) != len(inputs):
        raise ValueError('Safari 文件选择器需要不同文件路径；同图测试请创建本机副本')
    root = args.output_dir.expanduser().resolve()
    repo = Path(__file__).resolve().parents[1]
    if root.is_relative_to(repo):
        raise ValueError('验收产物目录应位于仓库之外')
    if any(urlparse(url).hostname not in {'localhost', '127.0.0.1', '::1'}
           for url in [args.url, args.driver_url]):
        raise ValueError('Safari 验收使用本机引擎地址')
    root.mkdir(parents=True, exist_ok=True)
    (root / 'safari-report.json').unlink(missing_ok=True)
    hashes = {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in inputs}
    if args.identity and len(set(hashes.values())) != 1:
        raise ValueError('--identity 使用同一张照片的不同文件副本')
    options = webdriver.SafariOptions()
    print('Safari: creating session', flush=True)
    driver = webdriver.Remote(command_executor=args.driver_url, options=options,
                              client_config=ClientConfig(args.driver_url, timeout=30))
    (root / 'safari-session.json').write_text(json.dumps({'session_id': driver.session_id}))
    driver.file_detector = UselessFileDetector()
    wait = WebDriverWait(driver, 180)
    started = perf_counter()
    try:
        driver.set_window_size(1440, 1000)
        driver.get(args.url)
        driver.set_script_timeout(30)
        studio_window = driver.current_window_handle
        print('Safari: importing files', flush=True)
        wait.until(lambda d: d.execute_script('return document.documentElement.dataset.ready === "true"'))
        skip = driver.find_element(By.ID, 'tour-skip')
        if skip.is_displayed():
            skip.click()
        driver.find_element(By.ID, 'new-task').click()
        wait.until(lambda d: len(d.find_elements(By.CSS_SELECTOR, '.module-item')) == 23)
        wait.until(lambda d: d.execute_script('return document.documentElement.dataset.ready === "true"'))
        driver.find_element(By.CSS_SELECTOR, f'[data-method="{args.method}"]').click()
        wait.until(lambda d: d.find_element(By.CSS_SELECTOR, f'[data-method="{args.method}"]').get_attribute('aria-selected') == 'true')
        driver.find_element(By.ID, 'file-input').send_keys('\n'.join(str(p) for p in inputs))
        wait.until(lambda d: d.find_element(By.ID, 'asset-count').text == str(len(inputs)))
        wait.until(EC.element_to_be_clickable((By.ID, 'process-button')))
        print('Safari: imported and preflight ready', flush=True)
        wait.until(lambda d: d.execute_script(
            "return [...document.querySelectorAll('#filmstrip img')].every(i=>i.complete&&i.naturalWidth>0)"))
        driver.find_element(By.CSS_SELECTOR, '[data-tab="settings"]').click()
        Select(driver.find_element(By.ID, 'resolution')).select_by_value('0')
        if args.tiff_linear:
            control = driver.find_element(By.CSS_SELECTOR, '[data-param="tiff_linear"]')
            driver.execute_script("arguments[0].scrollIntoView({block:'center'})", control)
            Select(control).select_by_value('on')
        driver.find_element(By.ID, 'settings-button').click()
        for theme in ['light', 'dark']:
            Select(driver.find_element(By.ID, 'theme-select')).select_by_value(theme)
            assert driver.execute_script('return document.documentElement.dataset.theme') == theme
            driver.save_screenshot(str(root / f'safari-{theme}.png'))
        driver.find_element(By.CSS_SELECTOR, '[data-panel="settings"] [data-action="close"]').click()
        process_start = perf_counter()
        if args.keyboard:
            driver.find_element(By.TAG_NAME, 'body').send_keys(Keys.COMMAND, Keys.ENTER)
        else:
            driver.find_element(By.ID, 'process-button').click()
        print('Safari: processing', flush=True)
        wait.until(lambda d: len(d.find_elements(By.CSS_SELECTOR, '#result-list a.output-item')) > 0)
        wait.until(lambda d: d.execute_script(
            "const i=document.querySelector('#result-image');return i.complete&&i.naturalWidth>0"))
        wait.until(EC.element_to_be_clickable((By.ID, 'process-button')))
        elapsed = perf_counter() - process_start
        assert driver.find_element(By.ID, 'save-button').is_enabled()
        driver.find_element(By.CSS_SELECTOR, '[data-view="compare"]').click()
        wait.until(EC.visibility_of_element_located((By.ID, 'compare-slider')))
        driver.save_screenshot(str(root / 'safari-result.png'))
        wide_viewport = driver.execute_script('return [innerWidth,innerHeight]')
        links = [(a.get_attribute('download'), a.get_attribute('href'))
                 for a in driver.find_elements(By.CSS_SELECTOR, '#result-list a.output-item')]
        downloaded = {}
        with httpx.Client(timeout=60, trust_env=False) as client:
            for name, url in links:
                response = client.get(url)
                response.raise_for_status()
                (root / name).write_bytes(response.content)
                downloaded[name] = hashlib.sha256(response.content).hexdigest()
        checksums = root / 'precision_checksums.json'
        if checksums.is_file():
            for name, digest in json.loads(checksums.read_text())['sha256'].items():
                assert downloaded[name] == digest, name
        pixel_readback = None
        if args.method == 'precision_average':
            import numpy as np
            import tifffile
            pixels = tifffile.imread(root / 'linear_average_16bit.tiff')
            assert pixels.dtype == np.uint16 and pixels.ndim == 3 and pixels.shape[2] == 3
            pixel_readback = {'dtype': str(pixels.dtype), 'shape': list(pixels.shape)}
            if args.identity:
                if inputs[0].suffix.lower() in {'.tif', '.tiff'}:
                    with tifffile.TiffFile(inputs[0]) as source:
                        orientation = source.pages[0].tags.get('Orientation')
                        if orientation and orientation.value != 1:
                            raise ValueError('--identity TIFF 使用已归一化方向的样片')
                    expected = tifffile.imread(inputs[0])
                else:
                    import rawpy
                    with rawpy.imread(str(inputs[0])) as source:
                        expected = source.postprocess(output_bps=16, gamma=(1, 1),
                            no_auto_bright=True, use_camera_wb=True, output_color=rawpy.ColorSpace.sRGB)
                np.testing.assert_array_equal(pixels, expected)
                pixel_readback['max_pixel_error'] = 0
        # Trigger the actual Studio download control; product bytes above are
        # independently fetched for checksum and pixel readback.
        driver.find_element(By.ID, 'save-button').click()
        driver.switch_to.window(studio_window)
        assert driver.find_element(By.ID, 'process-button').is_enabled()
        if args.reopen:
            driver.refresh()
            wait.until(EC.element_to_be_clickable((By.ID, 'history-button'))).click()
            job_id = driver.execute_script("return localStorage.getItem('photostudio.lastJob')")
            wait.until(lambda d: d.execute_script("""
                const item = document.querySelector(`.history-item[data-job-id="${arguments[0]}"]`);
                if (!item || item.disabled) return false;
                item.click();
                return true;
            """, job_id))
            driver.find_element(By.CSS_SELECTOR, '[data-panel="jobs"] [data-action="close"]').click()
            driver.find_element(By.ID, 'panels-button').click()
            driver.find_element(By.CSS_SELECTOR, '[data-open-panel="output"]').click()
            wait.until(lambda d: len(d.find_elements(By.CSS_SELECTOR, '#result-list a.output-item')) > 0)
            wait.until(lambda d: d.execute_script(
                "const i=document.querySelector('#result-image');return i.complete&&i.naturalWidth>0"))
            assert [(a.get_attribute('download'), a.get_attribute('href'))
                    for a in driver.find_elements(By.CSS_SELECTOR, '#result-list a.output-item')] == links
        media_checks = []
        if args.media:
            media_inputs = []
            for index in range(4):
                copied = root / f'media-{index}{inputs[0].suffix}'
                copied.write_bytes(inputs[0].read_bytes())
                media_inputs.append(copied)
            driver.find_element(By.ID, 'new-task').click()
            driver.find_element(By.ID, 'file-input').send_keys('\n'.join(str(p) for p in media_inputs))
            wait.until(lambda d: d.find_element(By.ID, 'asset-count').text == '4')
            wait.until(EC.element_to_be_clickable((By.ID, 'process-button')))
            for method in ['timelapse', 'deflicker', 'spin360']:
                driver.find_element(By.CSS_SELECTOR, f'[data-method="{method}"]').click()
                wait.until(EC.element_to_be_clickable((By.ID, 'process-button')))
                Select(driver.find_element(By.ID, 'resolution')).select_by_value('1600')
                old = driver.execute_script("return localStorage.getItem('photostudio.lastJob')")
                driver.find_element(By.ID, 'process-button').click()
                wait.until(lambda d: d.execute_script("return localStorage.getItem('photostudio.lastJob')!==arguments[0]", old))
                wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, '.task-tab.active .tab-status.finished')))
                if method == 'spin360':
                    wait.until(EC.visibility_of_element_located((By.ID, 'result-html')))
                    driver.switch_to.frame(driver.find_element(By.ID, 'result-html'))
                    wait.until(EC.presence_of_element_located((By.TAG_NAME, 'img')))
                    driver.switch_to.default_content()
                else:
                    driver.execute_script("const v=document.querySelector('#result-video');v.muted=true;v.play()")
                    wait.until(lambda d: d.execute_script("return document.querySelector('#result-video').readyState>=2"))
                driver.refresh()
                wait.until(lambda d: d.execute_script('return document.documentElement.dataset.ready === "true"'))
                wait.until(EC.visibility_of_element_located((By.ID, 'result-html' if method == 'spin360' else 'result-video')))
                media_checks.append(method + ' playback and refresh')
            driver.find_element(By.CSS_SELECTOR, '[data-method="average"]').click()
            wait.until(EC.element_to_be_clickable((By.ID, 'process-button')))
            driver.find_element(By.CSS_SELECTOR, '[data-tab="inspect"]').click()
            driver.find_element(By.ID, 'preprocess-button').click()
            wait.until(lambda d: d.find_element(By.ID, 'use-aligned').is_displayed())
            driver.refresh()
            wait.until(lambda d: d.execute_script('return document.documentElement.dataset.ready === "true"'))
            driver.find_element(By.CSS_SELECTOR, '[data-tab="inspect"]').click()
            driver.find_element(By.ID, 'use-aligned').click()
            wait.until(EC.element_to_be_clickable((By.ID, 'process-button')))
            assert not driver.find_element(By.ID, 'auto-align').is_selected()
            media_checks.append('registration, refresh and aligned adoption')
        requested_narrow = [780, 900]
        driver.set_window_size(*requested_narrow)
        assert driver.execute_script('return document.documentElement.scrollWidth<=innerWidth')
        resized_viewport = driver.execute_script('return [innerWidth,innerHeight]')
        viewport_resize_supported = resized_viewport[0] <= 860
        screenshot_name = 'safari-narrow.png' if viewport_resize_supported else 'safari-window-size-limited.png'
        driver.save_screenshot(str(root / screenshot_name))
        print('Safari: export and viewport checks complete', flush=True)
        assert all(hashlib.sha256(p.read_bytes()).hexdigest() == hashes[str(p)] for p in inputs)
        result = {'result': 'PASS', 'browser': driver.capabilities.get('browserVersion'),
                  'method': args.method, 'input_count': len(inputs),
                  'process_and_poll_seconds': round(elapsed, 3),
                  'total_seconds': round(perf_counter() - started, 3),
                  'outputs': downloaded, 'inputs_unchanged': True,
                  'pixel_readback': pixel_readback, 'history_reopen': args.reopen,
                  'media_checks': media_checks,
                  'start_control': 'command-enter' if args.keyboard else 'button',
                  'themes': ['light', 'dark'],
                  'viewports': {'wide_actual': wide_viewport,
                                'narrow_requested': requested_narrow,
                                'after_resize_actual': resized_viewport,
                                'narrow_tested': viewport_resize_supported}}
        (root / 'safari-report.json').write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
        return result
    except Exception as exc:
        (root / 'safari-report.json').write_text(json.dumps({
            'result': 'FAIL', 'error_type': type(exc).__name__, 'message': str(exc)
        }, ensure_ascii=False, indent=2) + '\n')
        with suppress(Exception):
            driver.save_screenshot(str(root / 'safari-failure.png'))
            (root / 'safari-failure.html').write_text(driver.page_source)
        raise
    finally:
        with suppress(Exception):
            driver.quit()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', default='http://127.0.0.1:8765')
    parser.add_argument('--driver-url', default='http://127.0.0.1:4444')
    parser.add_argument('--input', type=Path, nargs='+', required=True)
    parser.add_argument('--output-dir', type=Path, required=True)
    parser.add_argument('--method', default='precision_average', choices=['precision_average'])
    parser.add_argument('--tiff-linear', action='store_true')
    parser.add_argument('--identity', action='store_true',
                        help='验证重复同图的全分辨率 uint16 输出逐像素一致')
    parser.add_argument('--reopen', action='store_true', help='刷新 Studio 并从最近任务重新打开结果')
    parser.add_argument('--media', action='store_true', help='增加视频、360°和配准的 Safari 实测')
    parser.add_argument('--keyboard', action='store_true', help='使用 Command+Enter 启动任务')
    args = parser.parse_args()
    print(json.dumps(run(args), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
