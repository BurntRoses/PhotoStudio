#!/usr/bin/env node
// Real previews; generated task/history fixtures are used only for UI timing.
const { runAcceptance } = require('./browser_acceptance.cjs');
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const path = require('node:path');
const { chromium } = require('playwright');

async function main(args) {
  const [base, output, input, baselineApp, mode = 'optimized', baselineDir] = args;
  assert(['localhost', '127.0.0.1'].includes(new URL(base).hostname));
  const root = path.resolve(output);
  assert(!root.startsWith(path.resolve(__dirname, '..') + path.sep));
  await fs.mkdir(root, { recursive: true });
  const browser = await chromium.launch({ headless: true });
  const context = await browser.newContext({ viewport: { width: 1440, height: 960 } });
  const page = await context.newPage(), errors = [], requests = [];
  page.on('pageerror', error => errors.push(error.message));
  if (baselineDir) await page.route('**/studio-assets/src/**', async route => {
    const relative = new URL(route.request().url()).pathname.split('/studio-assets/src/')[1];
    await route.fulfill({ body: await fs.readFile(path.join(baselineDir, relative)),
      contentType: relative.endsWith('.css') ? 'text/css' : 'text/javascript' });
  });
  page.on('request', request => {
    if (new URL(request.url()).pathname === '/api/edit/preview') requests.push(request.postDataJSON());
  });
  await page.addInitScript(() => {
    const create = URL.createObjectURL.bind(URL), revoke = URL.revokeObjectURL.bind(URL);
    window.previewUrls = new Set();
    URL.createObjectURL = blob => { const url = create(blob); window.previewUrls.add(url); return url; };
    URL.revokeObjectURL = url => { window.previewUrls.delete(url); revoke(url); };
  });
  const ready = () => page.waitForFunction(() => document.documentElement.dataset.ready === 'true');
  const previewReady = () => page.waitForFunction(() =>
    document.querySelector('.editor-state')?.textContent === '预览已更新 · 32 位浮点');
  const report = { result: 'FAIL', errors };
  try {
    await page.goto(base); await ready();
    if (await page.locator('#tour-skip').isVisible()) await page.locator('#tour-skip').click();
    const imported = await context.request.post(base + '/api/assets/import', { multipart: {
      files: { name: 'runtime-fixture.png', mimeType: 'image/png', buffer: await fs.readFile(input) },
    } });
    assert(imported.ok(), await imported.text());
    const asset = (await imported.json()).items[0];
    await page.evaluate(async asset => {
      const { Workspace, freshSettings, flushWorkspace } = await import('/studio-assets/src/workspace.js');
      const { endpoints } = await import('/studio-assets/src/api.js');
      const w = new Workspace({ serverId: (await endpoints.system()).workspace_id });
      const task = w.create('预览生命周期验收'); task.methodId = 'develop'; task.explicitSaved = true;
      task.items = [{ id: 'photo', assetId: asset.id, name: asset.name, included: true }];
      task.batch = await endpoints.assetBatch([asset.id]);
      task.drafts.develop = freshSettings((await endpoints.catalog()).find(method => method.id === 'develop'));
      const snapshot = w.snapshot(task, task.drafts.develop, task.batch.batch_id);
      const data = { outputs: [{ name: 'preview.png', url: endpoints.assetPreview(asset.id, 2400) }] };
      task.runs = [{ id: 'fixture-result', number: 1, status: 'finished', snapshot, info: { name: '预览结果', result: data } }];
      task.result = { data, runId: 'fixture-result', snapshot, name: '预览结果' };
      task.workflowStage = 'settings'; task.view = 'original'; await flushWorkspace(w);
    }, asset);
    await page.reload(); await ready(); await previewReady();
    await page.waitForTimeout(200);
    const beforeViews = requests.length;
    for (const view of ['compare', 'original', 'result', 'original']) {
      await page.locator(`[data-view="${view}"]`).click();
      if (view !== 'result') { await page.waitForTimeout(70); await previewReady(); }
    }
    await page.waitForTimeout(200);
    report.viewSwitchPreviewRequests = requests.length - beforeViews;
    if (mode !== 'baseline') assert.equal(report.viewSwitchPreviewRequests, 0);
    const adjusted = page.locator(mode === 'baseline' ? '#base-image' : '#edit-image');
    const editUrl = await adjusted.getAttribute('src');
    await page.locator('#hold-result').hover(); await page.mouse.down();
    assert(!(await page.locator('#base-image').getAttribute('src')).startsWith('blob:'));
    if(mode!=='baseline')assert(await adjusted.isHidden());
    await page.mouse.up();
    await adjusted.waitFor({state:'visible'});
    await previewReady();
    assert.equal(await adjusted.getAttribute('src'),editUrl);
    const exposure = page.locator('#photo-editor [data-param="exposure"]');
    const changed = page.waitForResponse(response => new URL(response.url()).pathname === '/api/edit/preview' &&
      response.request().postDataJSON().recipe.adjustments.exposure === .4);
    await exposure.fill('0.4'); await exposure.press('Tab'); await changed; await previewReady();
    assert.equal(requests.at(-1).recipe.adjustments.exposure, .4);
    if (mode !== 'baseline') {
      await page.locator('.mask-section > summary').click();
      await page.getByRole('button', { name: '线性渐变', exact: true }).click();
      const overlay = page.locator('#mask-overlay'), box = await overlay.boundingBox();
      const maskResponse = page.waitForResponse(response => new URL(response.url()).pathname === '/api/edit/preview' &&
        response.request().postDataJSON().mask_id && response.ok());
      await page.mouse.move(box.x + box.width * .25, box.y + box.height * .3);
      await page.mouse.down(); await page.mouse.move(box.x + box.width * .7, box.y + box.height * .6, { steps: 8 });
      await page.mouse.up(); await maskResponse;
      const maskVisible = () => page.waitForFunction(() => {
        const canvas = document.querySelector('#mask-overlay');
        return canvas.getContext('2d').getImageData(0, 0, canvas.width, canvas.height).data.some((value, i) => i % 4 === 3 && value);
      });
      await maskVisible(); await previewReady();
      const count = requests.filter(request => request.mask_id).length;
      for (const view of ['compare', 'original', 'result', 'original']) {
        await page.locator(`[data-view="${view}"]`).click();
        assert.equal(await overlay.isVisible(), view === 'original');
        await maskVisible();
      }
      assert.equal(requests.filter(request => request.mask_id).length, count, 'view changes duplicated a mask request');
      report.maskPreviewReused = true;
      const deleted = page.waitForRequest(request => new URL(request.url()).pathname === '/api/edit/preview' &&
        !request.postDataJSON().mask_id && request.postDataJSON().recipe.masks.length === 0);
      await page.locator('.mask-list').getByRole('button', { name: '删除', exact: true }).click(); await deleted;
      assert(await overlay.evaluate(canvas => !canvas.getContext('2d')
        .getImageData(0, 0, canvas.width, canvas.height).data.some(value => value)));
      report.deletedMaskCleared = true;
    }
    report.livePreviewUrls = await page.evaluate(() => window.previewUrls.size);
    assert(report.livePreviewUrls <= 2);
    await page.locator('#library-tab').click();
    assert.equal(await page.evaluate(() => window.previewUrls.size), 0);
    report.previewRelease = true;

    if (mode !== 'baseline') {
      await page.locator('#jobs-tab').click();
      await page.waitForTimeout(100);
      const source = baselineApp ? await fs.readFile(baselineApp, 'utf8') : null;
      const sources = source && {
        history: source.slice(source.indexOf('function renderHistory('), source.indexOf('function releaseCanvas()')),
        saved: source.slice(source.indexOf('function renderSavedTasks()'), source.indexOf('function renderFilmstrip()')),
      };
      report.jobs = await page.evaluate(async sources => {
        const { JobsPanel } = await import('/studio-assets/src/jobs-panel.js');
        const { STATUS, ACTIVE } = await import('/studio-assets/src/job-state.js');
        const { escapeHTML, $ } = await import('/studio-assets/src/controls.js');
        const { retainedTask } = await import('/studio-assets/src/task-state.js');
        const workspace = { tasks: Array.from({ length: 1000 }, (_, t) => ({
          id: `task-${t}`, name: `fixture-${t}`, methodId: 'average', explicitSaved: true,
          items: [], runs: Array.from({ length: 20 }, (_, r) => ({ id: `run-${t}-${r}`, number: r + 1 })),
        })) };
        const history = Array.from({ length: 200 }, (_, i) => ({
          id: `run-${800 + i}-19`, task_name: `fixture-${800 + i}`, name: '时间平均合成', count: 5,
          created_at: '2026-11-07T12:00:00Z', status: i % 2 ? 'finished' : 'queued',
        }));
        const catalog = [{ id: 'average', title: '时间平均合成' }];
        const panel = new JobsPanel(workspace, catalog);
        const method = task => catalog.find(method => method.id === task.methodId);
        const before = sources && new Function('$', 'history', 'workspace', 'STATUS', 'ACTIVE', 'method', 'escapeHTML', 'retainedTask',
          sources.saved + sources.history + '; return renderHistory;')($, history, workspace, STATUS, ACTIVE, method, escapeHTML, retainedTask);
        const result = {};
        for (const [name, render] of [['before', before], ['after', () => panel.renderHistory(history)]]) {
          if (!render) continue;
          $('recent-jobs').replaceChildren(); $('saved-tasks').replaceChildren();
          $('saved-tasks').removeAttribute('data-markup');
          render(); const times = [];
          for (let i = 0; i < 17; i++) {
            $('job-search').value = i % 2 ? '' : 'fixture';
            const start = performance.now(); render();
            await new Promise(resolve => setTimeout(resolve, 0)); times.push(performance.now() - start);
          }
          times.sort((a, b) => a - b); result[name] = { medianMs: times[8], p95Ms: times[16] };
        }
        $('jobs-page').dataset.view = 'drafts';
        $('job-search').value = ''; panel.renderHistory(history);
        const button = $('recent-jobs').querySelector('button'); button.focus();
        const saved = $('saved-tasks').querySelector('button');
        const observer = new MutationObserver(() => {});
        observer.observe($('recent-jobs'), { subtree: true, attributes: true, childList: true, characterData: true });
        observer.observe($('saved-tasks'), { subtree: true, attributes: true, childList: true, characterData: true });
        panel.renderHistory(history);
        result.unchangedMutations = observer.takeRecords().length; observer.disconnect();
        result.focusRetained = document.activeElement === button;
        workspace.tasks[0].name = '重命名照片任务'; panel.renderSavedTasks();
        result.renamedRowRetained = $('saved-tasks').querySelector('button') === saved;
        result.runRows = $('recent-jobs').children.length; result.savedRows = $('saved-tasks').children.length;
        return result;
      }, sources);
      assert.equal(report.jobs.unchangedMutations, 0);
      assert(report.jobs.focusRetained && report.jobs.renamedRowRetained);
      assert.equal(report.jobs.runRows, 200); assert.equal(report.jobs.savedRows, 1000);
    }
    // Drive the real app with deterministic SSE notifications and HTTP details.
    // These are queue fixtures, not algorithm-performance measurements.
    await page.addInitScript(() => {
      const put = IDBObjectStore.prototype.put;
      window.workspaceWrites = 0;
      IDBObjectStore.prototype.put = function (...args) {
        if (this.name === 'state') window.workspaceWrites++;
        return put.apply(this, args);
      };
      window.EventSource = class extends EventTarget {
        constructor() { super(); window.jobSignal = this; }
        close() {}
      };
    });
    let phase = 'initial', calls = [], active = 0, peak = 0, historyReads = 0, cacheReads = 0;
    page.on('request', request => {
      if (phase !== 'complete') return;
      const pathname = new URL(request.url()).pathname;
      if (pathname === '/api/jobs') historyReads++;
      if (pathname === '/api/cache') cacheReads++;
    });
    await page.route('**/api/jobs/signal-*', async route => {
      const id = new URL(route.request().url()).pathname.split('/').at(-1);
      calls.push(id); peak = Math.max(peak, ++active);
      const finished = phase === 'complete' && ['signal-118', 'signal-119'].includes(id);
      const info = { id, status: finished ? 'finished' : 'queued', name: '时间平均合成',
        progress: phase, created_at: new Date().toISOString(),
        ...(finished ? { finished_at: new Date().toISOString(), result: { outputs: [
          { name: 'preview.png', url: `/api/assets/${asset.id}/preview?edge=640` },
        ] } } : {}) };
      await new Promise(resolve => setTimeout(resolve, 8));
      await route.fulfill({ json: info }); active--;
    });
    await page.evaluate(async asset => {
      const { Workspace, freshSettings, flushWorkspace } = await import('/studio-assets/src/workspace.js');
      const { endpoints } = await import('/studio-assets/src/api.js');
      const { saveCheckpoint } = await import('/studio-assets/src/task-state.js');
      const w = new Workspace({ serverId: (await endpoints.system()).workspace_id });
      const task = w.create('队列同步验收'); task.methodId = 'average'; task.explicitSaved = true;
      task.items = [0, 1].map(i => ({ id: `photo-${i}`, assetId: asset.id, name: asset.name, included: true }));
      task.batch = await endpoints.assetBatch([asset.id, asset.id]);
      task.drafts.average = freshSettings((await endpoints.catalog()).find(method => method.id === 'average'));
      const snapshot = w.snapshot(task, task.drafts.average, task.batch.batch_id);
      task.runs = Array.from({ length: 120 }, (_, i) => ({
        id: `signal-${i}`, number: i + 1, status: 'queued', snapshot,
      }));
      saveCheckpoint(task, false); await flushWorkspace(w);
    }, asset);
    await page.reload(); await ready();
    assert.equal(calls.length, 120);
    report.jobSync = { jobs: 120, reconnectPeakRequests: peak };
    if (mode !== 'baseline') assert(peak <= 6);
    await page.waitForFunction(() => document.querySelector('#save-status').textContent === '工作区已保存');
    const writes = await page.evaluate(() => window.workspaceWrites);
    const unchanged = page.waitForResponse(response => new URL(response.url()).pathname === '/api/jobs/signal-119');
    await page.evaluate(() => window.jobSignal.dispatchEvent(new MessageEvent('jobs', {
      data: JSON.stringify({ items: [{ id: 'signal-119' }] }),
    })));
    await unchanged; await page.waitForTimeout(250);
    report.jobSync.unchangedWorkspaceWrites = (await page.evaluate(() => window.workspaceWrites)) - writes;
    assert.equal(report.jobSync.unchangedWorkspaceWrites, 0);
    phase = 'signal'; calls = []; peak = 0;
    const oneRead = page.waitForResponse(response => new URL(response.url()).pathname === '/api/jobs/signal-119');
    await page.evaluate(() => window.jobSignal.dispatchEvent(new MessageEvent('jobs', {
      data: JSON.stringify({ items: [{ id: 'signal-119' }, { id: 'another-workspace' }] }),
    })));
    await oneRead;
    report.jobSync.singleChangeReads = calls.length;
    if (mode !== 'baseline') assert.deepEqual(calls, ['signal-119']);
    // A completion burst must retain both results, but refresh shared panels once.
    phase = 'complete'; calls = [];
    const finishReads = ['signal-118', 'signal-119'].map(id => page.waitForResponse(response =>
      new URL(response.url()).pathname === `/api/jobs/${id}`));
    await page.evaluate(() => window.jobSignal.dispatchEvent(new MessageEvent('jobs', {
      data: JSON.stringify({ items: [{ id: 'signal-118' }, { id: 'signal-119' }] }),
    })));
    await Promise.all(finishReads);
    await page.waitForFunction(() => !document.querySelector('#save-button').disabled);
    await page.waitForFunction(() => document.querySelectorAll('#result-run option').length === 2);
    report.jobSync.completionReads = calls.length;
    report.jobSync.completionHistoryReads = historyReads;
    report.jobSync.completionCacheReads = cacheReads;
    if (mode !== 'baseline') {
      assert.equal(calls.length, 2); assert.equal(historyReads, 1); assert.equal(cacheReads, 1);
    }
    assert.deepEqual(errors, []);
    report.browser = browser.version(); report.result = 'PASS';
  } catch (error) {
    report.error = String(error);
    await page.screenshot({ path: path.join(root, 'failure.png') }).catch(() => {});
    throw error;
  } finally {
    await fs.writeFile(path.join(root, 'runtime-report.json'), JSON.stringify(report, null, 2));
    await browser.close();
  }
  console.log(JSON.stringify(report));
}
runAcceptance(main).catch(error => { console.error(error); process.exitCode = 1; });
