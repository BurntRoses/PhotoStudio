#!/usr/bin/env node
// Frontend fixtures only; algorithm and export correctness are covered separately.
const { runAcceptance } = require('./browser_acceptance.cjs');
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const path = require('node:path');
const { chromium } = require('playwright');
const { chooseOption } = require('./browser_helpers.cjs');

async function main(args) {
  const [base, output, input, mode = 'optimized', baselineDir] = args;
  assert(['localhost', '127.0.0.1'].includes(new URL(base).hostname));
  const root = path.resolve(output);
  assert(!root.startsWith(path.resolve(__dirname, '..') + path.sep));
  await fs.mkdir(root, { recursive: true });
  const browser = await chromium.launch({ headless: true });
  const context = await browser.newContext({ viewport: { width: 1440, height: 960 } });
  const page = await context.newPage(), errors = [];
  if (baselineDir) await page.route('**/studio-assets/src/**', async route => {
    const relative = new URL(route.request().url()).pathname.split('/studio-assets/src/')[1];
    await route.fulfill({ body: await fs.readFile(path.join(baselineDir, relative)),
      contentType: relative.endsWith('.css') ? 'text/css' : 'text/javascript' });
  });
  page.on('pageerror', error => errors.push(error.message));
  const ready = () => page.waitForFunction(() => document.documentElement.dataset.ready === 'true');
  const settle = () => page.waitForFunction(() => !document.getAnimations().some(animation =>
    animation.playState === 'running' && animation.effect.getTiming().iterations !== Infinity));
  try {
    await page.goto(base); await ready();
    if (await page.locator('#tour-skip').isVisible()) await page.locator('#tour-skip').click();
    const imported = await context.request.post(base + '/api/assets/import', { multipart: {
      files: { name: 'fixture.png', mimeType: 'image/png', buffer: await fs.readFile(input) },
    }});
    assert(imported.ok(), await imported.text());
    const asset = (await imported.json()).items[0];
    // Distinct library entries share one generated image; this measures DOM
    // reuse, not decoding 60 different photographs.
    const buffer = await fs.readFile(input);
    for (let i = 1; i < 60; i++) {
      const response = await context.request.post(base + '/api/assets/import', { multipart: {
        files: { name: `grid-${i}.png`, mimeType: 'image/png', buffer },
      } });
      assert(response.ok(), await response.text());
    }
    await chooseOption(page, '#asset-sort', 'oldest');
    await page.waitForFunction(() => document.querySelectorAll('.asset-card').length === 60 &&
      document.querySelector('#asset-grid').getAttribute('aria-busy') === 'false');
    await settle();
    await page.evaluate(() => {
      window.libraryNodes = new Map([...document.querySelectorAll('.asset-card')].map(card =>
        [card.dataset.assetId, { card, image: card.querySelector('img') }]));
    });
    await chooseOption(page, '#asset-sort', 'newest');
    await page.waitForFunction(() => document.querySelector('#asset-grid').getAttribute('aria-busy') === 'false');
    await settle();
    const libraryReuse = await page.evaluate(() => [...document.querySelectorAll('.asset-card')]
      .filter(card => window.libraryNodes.get(card.dataset.assetId)?.card === card &&
        window.libraryNodes.get(card.dataset.assetId)?.image === card.querySelector('img')).length);
    if (mode !== 'baseline') assert.equal(libraryReuse, 60);
    await page.evaluate(() => {
      window.collectionOptions = [...document.querySelector('#add-to-collection').children];
    });
    await page.locator('.asset-card input').first().check();
    await page.locator('.asset-card input').nth(1).check();
    if (mode !== 'baseline') assert(await page.evaluate(() =>
      window.collectionOptions.every((option, i) => document.querySelector('#add-to-collection').children[i] === option)));
    await page.locator('#select-assets').uncheck();
    await settle();
    await page.screenshot({ path: path.join(root, 'library-grid.png') });
    await page.locator('#list-view').click(); await settle();
    await page.screenshot({ path: path.join(root, 'library-list.png') });
    await page.locator('#grid-view').click();
    await page.evaluate(async asset => {
      const { Workspace, freshSettings, flushWorkspace } = await import('/studio-assets/src/workspace.js');
      const { endpoints } = await import('/studio-assets/src/api.js');
      const system = await endpoints.system();
      const methods = await endpoints.catalog();
      const schema = (await endpoints.parameters()).methods;
      const w = new Workspace({ serverId: system.workspace_id });
      const t = w.create('结构性能验收'); t.methodId = 'average'; t.explicitSaved = true;
      t.drafts.average = freshSettings(methods.find(m => m.id === 'average'), schema.average);
      t.items = Array.from({ length: 600 }, (_, i) => ({
        id: `fixture-${i}`, assetId: asset.id, name: `fixture-${String(i).padStart(3, '0')}.png`,
        included: true, rating: 0, flag: '', tags: [],
      }));
      t.batch = await endpoints.assetBatch(t.items.map(item => item.assetId));
      const snapshot = w.snapshot(t, t.drafts.average, t.batch.batch_id);
      const data = { outputs: [{ name: 'preview.png', url: endpoints.assetPreview(asset.id, 2400) }], elapsed_seconds: 1.234 };
      t.runs = [{ id: 'fixture-result', number: 1, snapshot, status: 'finished', info: { name: '对比结果', result: data } }];
      t.result = { runId: 'fixture-result', snapshot, name: '对比结果', data };
      await flushWorkspace(w);
    }, asset);
    await page.reload(); await ready();
    await page.waitForFunction(() => document.querySelectorAll('#filmstrip [data-item]').length === 600 &&
      document.querySelector('#base-image').naturalWidth > 0 && !document.querySelector('#base-image').classList.contains('image-loading'));
    await settle();
    // Include MutationObservers in latency, but exclude browser driver round trips.
    const timings = await page.evaluate(async () => {
      const input = document.querySelector('#sequence-search'), times = [];
      for (let i = 0; i < 30; i++) {
        const start = performance.now(); input.value = i % 2 ? '' : 'fixture';
        input.dispatchEvent(new Event('input', { bubbles: true }));
        await new Promise(resolve => setTimeout(resolve, 0)); times.push(performance.now() - start);
      }
      return times.sort((a, b) => a - b);
    });
    const stripUpdates = await page.evaluate(async ({ asset, mode }) => {
      const { renderSequenceStrip } = await import('/studio-assets/src/sequence-strip.js');
      const strip = document.querySelector('#filmstrip');
      const entries = Array.from({ length: 600 }, (_, index) => ({ index, item: {
        id: `fixture-${index}`, assetId: asset.id, name: `fixture-${String(index).padStart(3, '0')}.png`,
        included: true, rating: 0, flag: '', tags: [],
      } }));
      const render = selected => renderSequenceStrip(strip, entries, selected, new Set(), entries.length);
      render(0); await new Promise(resolve => setTimeout(resolve, 0));
      const observer = new MutationObserver(() => {});
      observer.observe(strip, { attributes: true, childList: true, characterData: true, subtree: true });
      render(0);
      const unchangedMutations = observer.takeRecords().length;
      render(1);
      const selectionRecords = observer.takeRecords();
      const changedThumbnails = new Set(selectionRecords.map(record =>
        (record.target.nodeType === 1 ? record.target : record.target.parentElement).closest('[data-item]'))).size;
      observer.disconnect();
      const times = [];
      for (let i = 0; i < 24; i++) {
        const start = performance.now(); render(i % 2);
        await new Promise(resolve => setTimeout(resolve, 0)); times.push(performance.now() - start);
      }
      if (mode !== 'baseline') {
        if (unchangedMutations !== 0 || changedThumbnails !== 2) throw new Error('Unchanged thumbnail DOM was rewritten');
        const item = entries[0].item, image = strip.querySelector('img');
        item.assetId = 'changed-source'; item.tags.push('原位标签'); item.included = false;
        render(0);
        if (!image.getAttribute('src').includes('changed-source') ||
            !strip.firstElementChild.classList.contains('excluded') ||
            strip.querySelector('.thumb-tags').textContent !== '原位标签') throw new Error('In-place thumbnail changes lost');
        Object.assign(item, { assetId: asset.id, tags: [], included: true });
      }
      render(0); times.sort((a, b) => a - b);
      return { unchangedMutations, changedThumbnails, medianMs: times[12], p95Ms: times[22] };
    }, { asset, mode });
    await page.evaluate(() => {
      window.structureNodes = {
        output: document.querySelector('#result-run'),
        thumb: document.querySelector('#filmstrip [data-item]'),
        flag: document.querySelector('.thumb-flag svg'),
      };
      window.sampleReads = 0;
      const read = CanvasRenderingContext2D.prototype.getImageData;
      CanvasRenderingContext2D.prototype.getImageData = function (...args) {
        window.sampleReads++; return read.apply(this, args);
      };
    });
    for (const channel of ['red', 'green', 'blue', 'rgb']) {
      await page.locator(`[data-channel="${channel}"]`).click();
      await page.waitForFunction(channel => document.querySelector(`[data-channel="${channel}"]`).getAttribute('aria-pressed') === 'true', channel);
    }
    const reads = await page.evaluate(() => window.sampleReads);
    if (mode !== 'baseline') assert.equal(reads, 0, 'channel switching must reuse the loaded image sample');
    for (const view of ['result', 'compare', 'original']) {
      await page.locator(`[data-view="${view}"]`).click(); await settle();
      await page.waitForFunction(() => document.querySelector('#save-status').textContent === '工作区已保存');
      await page.screenshot({ path: path.join(root, `desktop-${view}.png`) });
    }
    if (mode !== 'baseline') assert(await page.evaluate(() =>
      window.structureNodes.output === document.querySelector('#result-run')), 'view switching replaced the result controls');
    await page.locator('#filmstrip input').first().check();
    await page.locator('#sequence-rating [data-rating="4"]').click();
    await page.waitForFunction(() => document.querySelector('.thumb-rating').textContent === '★★★★');
    await page.locator('#undo-action').click();
    await page.waitForFunction(() => document.querySelector('.thumb-rating').textContent === '');
    if (mode !== 'baseline') assert(await page.evaluate(() =>
      window.structureNodes.thumb === document.querySelector('#filmstrip [data-item]') &&
      window.structureNodes.flag === document.querySelector('.thumb-flag svg')), 'annotation replaced existing thumbnails');
    await page.evaluate(async () => {
      const { setLanguage } = await import('/studio-assets/src/i18n.js');
      setLanguage('en');
    });
    assert.equal(await page.locator('.thumb-name').first().textContent(), 'fixture-000.png');
    assert.equal(await page.locator('#result-run option').first().textContent(), '#1 · 对比结果');
    await page.evaluate(async () => (await import('/studio-assets/src/i18n.js')).setLanguage('zh-CN'));
    await page.locator('#settings-button').click();
    await chooseOption(page, '#theme-select', 'light');
    await page.waitForFunction(() => document.documentElement.dataset.theme === 'light');
    await page.locator('[data-panel="settings"] > .fixed-panel-head button').click();
    await page.waitForFunction(() => document.querySelector('[data-panel="settings"]').classList.contains('hidden'));
    await page.setViewportSize({ width: 430, height: 850 }); await settle();
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    await page.screenshot({ path: path.join(root, 'mobile-light.png') });
    await page.waitForTimeout(250); await page.reload(); await ready();
    assert.equal(await page.locator('#filmstrip [data-item]').count(), 600);
    if (mode !== 'baseline') {
      await page.waitForFunction(() => document.querySelector('#save-status').textContent === '工作区已保存');
      await page.evaluate(async () => {
        // Real IndexedDB: concurrent first reads share one connection; an
        // aborted save rejects and a later save can still commit the draft.
        const storage = await import('/studio-assets/src/workspace.js?storage-regression');
        const { endpoints } = await import('/studio-assets/src/api.js');
        const id = (await endpoints.system()).workspace_id;
        const open = IDBFactory.prototype.open;
        let opens = 0;
        IDBFactory.prototype.open = function (...args) { opens++; return open.apply(this, args); };
        let documents;
        try { documents = await Promise.all(Array.from({ length: 5 }, () => storage.loadWorkspace(id))); }
        finally { IDBFactory.prototype.open = open; }
        if (opens !== 1) throw new Error(`Concurrent loads opened ${opens} databases`);
        const put = IDBObjectStore.prototype.put;
        IDBObjectStore.prototype.put = function (...args) {
          const request = put.apply(this, args);
          queueMicrotask(() => this.transaction.abort());
          return request;
        };
        let rejected = false;
        try { await storage.flushWorkspace(documents[0]); }
        catch { rejected = true; }
        finally { IDBObjectStore.prototype.put = put; }
        if (!rejected) throw new Error('Aborted save did not reject');
        await storage.flushWorkspace(documents[0]);
        if ((await storage.loadWorkspace(id)).current.items.length !== 600) throw new Error('Retry lost the saved sequence');
      });
    }
    assert.deepEqual(errors, []);
    const report = { result: 'PASS', browser: browser.version(), items: 600, libraryReusedCards: libraryReuse,
      filterMs: { median: timings[15], p95: timings[28] }, stripUpdates, channelSampleReads: reads, errors };
    await fs.writeFile(path.join(root, 'structure-report.json'), JSON.stringify(report, null, 2));
    console.log(JSON.stringify(report));
  } finally { await browser.close(); }
}
runAcceptance(main).catch(error => { console.error(error); process.exitCode = 1; });
