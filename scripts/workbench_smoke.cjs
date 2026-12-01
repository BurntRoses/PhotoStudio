#!/usr/bin/env node
/* Real browser integration against an isolated loopback workspace. Evidence stays outside Git. */
const { runAcceptance } = require('./browser_acceptance.cjs');
const { chooseOption, chooseMethod, chooseStage } = require('./browser_helpers.cjs');
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const path = require('node:path');
const { chromium } = require('playwright');
async function main(args) {
  const [base = 'http://127.0.0.1:8765', output, ...inputs] =
    args;
  assert(['localhost', '127.0.0.1'].includes(new URL(base).hostname));
  assert(inputs.length >= 2);
  const root = path.resolve(output);
  assert(!root.startsWith(path.resolve(__dirname, '..') + path.sep));
  await fs.mkdir(root, { recursive: true });
  const browser = await chromium.launch({ headless: true });
  const context = await browser.newContext({
    viewport: { width: 1440, height: 960 },
    acceptDownloads: true,
  });
  const page = await context.newPage(),
    errors = [];
  page.on('pageerror', (e) => errors.push(e.message));
  const report = { result: 'FAIL', browser: browser.version(), checks: [], errors };
  const check = (s) => {
    report.checks.push(s);
    console.log('PASS ' + s);
  };
  const ready = () => page.waitForFunction(() => document.documentElement.dataset.ready === 'true');
  const processingReady = () =>
    page.waitForFunction(() => !document.querySelector('#process-button').disabled);
  const primary = page.locator('#process-button');
  const confirmPrecision = async () => {
    await page.waitForFunction(() => document.querySelector('#process-button').textContent.includes('打开候选检查'), null, { timeout: 240000 });
    assert(await page.locator('#save-button').isDisabled());
    await primary.click();
    await primary.getByText('确认线性候选', { exact: true }).waitFor({ state: 'visible' });
    await primary.click();
    await page.waitForFunction(() => document.querySelector('#process-button').textContent.includes('查看结果与导出'), null, { timeout: 240000 });
  };
  const panel = async (id) => {
    if(await page.locator('#information-toggle').getAttribute('aria-expanded')==='false')await page.locator('#information-toggle').click();
    if (id === 'output') await page.locator('[data-info-tab="results"]').click();
    else if (id === 'information') await page.locator('[data-info-tab="details"]').click();
  };
  try {
    await page.goto(base);
    await ready();
    await page.locator('#tour-skip').click();
    assert(await page.locator('#library-page').isVisible());
    await page.locator('#file-input').setInputFiles(inputs);
    await page.waitForFunction(
      () =>
        !document.querySelector('#import-button').disabled &&
        document.querySelector('#asset-grid').getAttribute('aria-busy') === 'false',
    );
    const extension = path.extname(inputs[0]).slice(1).toLowerCase();
    if (inputs.every((f) => path.extname(f).slice(1).toLowerCase() === extension)) {
      await page.locator('#asset-format-host .format-filter-trigger').click();
      const formatMenu = page.locator('.format-menu');
      await formatMenu.getByRole('menuitem', { name: '所有格式', exact: true }).click();
      const filtered = page.waitForResponse(response => {
        const url = new URL(response.url());
        return url.pathname === '/api/assets' && url.searchParams.get('format') === extension;
      });
      const formatChoice = formatMenu.getByRole('menuitemcheckbox', { name: extension.toUpperCase(), exact: true });
      await formatChoice.click();
      assert.equal(await formatChoice.getAttribute('aria-checked'), 'true');
      assert.ok((await filtered).ok());
      await page.keyboard.press('Escape');
      await page.waitForFunction(
        () => document.querySelector('#asset-grid').getAttribute('aria-busy') === 'false',
      );
    }
    const collectionName = '验收集合 ' + Date.now();
    await page.locator('#new-collection').click();
    await page.locator('#name-value').fill(collectionName);
    await page.locator('#name-dialog button[value="save"]').click();
    await page.waitForFunction(
      (name) => document.querySelector('#library-title').textContent === name,
      collectionName,
    );
    await page.locator('[data-library-scope="all"]').click();
    await page.waitForFunction(
      () => document.querySelector('#asset-grid').getAttribute('aria-busy') === 'false',
    );
    for (let i = 0; i < inputs.length; i++) await page.locator('.asset-card input').nth(i).check();
    const collection = await page
      .locator('#add-to-collection option')
      .filter({ hasText: collectionName })
      .getAttribute('value');
    await chooseOption(page, '#add-to-collection', collection);
    await page.locator(`[data-collection="${collection}"]`).click();
    await page.waitForFunction(
      (n) => document.querySelectorAll('.asset-card').length >= n,
      inputs.length,
    );
    await page.locator('#select-assets').check();
    await page.locator('#create-from-assets').click();
    await page.locator('[data-processing="precision_average"]').click();
    await page.waitForFunction(() => document.querySelectorAll('#filmstrip [data-item]').length >= 2);
    const first = await page.locator('.task-tab.active').getAttribute('data-task');
    await chooseMethod(page, 'precision_average');
    await chooseStage(page,'settings');
    if (inputs.every((f) => /\.tiff?$/i.test(f)))
      await chooseOption(page, '[data-param="tiff_linear"]', 'on');
    await processingReady();
    await page.waitForFunction(() => document.querySelector('#base-image').naturalWidth > 0);
    check('library import, collection membership, task from shared assets');
    assert(await page.locator('[data-field="precision_clip_sigma"]').isHidden());
    await chooseOption(page, '[data-param="precision_reject"]', 'mad');
    assert(await page.locator('[data-field="precision_clip_sigma"]').isVisible());
    await chooseOption(page, '[data-param="precision_reject"]', 'off');
    await page.locator('.parameter-field .help-button').first().click();
    assert(await page.locator('#help-bubble').isVisible());
    await page.keyboard.press('Escape');
    assert(await page.locator('#help-bubble').isHidden());
    check('schema-driven parameter dependencies and pinned help');
    await primary.click();
    await confirmPrecision();
    assert.equal(await page.locator('#workflow-process').isVisible(), true);
    const jobA = await page.locator('#process-run').inputValue();
    await page.locator(`[data-task-menu="${first}"]`).click();
    await page.getByRole('menuitem', { name: '复制任务', exact: true }).click();
    await processingReady();
    const second = await page.locator('.task-tab.active').getAttribute('data-task');
    assert.notEqual(first, second);
    await chooseStage(page,'settings');
    await chooseOption(page, '#resolution', '1600');
    await page.locator('#process-button').click();
    await confirmPrecision();
    const jobB = await page.locator('#process-run').inputValue();
    assert.notEqual(jobA, jobB);
    await page.locator(`[data-activate="${first}"]`).click();
    assert.equal(await page.locator('#resolution').inputValue(), '0');
    await page.locator(`[data-activate="${second}"]`).click();
    assert.equal(await page.locator('#resolution').inputValue(), '1600');
    await page.locator('#library-tab').click();
    await page.waitForFunction(
      () => document.querySelectorAll('.tab-status.finished').length === 2,
      null,
      { timeout: 240000 },
    );
    assert(await page.locator('#library-page').isVisible());
    check(
      'two confirmed results with independent parameters and preserved active tab',
    );
    await page.locator(`[data-activate="${first}"]`).click();
    await page.waitForFunction(() => document.querySelector('#process-button').textContent.includes('查看结果与导出'));
    await page.locator('#process-button').click();
    await page.waitForSelector('#result-list a.output-item', { state: 'attached' });
    await panel('output');
    await page.locator('[data-view="compare"]').click();
    await page.waitForFunction(() => ['base-image','result-image'].every(id => document.getElementById(id).naturalWidth > 0));
    assert.match(await page.locator('#result-image').getAttribute('src'), /display_preview\.jpg$/);
    await page.locator('#compare-line').focus();
    await page.keyboard.press('Home');
    await page.keyboard.press('ArrowRight');
    assert.equal(await page.locator('#compare-line').getAttribute('aria-valuenow'), '1');
    await page.locator('#compare-direction').click();
    const compare = page.locator('#compare-line');
    await compare.press('End');
    await compare.press('ArrowUp');
    assert.equal(await compare.getAttribute('aria-valuenow'), '99');
    assert.equal(await compare.getAttribute('aria-orientation'), 'vertical');
    const divider = await compare.boundingBox();
    const canvas = await page.locator('#image-stage').boundingBox();
    assert(Math.abs(divider.y - (canvas.y + canvas.height * 0.99)) <= 1);
    assert(divider.width >= canvas.width - 1 && divider.height <= 1);
    const labels = page.locator('#compare-labels span');
    assert((await labels.first().boundingBox()).y < (await labels.last().boundingBox()).y);
    await page.locator('#compare-swap').click();
    assert((await labels.first().boundingBox()).y > (await labels.last().boundingBox()).y);
    await compare.press('Home');
    await compare.evaluate(node => node.dispatchEvent(new MouseEvent('dblclick', { bubbles:true })));
    await page.screenshot({ path:path.join(root,'split-top-bottom.png') });
    await page.locator('#zoom-actual').click();
    assert.equal(await page.locator('#zoom-label').innerText(), '100%');
    await page.locator('#filmstrip input').first().check();
    await page.locator('#sequence-more').click();
    await page.locator('#include-sequence').click();
    await page.keyboard.press('Escape');
    await page.waitForSelector('.thumb.excluded');
    await page.waitForFunction(
      () => !document.querySelector('#action-status').textContent.includes('检查素材'),
    );
    await page.locator('#filmstrip input').first().check();
    await page.locator('#sequence-more').click();
    await page.locator('#include-sequence').click();
    await page.keyboard.press('Escape');
    await processingReady();
    await panel('output');
    assert.equal(await page.locator('#dock-right [data-panel="information"]').count(), 1);
    assert.equal(await page.locator('#dock-right [data-panel="parameters"]').count(), 1);
    check('source exclusion/restore, comparison and fixed editing column');
    await page.waitForTimeout(300);
    await page.reload();
    await ready();
    await processingReady();
    assert.equal(await page.locator('.task-tab').count(), 2);
    if (await page.locator('#process-button').textContent().then(text => text.includes('查看结果与导出'))) await page.locator('#process-button').click();
    assert((await page.locator('#result-list a.output-item').count()) > 0);
    assert.equal(await page.locator('#dock-right [data-panel="information"]').count(), 1);
    check('IndexedDB restores tabs, drafts, results and panel placement');
    await page.locator(`[data-close="${first}"]`).click();
    if (await page.locator('#close-task-dialog').isVisible()) await page.locator('#close-task-save').click();
    await page.locator('#jobs-tab').click();
    await page.locator(`[data-job-id="${jobA}"]`).click();
    assert.equal(await page.locator('.task-tab').count(), 2);
    await page.waitForFunction(() => document.querySelector('#process-button').textContent.includes('查看结果与导出'));
    await page.locator('#process-button').click();
    await page.waitForSelector('#result-list a.output-item', { state: 'attached' });
    check('task center reopens a closed document');
    await page.locator('#library-tab').click();
    await page.locator('[data-library-scope="all"]').click();
    await page.locator('#select-assets').check();
    await page.locator('#trash-assets').click();
    await page.locator('[data-library-scope="trash"]').click();
    await page.waitForFunction(
      (n) => document.querySelectorAll('.asset-card').length >= n,
      inputs.length,
    );
    await page.locator('#select-assets').check();
    await page.locator('#restore-assets').click();
    check('reversible library trash and restore');
    await page.locator('[data-library-scope="all"]').click();
    await page.waitForFunction(() => document.querySelector('#asset-grid').getAttribute('aria-busy') === 'false');
    for (const [width, height, theme] of [
      [1440, 960, 'dark'],
      [1024, 768, 'light'],
      [1280, 800, 'dark'],
      [1920, 1080, 'light'],
    ]) {
      await page.setViewportSize({ width, height });
      await page.locator('#settings-button').click();
      await chooseOption(page, '#theme-select', theme);
      if (width === 1024) {
        const appSettings = page.locator('.settings-body');
        assert(await appSettings.locator('.field:visible').evaluateAll(fields => fields.length === 3 && fields.every(field => {
          const label = field.querySelector(':scope > span');
          const control = field.querySelector('.rt-SelectTrigger, select:not(.native-select-source):not([aria-hidden="true"])');
          if (!label || !control) return false;
          const left = label.getBoundingClientRect(), right = control.getBoundingClientRect();
          return getComputedStyle(control).width === '136px' && right.left >= left.right && left.top < right.bottom && right.top < left.bottom;
        })));
        await page.screenshot({ path: path.join(root, 'settings-1024.png') });
      }
      await page.locator('[data-panel="settings"] > .fixed-panel-head button').click();
      await page.waitForFunction(()=>!document.querySelector('.motion-ghost'));
      assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
      await page.screenshot({ path: path.join(root, `library-${width}-${theme}.png`) });
      await page.locator(`[data-activate="${second}"]`).click();
      await page.waitForFunction(id => document.querySelector('.task-tab.active')?.dataset.task === id, second);
      await page.waitForFunction(() => getComputedStyle(document.querySelector('.main-layout')).opacity === '1');
      assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
      await page.screenshot({ path: path.join(root, `task-${width}-${theme}.png`) });
      await page.locator('#library-tab').click();
    }
    check('dark/light desktop library and task layouts at 1024/1280/1440/1920px');
    const a = await (await context.request.get(`${base}/api/jobs/${jobA}`)).json(),
      b = await (await context.request.get(`${base}/api/jobs/${jobB}`)).json();
    assert.equal(a.status, 'finished');
    assert.equal(b.status, 'finished');
    const candidateA = await (await context.request.get(`${base}/api/jobs/${a.settings.source_job}`)).json(),
      candidateB = await (await context.request.get(`${base}/api/jobs/${b.settings.source_job}`)).json();
    assert.equal(candidateA.settings.max_edge, 0);
    assert.equal(candidateB.settings.max_edge, 1600);
    assert.deepEqual(errors, []);
    report.result = 'PASS';
    report.jobs = [jobA, jobB];
  } catch (e) {
    report.error = String(e);
    await page.screenshot({ path: path.join(root, 'failure.png') }).catch(() => {});
    throw e;
  } finally {
    await fs.writeFile(path.join(root, 'workbench-report.json'), JSON.stringify(report, null, 2));
    await browser.close();
  }
}
runAcceptance(main).catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
