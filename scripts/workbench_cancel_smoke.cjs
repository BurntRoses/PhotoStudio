#!/usr/bin/env node
const { runAcceptance } = require('./browser_acceptance.cjs');
const assert = require('node:assert/strict'),
  fs = require('node:fs/promises'),
  path = require('node:path'),
  { chromium } = require('playwright');
async function main(args) {
  const [base, output, input] = args;
  assert(['127.0.0.1', 'localhost'].includes(new URL(base).hostname));
  const root = path.resolve(output);
  assert(!root.startsWith(path.resolve(__dirname, '..') + path.sep));
  await fs.mkdir(root, { recursive: true });
  const browser = await chromium.launch({ headless: true }),
    context = await browser.newContext({ viewport: { width: 1440, height: 960 } }),
    page = await context.newPage(),
    errors = [];
  page.on('pageerror', (e) => errors.push(e.message));
  const ready = () =>
      page.waitForFunction(() => !document.querySelector('#process-button').disabled),
    last = () => page.evaluate(() => localStorage.getItem('photostudio.lastJob'));
  const start = async () => {
    const old = await last();
    await page.locator('#process-button').click();
    await page.waitForFunction((id) => localStorage.getItem('photostudio.lastJob') !== id, old);
    return last();
  };
  try {
    await page.goto(base);
    await page.waitForFunction(() => document.documentElement.dataset.ready === 'true');
    await page.locator('#tour-skip').click();
    await page.locator('#new-task').click();
    await page.locator('#file-input').setInputFiles([input, input]);
    await ready();
    await page.locator('[data-method="precision_average"]').click();
    await ready();
    const first = await start();
    await page.waitForSelector('.task-tab.active .tab-status.finished', { timeout: 180000 });
    const firstHref = await page.locator('#result-list .output-item').first().getAttribute('href');
    const second = await start();
    assert.equal(
      await page.locator('#result-list .output-item').first().getAttribute('href'),
      firstHref,
    );
    await page.locator('#cancel-button').click();
    await page.waitForSelector('.task-tab.active .tab-status.cancelled', { timeout: 180000 });
    assert.equal(
      (await (await context.request.get(`${base}/api/jobs/${second}`)).json()).status,
      'cancelled',
    );
    assert.equal(
      await page.locator('#result-list .output-item').first().getAttribute('href'),
      firstHref,
    );
    await page.locator('#history-button').click();
    await page.locator(`[data-retry-job="${second}"]`).click();
    await page.waitForFunction(() =>
      document.querySelector(
        '.task-tab.active .tab-status.queued,.task-tab.active .tab-status.running',
      ),
    );
    const task = await page.locator('.task-tab.active').getAttribute('data-task');
    await page.locator(`[data-close="${task}"]`).click();
    assert(await page.locator('#library-page').isVisible());
    const jobs = await (await context.request.get(`${base}/api/jobs?limit=200`)).json();
    const retry = jobs.items.find(
      (j) => j.client_task_id === task && j.id !== first && j.id !== second,
    );
    assert(retry);
    await page.waitForSelector(
      `.history-row:has([data-job-id="${retry.id}"]) .history-status.finished`,
      { timeout: 180000 },
    );
    await page.locator(`[data-job-id="${retry.id}"]`).click();
    await page.waitForSelector('#result-list .output-item');
    assert.deepEqual(errors, []);
    const report = {
      result: 'PASS',
      checks: [
        'old result stays available during rerun and cancellation',
        'cancel a real full-resolution NEF run',
        'retry original snapshot',
        'closing tab keeps background run, task center reopens it',
      ],
      first,
      cancelled: second,
      errors,
    };
    await fs.writeFile(path.join(root, 'cancel-report.json'), JSON.stringify(report, null, 2));
    console.log(JSON.stringify(report));
  } catch (e) {
    await page.screenshot({ path: path.join(root, 'failure.png') });
    throw e;
  } finally {
    await browser.close();
  }
}
runAcceptance(main).catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
