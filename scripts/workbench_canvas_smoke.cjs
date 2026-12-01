#!/usr/bin/env node
// Real browser canvas/recipe persistence. Burst counters are scoped UI probes.
const { runAcceptance } = require('./browser_acceptance.cjs');
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const path = require('node:path');
const { chromium } = require('playwright');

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
  const saved = () => page.waitForFunction(() => document.querySelector('#save-status').textContent === '工作区已保存');
  try {
    await page.goto(base); await ready();
    if (await page.locator('#tour-skip').isVisible()) await page.locator('#tour-skip').click();
    const response = await context.request.post(base + '/api/assets/import', { multipart: {
      files: { name: path.basename(input), mimeType: 'image/jpeg', buffer: await fs.readFile(input) },
    } });
    assert(response.ok(), await response.text());
    const asset = (await response.json()).items[0];
    await page.evaluate(async asset => {
      const { Workspace, freshSettings, flushWorkspace } = await import('/studio-assets/src/workspace.js');
      const { endpoints } = await import('/studio-assets/src/api.js');
      const w = new Workspace({ serverId: (await endpoints.system()).workspace_id });
      const methods = await endpoints.catalog();
      const task = w.create('画布验收'); task.methodId = 'average'; task.explicitSaved = true;
      task.drafts.average = freshSettings(methods.find(m => m.id === 'average'));
      task.items = [{ id: 'photo', assetId: asset.id, name: asset.name, included: true }];
      task.batch = await endpoints.assetBatch([asset.id]);
      const snapshot = w.snapshot(task, task.drafts.average, task.batch.batch_id);
      const data = { outputs: [{ name: 'preview.png', url: endpoints.assetPreview(asset.id, 2400) }] };
      task.runs = [{ id: 'fixture-result', number: 1, status: 'finished', snapshot, info: { name: '预览结果', result: data } }];
      task.result = { data, runId: 'fixture-result', snapshot, name: '预览结果' };
      const editor = w.create('笔刷验收'); editor.methodId = 'develop'; editor.explicitSaved = true; editor.workflowStage = 'settings';
      editor.items = structuredClone(task.items); editor.batch = task.batch;
      editor.drafts.develop = freshSettings(methods.find(m => m.id === 'develop'));
      w.active = task.id; await flushWorkspace(w);
    }, asset);
    await page.reload(); await ready();
    await page.waitForFunction(() => document.querySelector('#base-image').naturalWidth > 0);
    await page.locator('[data-view="compare"]').click();
    const line = await page.locator('#compare-line').boundingBox();
    await page.evaluate(() => document.querySelector('#image-stage').addEventListener('pointerdown',
      e => window.probePointer = e.pointerId, { once: true }));
    await page.mouse.move(line.x + line.width / 2, line.y + line.height / 2); await page.mouse.down();
    const compareReads = await page.evaluate(async () => {
      const stage = document.querySelector('#image-stage'), original = stage.getBoundingClientRect;
      const box = original.call(stage); let reads = 0;
      stage.getBoundingClientRect = function () { reads++; return original.call(this); };
      try {
        for (let i = 0; i < 120; i++) stage.dispatchEvent(new PointerEvent('pointermove', {
          bubbles: true, pointerId: window.probePointer, clientX: box.left + box.width * (.2 + i / 119 * .5),
          clientY: box.top + box.height / 2,
        }));
        await new Promise(requestAnimationFrame); return reads;
      } finally { stage.getBoundingClientRect = original; }
    });
    await page.mouse.up();
    await page.waitForFunction(() => document.querySelector('#compare-line').getAttribute('aria-valuenow') === '70');
    await saved();
    if (mode !== 'baseline') assert.equal(compareReads, 1);
    const menuListeners = await page.evaluate(() => {
      const add = document.addEventListener, remove = document.removeEventListener, active = new Set();
      let peak = 0;
      document.addEventListener = function (type, fn, capture) {
        if (type === 'scroll' && capture === true) { active.add(fn); peak = Math.max(peak, active.size); }
        return add.call(this, type, fn, capture);
      };
      document.removeEventListener = function (type, fn, capture) {
        if (type === 'scroll' && capture === true) active.delete(fn);
        return remove.call(this, type, fn, capture);
      };
      try {
        for (let i = 0; i < 12; i++) document.querySelector('.task-tab.active .tab-options').click();
        document.dispatchEvent(new Event('studio-overlay'));
        return { peak, remaining: active.size };
      } finally { document.addEventListener = add; document.removeEventListener = remove; }
    });
    if (mode !== 'baseline') assert.deepEqual(menuListeners, { peak: 1, remaining: 0 });
    await page.locator('.task-tab.active .tab-options').click();
    await page.locator('.task-context').waitFor({state:'visible'});
    await page.keyboard.press('Escape');
    await page.locator('.task-context').waitFor({state:'hidden'});
    await page.getByRole('tab', { name: '笔刷验收', exact: false }).click();
    await page.waitForFunction(() => document.querySelector('.editor-state')?.textContent === '预览已更新 · 32 位浮点');
    await page.locator('.mask-section > summary').click();
    await page.getByRole('button', { name: '笔刷', exact: true }).click();
    const overlay = await page.locator('#mask-overlay').boundingBox();
    await page.evaluate(async () => {
      const { PhotoEditor } = await import('/studio-assets/src/editor.js');
      window.overlayPaints = 0;
      const paint = PhotoEditor.prototype.paintOverlay;
      PhotoEditor.prototype.paintOverlay = function (...args) { window.overlayPaints++; return paint.apply(this, args); };
      document.querySelector('#mask-overlay').addEventListener('pointerdown', e => window.probePointer = e.pointerId, { once: true });
    });
    await page.mouse.move(overlay.x + overlay.width * .2, overlay.y + overlay.height * .5); await page.mouse.down();
    const brush = await page.evaluate(async () => {
      const canvas = document.querySelector('#mask-overlay'), box = canvas.getBoundingClientRect();
      window.overlayPaints = 0;
      const original = canvas.getBoundingClientRect; let reads = 0;
      canvas.getBoundingClientRect = function () { reads++; return original.call(this); };
      try {
      for (let i = 0; i < 120; i++) canvas.dispatchEvent(new PointerEvent('pointermove', {
        bubbles: true, pointerId: window.probePointer, clientX: box.left + box.width * (.21 + i / 119 * .5),
        clientY: box.top + box.height * .5,
      }));
      await new Promise(requestAnimationFrame); return { paints: window.overlayPaints, reads };
      } finally { canvas.getBoundingClientRect = original; }
    });
    await page.mouse.up(); await saved();
    if (mode !== 'baseline') assert.deepEqual(brush, { paints: 1, reads: 1 });
    const readRecipe = () => page.evaluate(async () => {
      const { loadWorkspace } = await import('/studio-assets/src/workspace.js');
      const { endpoints } = await import('/studio-assets/src/api.js');
      const w = await loadWorkspace((await endpoints.system()).workspace_id);
      return { masks: w.current.edit.recipe.masks,
        compare: w.tasks.find(t => t.name === '画布验收').compare };
    });
    const first = await readRecipe(); assert.equal(first.masks.length, 1);
    assert.equal(first.masks[0].components[0].strokes[0].length, 121); assert(Math.abs(first.compare - 70) < .0001);
    await page.locator('#undo-action').click(); await saved(); assert.equal((await readRecipe()).masks.length, 0);
    await page.locator('#redo-action').click(); await saved(); assert.deepEqual((await readRecipe()).masks, first.masks);
    await page.reload(); await ready(); assert.deepEqual(await readRecipe(), first);
    assert.deepEqual(errors, []);
    const report = { result: 'PASS', browser: browser.version(), compareReads, brush, menuListeners,
      retainedPoints: 121, undoRedoReload: true, errors };
    await fs.writeFile(path.join(root, 'canvas-report.json'), JSON.stringify(report, null, 2));
    console.log(JSON.stringify(report));
  } finally { await browser.close(); }
}
runAcceptance(main).catch(error => { console.error(error); process.exitCode = 1; });
