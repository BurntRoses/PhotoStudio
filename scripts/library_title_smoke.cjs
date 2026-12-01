#!/usr/bin/env node
const { runAcceptance } = require('./browser_acceptance.cjs');
const { chooseOption } = require('./browser_helpers.cjs');
const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const path = require('node:path');
async function main([base, output]) {
  assert(['localhost', '127.0.0.1'].includes(new URL(base).hostname));
  await fs.mkdir(output, { recursive: true });
  const browser = await chromium.launch(), context = await browser.newContext(), page = await context.newPage(), errors = [];
  let collection;
  page.on('pageerror', error => errors.push(error.message));
  const language = async value => {
    await page.locator('#settings-button').click(); await chooseOption(page, '#language-select', value); await page.keyboard.press('Escape');
  };
  try {
    await page.goto(base); await page.waitForSelector('html[data-ready=true]');
    if (await page.locator('#tour-skip').isVisible()) await page.locator('#tour-skip').click();
    await page.locator('[data-library-scope=all]').click();
    await language('en');
    await page.waitForFunction(() => document.querySelector('#library-title').textContent === 'All assets');
    await page.locator('#new-collection').click(); await page.locator('#name-value').fill('全部素材');
    const created = page.waitForResponse(response => new URL(response.url()).pathname === '/api/collections' && response.request().method() === 'POST');
    await page.locator('#name-dialog button[value=save]').click(); collection = (await (await created).json()).id;
    await page.waitForFunction(() => document.querySelector('#library-title').hasAttribute('data-user-content'));
    assert.equal(await page.locator('#library-title').textContent(), '全部素材');
    for (const locale of ['zh-CN', 'en']) {
      await language(locale);
      assert.equal(await page.locator('#library-title').textContent(), '全部素材');
    }
    await page.locator('[data-library-scope=all]').click();
    await page.waitForFunction(() => document.querySelector('#library-title').textContent === 'All assets');
    assert.equal(await page.locator('#library-title').getAttribute('data-user-content'), null);
    await page.locator(`[data-collection="${collection}"]`).click();
    await page.waitForFunction(() => document.querySelector('#library-title').textContent === '全部素材');
    assert.deepEqual(errors, []);
    const report = { result: 'PASS', checks: ['same-source translated page title and literal collection name remain distinct through language and navigation round trips'], errors };
    await fs.writeFile(path.join(output, 'library-title-report.json'), JSON.stringify(report, null, 2)); console.log(JSON.stringify(report));
  } finally {
    if (collection) await context.request.delete(base + '/api/collections/' + collection);
    await browser.close();
  }
}
if (require.main === module) runAcceptance(main).catch(error => { console.error(error); process.exitCode = 1; });
module.exports = { main };
