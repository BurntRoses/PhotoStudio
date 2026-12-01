#!/usr/bin/env node
// Consecutive library/sample actions and delayed replies in an isolated workspace.
const { runAcceptance } = require('./browser_acceptance.cjs');
const { chooseOption } = require('./browser_helpers.cjs');
const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const path = require('node:path');

async function main([base, output]) {
  assert(['127.0.0.1', 'localhost'].includes(new URL(base).hostname));
  await fs.mkdir(output, { recursive: true });
  const browser = await chromium.launch(), context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const page = await context.newPage(), checks = [], errors = [], prefix = `state-${Date.now()}-`;
  page.on('pageerror', error => errors.push(error.message));
  const check = text => { checks.push(text); console.log('PASS ' + text); };
  const settled = () => page.waitForFunction(() => !document.getAnimations().some(animation => animation.playState === 'running' && animation.effect?.getTiming().iterations !== Infinity));
  const idle = () => page.waitForFunction(() => document.querySelector('#asset-grid').getAttribute('aria-busy') === 'false');
  const search = async value => {
    await page.locator('#asset-search').fill(value);
    await page.waitForResponse(response => response.url().includes('/api/assets?') && new URL(response.url()).searchParams.get('q') === value);
    await idle();
  };
  const language = async value => {
    await page.locator('#settings-button').click(); await chooseOption(page, '#language-select', value);
    await page.keyboard.press('Escape'); await settled();
  };
  try {
    await page.goto(base); await page.waitForSelector('html[data-ready=true]');
    if (await page.locator('#tour-skip').isVisible()) await page.locator('#tour-skip').click();
    const bytes = await fs.readFile(path.resolve(__dirname, '../apps/studio-web/assets/examples/lily-focus-thumb.jpg'));
    await page.locator('#file-input').setInputFiles(Array.from({ length: 65 }, (_, index) => ({ name: prefix + String(index).padStart(3, '0') + '.jpg', mimeType: 'image/jpeg', buffer: bytes })));
    await page.waitForFunction(() => !document.querySelector('#import-button').disabled); await idle();
    await search(prefix); await chooseOption(page, '#asset-sort', 'name');
    if (await page.locator('#asset-sort-direction').getAttribute('aria-pressed') === 'true') await page.locator('#asset-sort-direction').click();
    await idle();
    await page.locator('.asset-open').first().click();
    await search(prefix + '064'); await page.locator('.asset-open').click({ modifiers: ['Shift'] });
    assert.equal(await page.locator('.asset-card.selected').count(), 1);
    assert((await page.locator('#selection-count').textContent()).includes('1'));
    check('Shift click still selects a visible file after search removes the previous range anchor');

    await search(prefix); await page.locator('#select-assets').check();
    assert.equal(await page.locator('.asset-card.selected').count(), 60);
    await page.locator('#asset-next').click(); await idle();
    assert.equal(await page.locator('.asset-card').count(), 5);
    await page.locator('#select-assets').check();
    assert((await page.locator('#selection-count').textContent()).includes('65'));
    await page.locator('#asset-previous').click(); await idle();
    assert.equal(await page.locator('.asset-card.selected').count(), 60);
    assert.equal(await page.locator('#select-assets').isChecked(), true);
    await search(prefix + '064');
    assert.equal(await page.locator('.asset-card.selected').count(), 0);
    check('page-level select all preserves selections across pages while a new search resets selection and pagination');

    let delayed;
    await page.route('**/api/assets?**', async route => {
      if (new URL(route.request().url()).searchParams.get('q') !== prefix + 'slow') return route.continue();
      const response = await route.fetch(); delayed = () => route.fulfill({ response }).catch(() => {});
    });
    await page.locator('#asset-search').fill(prefix + 'slow');
    await page.waitForFunction(() => document.querySelector('#asset-grid').getAttribute('aria-busy') === 'true');
    while (!delayed) await new Promise(resolve => setTimeout(resolve, 10));
    await search(prefix + '064'); await delayed(); await settled();
    assert.equal(await page.locator('.asset-card').count(), 1);
    assert((await page.locator('.asset-name').textContent()).endsWith('064.jpg'));
    await page.unroute('**/api/assets?**');
    check('an older delayed search reply cannot replace the newer query or leave the library busy');

    await page.locator('#new-collection').click(); await page.locator('#name-value').fill(prefix + 'collection');
    await page.locator('#name-dialog button[value=save]').click();
    await page.waitForFunction(name => document.querySelector('#library-title').textContent === name, prefix + 'collection'); await idle();
    await page.locator('#examples-button').click(); await page.waitForSelector('.example-card'); await settled();
    assert.equal(await page.locator('#rename-collection').isVisible(), false);
    assert.equal(await page.locator('#delete-collection').isVisible(), false);
    assert.equal(await page.locator('#library-title').getAttribute('data-user-content'), null);
    await language('en'); assert.equal(await page.locator('#library-title').textContent(), 'Examples');
    await page.locator('#asset-search').fill('contrast');
    await page.waitForFunction(() => document.querySelectorAll('.example-card:not(.hidden)').length > 0);
    assert.equal(await page.locator('[data-example="photo:portrait"]').isVisible(), true);
    const count = await page.locator('.example-card:visible').count();
    assert.equal((await page.locator('#asset-summary').textContent()).trim(), `${count} sets`);
    await language('zh-CN');
    assert.equal(await page.locator('.example-card:visible').count(), 0);
    await page.locator('#asset-search').fill('局部对比');
    await page.waitForFunction(() => document.querySelectorAll('.example-card:not(.hidden)').length > 0);
    await page.locator('#asset-search').fill('');
    check('collection management never leaks into samples; title and searchable method names follow the current language');

    const first = page.locator('.sample-info-trigger').first(); await first.click();
    await page.locator('#sample-method-filter').evaluate(el => el.value = 'focus');
    await page.locator('#sample-method-filter').dispatchEvent('change');
    await page.waitForSelector('.sample-info-popover', { state: 'hidden' });
    await chooseOption(page, '#sample-method-filter', '');
    await first.click(); await page.locator('#asset-search').fill('no-sample-' + prefix);
    await page.waitForSelector('.sample-info-popover', { state: 'hidden' });
    await page.locator('#asset-search').fill('');
    await chooseOption(page, '[data-example="photo:portrait"] .sample-method-choice', 'develop');
    await page.locator('#refresh-examples').click();
    await page.waitForResponse(response => response.url().endsWith('/api/algorithm-examples'));
    assert.equal(await page.locator('[data-example="photo:portrait"] .sample-method-choice').inputValue(), 'develop');
    await page.locator('#settings-button').click(); await page.locator('#show-examples').uncheck();
    await page.keyboard.press('Escape');
    assert.equal(await page.locator('#examples-button').isVisible(), false);
    assert.equal(await page.locator('#library-assets').isVisible(), true);
    await page.locator('#settings-button').click(); await page.locator('#show-examples').check(); await page.keyboard.press('Escape');
    await page.locator('#examples-button').click(); await settled();
    assert.equal(await page.locator('#examples-page').isVisible(), true);
    check('method/search filters dismiss hidden anchors, refresh retains per-card choice and hiding samples returns to assets');

    await page.locator('[data-library-scope=all]').click(); await idle();
    let finishFailure;
    await page.route('**/api/assets?**', async route => {
      if (new URL(route.request().url()).searchParams.get('q') !== prefix + 'failure') return route.continue();
      finishFailure = () => route.fulfill({ status: 503, contentType: 'application/json', body: JSON.stringify({ detail: 'library delayed failure' }) }).catch(() => {});
    });
    await page.locator('#asset-search').fill(prefix + 'failure');
    await page.waitForFunction(() => document.querySelector('#asset-grid').getAttribute('aria-busy') === 'true');
    while (!finishFailure) await new Promise(resolve => setTimeout(resolve, 10));
    await page.locator('#examples-button').click(); await settled();
    const sampleSummary = await page.locator('#asset-summary').textContent();
    await finishFailure(); await page.waitForTimeout(100);
    assert.equal(await page.locator('#asset-summary').textContent(), sampleSummary);
    await page.unroute('**/api/assets?**');
    check('a background asset request failure cannot overwrite the active sample count');

    for (let index = 0; index < 6; index++) {
      await page.locator('[data-library-scope=trash]').click();
      await page.locator('#examples-button').click();
    }
    await settled();
    assert.equal(await page.locator('#library-title').textContent(), '示例照片');
    assert.equal(await page.locator('.library-scope.active').count(), 1);
    assert.equal(await page.locator('#sample-method-filter + .ps-select-host button').isVisible(), true);
    assert.equal(await page.locator('#asset-format-host').isVisible(), false);
    assert.deepEqual(errors, []);
    check('rapid trash/sample navigation settles on one matching title, selected navigation and command set');
    await page.screenshot({ path: path.join(output, 'library-state.png') });
    await fs.writeFile(path.join(output, 'library-state-report.json'), JSON.stringify({ result: 'PASS', checks, errors }, null, 2));
  } catch (error) {
    await page.screenshot({ path: path.join(output, 'failure.png') });
    await fs.writeFile(path.join(output, 'library-state-report.json'), JSON.stringify({ result: 'FAIL', checks, errors, failure: error.message }, null, 2));
    throw error;
  } finally { await browser.close(); }
}
if (require.main === module) runAcceptance(main).catch(error => { console.error(error); process.exitCode = 1; });
module.exports = { main };
