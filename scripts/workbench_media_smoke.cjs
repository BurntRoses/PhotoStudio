#!/usr/bin/env node
const { runAcceptance } = require('./browser_acceptance.cjs');
const assert = require('node:assert/strict'),
  fs = require('node:fs/promises'),
  path = require('node:path');
const { chromium } = require('playwright');
async function main(args) {
  const [base, output, input] = args;
  assert(['127.0.0.1', 'localhost'].includes(new URL(base).hostname));
  const root = path.resolve(output);
  assert(!root.startsWith(path.resolve(__dirname, '..') + path.sep));
  await fs.mkdir(root, { recursive: true });
  const inputs = [];
  for (let i = 0; i < 4; i++) {
    const file = path.join(root, `media_${i}${path.extname(input)}`);
    await fs.copyFile(input, file);
    inputs.push(file);
  }
  const browser = await chromium.launch({ headless: true }),
    context = await browser.newContext({ viewport: { width: 1440, height: 960 } }),
    page = await context.newPage(),
    errors = [],
    checks = [];
  page.on('pageerror', (e) => errors.push(e.message));
  const ready = () => page.waitForFunction(() => document.documentElement.dataset.ready === 'true');
  const prepared = () =>
    page.waitForFunction(() => !document.querySelector('#process-button').disabled);
  const finish = () =>
    page.waitForSelector('.task-tab.active .tab-status.finished', { timeout: 180000 });
  try {
    await page.goto(base);
    await ready();
    await page.locator('#tour-skip').click();
    await page.locator('#new-task').click();
    await page.locator('#file-input').setInputFiles(inputs);
    await prepared();
    for (const method of ['timelapse', 'deflicker', 'spin360']) {
      await page.locator(`[data-method="${method}"]`).click();
      await prepared();
      await page.locator('#resolution').selectOption('1600');
      const previous = await page.evaluate(() => localStorage.getItem('photostudio.lastJob'));
      await page.locator('#process-button').click();
      await page.waitForFunction(
        (id) => localStorage.getItem('photostudio.lastJob') !== id,
        previous,
      );
      await finish();
      if (method === 'spin360') {
        await page.frameLocator('#result-html').locator('img').first().waitFor();
        assert(await page.locator('[data-view="compare"]').isDisabled());
      } else {
        await page.waitForFunction(() => document.querySelector('#result-video').readyState >= 2);
        await page.locator('#result-video').evaluate((v) => v.play());
        assert(await page.locator('[data-view="compare"]').isDisabled());
      }
      await page.waitForTimeout(250);
      await page.reload();
      await ready();
      assert(
        await page.locator(method === 'spin360' ? '#result-html' : '#result-video').isVisible(),
      );
      await page.screenshot({ path: path.join(root, `${method}.png`) });
      checks.push(method + ' playback and reload');
    }
    await page.locator('[data-method="average"]').click();
    await prepared();
    await page.locator('[data-tab="inspect"]').click();
    await page.locator('#preprocess-button').click();
    await finish();
    await page.waitForFunction(
      () => !document.querySelector('#use-aligned').classList.contains('hidden'),
    );
    await page.waitForTimeout(250);
    await page.reload();
    await ready();
    await page.locator('[data-tab="inspect"]').click();
    await page.locator('#use-aligned').click();
    await prepared();
    assert.equal(await page.locator('#asset-count').innerText(), '4');
    assert.equal(await page.locator('#auto-align').isChecked(), false);
    checks.push('registration overlay, reload and aligned batch adoption');
    assert.deepEqual(errors, []);
    console.log(JSON.stringify({ result: 'PASS', checks, errors }));
    await fs.writeFile(
      path.join(root, 'media-report.json'),
      JSON.stringify({ result: 'PASS', checks, errors }, null, 2),
    );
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
