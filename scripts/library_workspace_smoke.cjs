#!/usr/bin/env node
// Shared library commands, multi-format queries and method-based licensed samples.
const { runAcceptance } = require('./browser_acceptance.cjs');
const { chooseOption } = require('./browser_helpers.cjs');
const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const path = require('node:path');
const os = require('node:os');
const { execFileSync } = require('node:child_process');

async function main([base, output]) {
  assert(['localhost', '127.0.0.1'].includes(new URL(base).hostname));
  const root = path.resolve(output), repository = path.resolve(__dirname, '..');
  assert(!root.startsWith(repository + path.sep));
  await fs.mkdir(root, { recursive: true });
  const fixtures = await fs.mkdtemp(path.join(os.tmpdir(), 'photostudio-library-inputs-'));
  const prefix = 'library-' + Date.now() + '-';
  const python = path.join(repository, '.venv/bin/python');
  execFileSync(python, ['-c', [
    'from PIL import Image', 'from pathlib import Path', 'import sys',
    'source=Image.open(sys.argv[1]).convert("RGB").resize((192,116))',
    'folder=Path(sys.argv[2]); prefix=sys.argv[3]',
    'source.save(folder/(prefix+"alpha.png"),format="PNG")',
    'source.save(folder/(prefix+"beta.jpg"),format="JPEG",quality=85)',
    'source.save(folder/(prefix+"gamma.tiff"),format="TIFF",compression="raw")',
  ].join('\n'), path.join(repository, 'apps/studio-web/assets/examples/lily-focus-thumb.jpg'), fixtures, prefix]);
  const inputs = (await fs.readdir(fixtures)).map(name => path.join(fixtures, name));
  const expected = inputs.map(file => path.basename(file)).sort();
  const browser = await chromium.launch({ headless: true });
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const page = await context.newPage(), errors = [], checks = [];
  page.on('pageerror', error => errors.push(error.message));
  const check = text => { checks.push(text); console.log('PASS ' + text); };
  const ready = () => page.waitForSelector('html[data-ready=true]');
  const settled = () => page.waitForFunction(() => !document.getAnimations().some(animation => animation.playState === 'running' && animation.effect?.getTiming().iterations !== Infinity));
  const assetNames = () => page.locator('#asset-grid .asset-name').allTextContents();
  const waitNames = names => page.waitForFunction(names => JSON.stringify([...document.querySelectorAll('#asset-grid .asset-name')].map(el => el.textContent)) === JSON.stringify(names) && document.querySelector('#asset-grid').getAttribute('aria-busy') === 'false', names);
  const formatTrigger = page.locator('#asset-format-host button');
  const clearFormats = async () => {
    await formatTrigger.click();
    await page.locator('.format-menu [role=menuitem]').first().click();
    await page.keyboard.press('Escape');
    await page.waitForSelector('.format-menu', { state: 'hidden' });
  };
  const assertCommandRow = async examples => {
    await page.waitForFunction(examples => {
      const section = document.querySelector(examples ? '#examples-page' : '#library-assets');
      const control = document.querySelector(examples ? '#sample-method-filter + .ps-select-host button' : '.library-select-all');
      return section.getClientRects().length > 0 && control.getBoundingClientRect().width > 0 && (examples ? /示例照片|Examples/.test(document.querySelector('#library-title').textContent) : !/示例照片|Examples/.test(document.querySelector('#library-title').textContent));
    }, examples);
    await settled();
    const selectors = ['#library-title', '#asset-search', examples ? '#sample-method-filter + .ps-select-host button' : '.library-select-all', '#grid-view', '#list-view'];
    const geometry = await page.evaluate(selectors => selectors.map(selector => {
      const el = document.querySelector(selector), r = el.getBoundingClientRect();
      return { selector, x: r.x, y: r.y, width: r.width, height: r.height, center: r.y + r.height / 2 };
    }), selectors);
    assert(geometry.every(r => r.width > 0 && r.height > 0 && r.x >= 0 && r.x + r.width <= page.viewportSize().width + 1), JSON.stringify(geometry));
    assert(Math.max(...geometry.map(r => r.center)) - Math.min(...geometry.map(r => r.center)) <= 8, JSON.stringify(geometry));
    assert.equal(await page.locator('.library-command-row:visible').count(), 1);
    assert.equal(await page.locator('#library-page h1:visible').count(), 1);
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    return geometry[0];
  };
  const changeTheme = async value => {
    await page.locator('#settings-button').click();
    await chooseOption(page, '#theme-select', value);
    await page.keyboard.press('Escape'); await settled();
  };
  try {
    await page.goto(base); await ready();
    if (await page.locator('#tour-skip').isVisible()) await page.locator('#tour-skip').click();
    await page.locator('#library-tab').click();
    await page.locator('[data-library-scope=all]').click();
    await page.locator('#file-input').setInputFiles(inputs);
    await page.locator('#asset-search').fill(prefix);
    await page.waitForFunction(prefix => document.querySelectorAll('#asset-grid .asset-card').length === 3 && [...document.querySelectorAll('#asset-grid .asset-name')].every(el => el.textContent.startsWith(prefix)) && document.querySelector('#asset-grid').getAttribute('aria-busy') === 'false', prefix);
    await assertCommandRow(false);
    assert.equal(await page.locator('#library-empty').getByText('或拖入文件', { exact: true }).count(), 1);
    check('licensed lily derivatives import as PNG/JPG/TIFF under the shared one-row library commands');

    await formatTrigger.click();
    assert.equal(await page.locator('.format-menu [role=menuitemcheckbox]').count(), 12);
    assert.equal(await page.locator('.format-menu').evaluate(el => getComputedStyle(el).scrollbarWidth), 'none');
    await page.getByRole('menuitemcheckbox', { name: 'JPG', exact: true }).click();
    await page.getByRole('menuitemcheckbox', { name: 'PNG', exact: true }).click();
    assert.equal(await page.getByRole('menuitemcheckbox', { name: 'JPG', exact: true }).getAttribute('aria-checked'), 'true');
    assert.equal(await page.getByRole('menuitemcheckbox', { name: 'PNG', exact: true }).getAttribute('aria-checked'), 'true');
    assert.equal(await page.getByRole('menuitemcheckbox', { name: 'NEF', exact: true }).getAttribute('aria-checked'), 'false');
    assert(await page.locator('.format-menu').isVisible());
    await page.keyboard.press('Escape');
    await page.waitForFunction(() => document.activeElement?.closest('#asset-format-host'));
    assert.equal(await formatTrigger.evaluate(el => getComputedStyle(el).outlineStyle), 'none');
    await page.waitForFunction(() => document.querySelectorAll('#asset-grid .asset-card').length === 2 && document.querySelector('#asset-grid').getAttribute('aria-busy') === 'false');
    assert.deepEqual((await assetNames()).sort(), expected.filter(name => !name.endsWith('.tiff')));
    check('actual Radix checkbox menu retains multiple formats, stays open and returns ringless focus with Escape');

    await clearFormats();
    await chooseOption(page, '#asset-sort', 'name');
    if (await page.locator('#asset-sort-direction').getAttribute('aria-pressed') === 'true') await page.locator('#asset-sort-direction').click();
    await waitNames(expected);
    await page.locator('#asset-sort-direction').click(); await waitNames([...expected].reverse());
    await chooseOption(page, '#asset-sort', 'size');
    const sizes = Object.fromEntries(await Promise.all(inputs.map(async file => [path.basename(file), (await fs.stat(file)).size])));
    const bySize = [...expected].sort((a, b) => sizes[b] - sizes[a]);
    await waitNames(bySize);
    await page.locator('#asset-sort-direction').click(); await waitNames([...bySize].reverse());
    await chooseOption(page, '#asset-sort', 'newest');
    const imported = await (await context.request.get(base + '/api/assets?' + new URLSearchParams({ q: prefix, sort: 'newest', direction: 'asc' }))).json();
    await waitNames(imported.items.map(item => item.name));
    await page.locator('#asset-sort-direction').click();
    const reversed = await (await context.request.get(base + '/api/assets?' + new URLSearchParams({ q: prefix, sort: 'newest', direction: 'desc' }))).json();
    await waitNames(reversed.items.map(item => item.name));
    check('file name, size and import time each use an independent ascending/descending control and real query order');

    const press = page.locator('#list-view'); await page.mouse.move(2, 2); await settled();
    const idle = await press.evaluate(el => getComputedStyle(el).backgroundColor);
    await press.hover(); await page.mouse.down();
    await page.waitForFunction(() => document.querySelector('#list-view').dataset.press === 'true');
    assert.notEqual(await press.evaluate(el => getComputedStyle(el).backgroundColor), idle);
    await page.mouse.up(); await page.waitForFunction(() => !document.querySelector('#list-view').hasAttribute('data-press')); await settled();
    assert.equal(await page.locator('#asset-grid').evaluate(el => el.classList.contains('asset-list')), true);
    await press.focus(); assert.equal(await press.evaluate(el => getComputedStyle(el).outlineStyle), 'none');
    await page.emulateMedia({ reducedMotion: 'reduce' });
    const grid = page.locator('#grid-view'); await grid.focus(); await page.keyboard.down('Space');
    assert.equal(await grid.getAttribute('data-press'), 'true');
    assert.equal(await grid.evaluate(el => el.style.transform), '');
    await page.keyboard.up('Space'); await page.emulateMedia({ reducedMotion: 'no-preference' });
    check('pointer and keyboard presses change the actual control surface; reduced motion retains feedback without scaling');

    await page.locator('#select-assets').check();
    assert.equal(await page.locator('#asset-grid .asset-card.selected').count(), 3);
    await page.locator('#trash-assets').click();
    await page.waitForFunction(() => document.querySelectorAll('#asset-grid .asset-card').length === 0 && document.querySelector('#asset-grid').getAttribute('aria-busy') === 'false');
    const normalHeader = await assertCommandRow(false);
    await page.locator('[data-library-scope=trash]').click();
    await page.waitForFunction(() => document.querySelectorAll('#asset-grid .asset-card').length === 3 && document.querySelector('#asset-grid').getAttribute('aria-busy') === 'false');
    const trashHeader = await assertCommandRow(false);
    assert(Math.abs(normalHeader.y - trashHeader.y) <= 1);
    await page.locator('#select-assets').check(); await page.locator('#restore-assets').click();
    await page.locator('[data-library-scope=all]').click();
    await page.waitForFunction(() => document.querySelectorAll('#asset-grid .asset-card').length === 3 && document.querySelector('#asset-grid').getAttribute('aria-busy') === 'false');
    check('all assets and trash share header geometry, selection and reversible restore');

    await page.locator('#examples-button').click();
    await page.waitForSelector('.example-card'); await settled();
    await assertCommandRow(true);
    assert.equal(await page.locator('#example-filters,[data-example-filter],#examples-title').count(), 0);
    assert.equal(await page.locator('#asset-format-host').isVisible(), false);
    assert.equal(await page.locator('.example-content > small').count(), 0);
    assert.equal(await page.locator('#examples-page').evaluate(el => el.closest('dialog')), null);
    await page.locator('#asset-search').fill('Samantha');
    await page.waitForFunction(() => document.querySelectorAll('.example-card:not(.hidden)').length === 1);
    await page.locator('#asset-search').fill('');
    const recipes = await (await context.request.get(base + '/api/algorithm-examples')).json();
    for (const recipe of recipes.items) {
      const source = page.locator(`[data-example="sequence:${recipe.pack_id}"] .sample-method-choice`);
      assert.equal(await source.locator(`option[value="${recipe.method}"]`).count(), 1, recipe.method);
    }
    await chooseOption(page, '#sample-method-filter', 'clahe'); await settled();
    const visibleChoices = await page.locator('.example-card:visible .sample-method-choice').evaluateAll(nodes => nodes.map(el => [...el.options].map(option => option.value)));
    assert(visibleChoices.length >= 4 && visibleChoices.every(values => values.includes('clahe')));
    assert.equal(await page.locator('[data-example="photo:portrait"] .sample-method-choice').inputValue(), 'clahe');
    check('sample search and processing-type view use compatible per-card choices and the actual algorithm recipe manifest');

    await chooseOption(page, '#sample-method-filter', 'focus'); await settled();
    const sequence = page.locator('.example-card:visible').first(), info = sequence.locator('.sample-info-trigger');
    await info.scrollIntoViewIfNeeded(); await settled();
    const headerBefore = await page.locator('#library-title').boundingBox();
    const scrollBefore = await page.locator('#example-scroll').evaluate(el => el.scrollTop);
    const cardBefore = await sequence.boundingBox();
    await info.click(); await settled();
    const popover = page.locator('.rt-PopoverContent.sample-info-popover');
    assert.equal(await popover.count(), 1); assert.equal(await popover.locator('.sample-space').count(), 1);
    assert.equal(await popover.locator('.sample-attribution a[target=_blank]').count(), 2);
    assert.equal(await popover.locator('dl,h4').count(), 0);
    assert.equal(await popover.getByText('素材说明', { exact: true }).count(), 0);
    assert.deepEqual(await sequence.boundingBox(), cardBefore);
    assert(Math.abs((await page.locator('#library-title').boundingBox()).y - headerBefore.y) <= 1);
    assert(Math.abs(await page.locator('#example-scroll').evaluate(el => el.scrollTop) - scrollBefore) <= 1);
    await page.screenshot({ path: path.join(root, 'sample-info.png') });
    await page.keyboard.press('Escape');
    await page.waitForFunction(() => document.activeElement?.classList.contains('sample-info-trigger'));
    assert.equal(await info.evaluate(el => getComputedStyle(el).outlineStyle), 'none');
    check('sample information contains required space and concise attribution without expanding cards or moving page scroll');

    await chooseOption(page, '#sample-method-filter', '');
    await page.locator('#list-view').click(); await settled();
    assert.equal(await page.locator('#example-cards').evaluate(el => el.classList.contains('example-list')), true);
    assert.equal(await page.locator('#example-cards .sample-state').evaluateAll(nodes => nodes.every(el => el.closest('.example-actions'))), true);
    const gaps = await page.locator('.example-card:visible .example-content').evaluateAll(nodes => nodes.slice(0, 4).map(el => parseFloat(getComputedStyle(el).rowGap)));
    assert(gaps.every(gap => gap <= 16));
    await page.locator('#grid-view').click();
    check('sample list/grid uses the shared view controls with compact information and status in the action row');

    for (const theme of ['dark', 'light']) {
      await changeTheme(theme);
      for (const width of [1024, 1280, 1440, 1920]) {
        await page.setViewportSize({ width, height: width === 1024 ? 768 : 900 }); await settled();
        await assertCommandRow(true);
        const firstInfo = page.locator('.example-card:visible .sample-info-trigger').first();
        await firstInfo.click(); await settled();
        const bounds = await page.locator('.sample-info-popover').boundingBox();
        assert(bounds.x >= 0 && bounds.y >= 0 && bounds.x + bounds.width <= width + 1 && bounds.y + bounds.height <= page.viewportSize().height + 1);
        await page.keyboard.press('Escape');
        await page.locator('[data-library-scope=all]').click(); await settled(); await assertCommandRow(false);
        await page.locator('[data-library-scope=trash]').click(); await settled(); await assertCommandRow(false);
        await page.locator('#examples-button').click(); await settled(); await assertCommandRow(true);
      }
      await page.screenshot({ path: path.join(root, `library-samples-${theme}.png`) });
    }
    check('1024/1280/1440/1920px dark/light layouts keep one command row across assets, trash and samples with bounded overlays');

    await page.setViewportSize({ width: 1440, height: 900 });
    await page.locator('#settings-button').click(); await chooseOption(page, '#language-select', 'en'); await page.keyboard.press('Escape'); await settled();
    assert.equal(await page.locator('html').getAttribute('lang'), 'en');
    assert.equal(await page.locator('#library-title').textContent(), 'Examples');
    await assertCommandRow(true);
    await page.locator('[data-example="photo:portrait"] .sample-info-trigger').click(); await settled();
    assert.equal(await page.locator('.sample-info-heading h3').textContent(), 'Sample details');
    await page.keyboard.press('Escape');
    await page.locator('#settings-button').click(); await chooseOption(page, '#language-select', 'zh-CN'); await page.keyboard.press('Escape');
    check('shared sample commands, method choices and concise information survive an English/Chinese round trip');

    await chooseOption(page, '#sample-method-filter', 'clahe');
    await chooseOption(page, '[data-example="photo:portrait"] .sample-method-choice', 'develop');
    assert.equal(await page.locator('[data-example="photo:portrait"] .sample-method-choice').inputValue(), 'develop');
    await chooseOption(page, '[data-example="photo:portrait"] .sample-method-choice', 'clahe');
    await page.locator('[data-example="photo:portrait"] [data-example-action]').click();
    await page.waitForFunction(() => document.querySelector('#mobile-module').value === 'clahe' && document.querySelector('#task-page').getClientRects().length > 0);
    await page.waitForFunction(() => document.querySelector('#workflow-process').getClientRects().length > 0 && /候选|结果|成品/.test(document.querySelector('#process-button').textContent), null, { timeout: 240000 });
    const jobs = await (await context.request.get(base + '/api/jobs?limit=200')).json();
    assert(jobs.items.some(job => job.method === 'clahe' || job.settings?.method === 'clahe'));
    await page.screenshot({ path: path.join(root, 'sample-processing.png') });
    check('a per-card processing choice imports the licensed NASA photo and completes the actual CLAHE process');
    assert.deepEqual(errors, []);
    await fs.writeFile(path.join(root, 'library-workspace-report.json'), JSON.stringify({ result: 'PASS', browser: browser.version(), checks, errors }, null, 2));
  } catch (error) {
    await page.screenshot({ path: path.join(root, 'failure.png') }).catch(() => {});
    await fs.writeFile(path.join(root, 'failure-state.json'), JSON.stringify(await page.evaluate(() => ({ header: document.querySelector('.library-command-row').outerHTML, examples: document.querySelector('#examples-page').outerHTML.slice(0, 500), title: document.querySelector('#library-title').textContent, controls: [...document.querySelectorAll('#sample-method-filter + .ps-select-host button')].map(el => ({ html: el.outerHTML, rect: el.getBoundingClientRect().toJSON() })) })), null, 2));
    await fs.writeFile(path.join(root, 'library-workspace-report.json'), JSON.stringify({ result: 'FAIL', browser: browser.version(), checks, errors, failure: error.message }, null, 2));
    throw error;
  } finally {
    await browser.close(); await fs.rm(fixtures, { recursive: true, force: true });
  }
}
if (require.main === module) runAcceptance(main).catch(error => { console.error(error); process.exitCode = 1; });
module.exports = { main };
