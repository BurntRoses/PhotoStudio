#!/usr/bin/env node
const { runAcceptance } = require('./browser_acceptance.cjs');
const assert = require('node:assert/strict'),
  fs = require('node:fs/promises'),
  path = require('node:path'),
  { chromium } = require('playwright');
async function main(args) {
  const [base, output, input] = args;
  assert(['localhost', '127.0.0.1'].includes(new URL(base).hostname));
  const root = path.resolve(output);
  assert(!root.startsWith(path.resolve(__dirname, '..') + path.sep));
  await fs.mkdir(root, { recursive: true });
  const browser = await chromium.launch({ headless: true }),
    context = await browser.newContext({ viewport: { width: 1440, height: 960 } }),
    page = await context.newPage();
  const multipart = Array.from({ length: 240 }, () => input);
  const timer = Date.now();
  await page.goto(base);
  await page.waitForFunction(() => document.documentElement.dataset.ready === 'true');
  await page.locator('#tour-skip').click();
  await page.locator('#file-input').setInputFiles(multipart);
  await page.waitForFunction(
    () =>
      !document.querySelector('#import-button').disabled &&
      Number(document.querySelector('#library-total').textContent) >= 240,
    null,
    { timeout: 180000 },
  );
  const importMs = Date.now() - timer;
  const cdp = await context.newCDPSession(page);
  await cdp.send('Performance.enable');
  const heap = async () => {
    const metrics = (await cdp.send('Performance.getMetrics')).metrics;
    return {
      heapUsed: metrics.find((m) => m.name === 'JSHeapUsedSize').value,
      heapTotal: metrics.find((m) => m.name === 'JSHeapTotalSize').value,
    };
  };
  const initial = await heap();
  assert.equal(await page.locator('.asset-card').count(), 60);
  await page.locator('#select-assets').check();
  await page.locator('#create-from-assets').click();
  await page.waitForFunction(() => !document.querySelector('#process-button').disabled);
  const latencies = [];
  for (let i = 0; i < 11; i++) {
    const t = performance.now();
    await page.locator('.task-tab.active .tab-options').click();
    await page.getByRole('menuitem', { name: '复制任务', exact: true }).click();
    await page.waitForFunction(() => !document.querySelector('#process-button').disabled);
    latencies.push(performance.now() - t);
  }
  assert.equal(await page.locator('.task-tab').count(), 12);
  const t = performance.now();
  await page.locator('[data-activate]').first().click();
  await page.waitForFunction(() => document.querySelector('#base-image').naturalWidth > 0);
  const switchMs = performance.now() - t;
  const after = await heap();
  assert.equal(await page.locator('#viewer img[src]').count(), 1);
  assert.equal(await page.locator('video[src],iframe[src]').count(), 0);
  const report = {
    result: 'PASS',
    libraryEntries: 240,
    pageMounted: 60,
    tasks: 12,
    perTaskAssets: 60,
    importMs,
    switchMs,
    copyReadyMs: { min: Math.min(...latencies), max: Math.max(...latencies) },
    initial,
    after,
    notes:
      'Chromium JS heap is not total process RSS; 768x512 synthetic TIFF, shared content, no simultaneous computation.',
  };
  await fs.writeFile(path.join(root, 'scale-report.json'), JSON.stringify(report, null, 2));
  console.log(JSON.stringify(report));
  await browser.close();
}
runAcceptance(main).catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
