#!/usr/bin/env node
const { runAcceptance } = require('./browser_acceptance.cjs');
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const path = require('node:path');
const { chromium } = require('playwright');
const { chooseMethod, chooseOption, chooseStage } = require('./browser_helpers.cjs');

async function main(args) {
  const [base, output] = args;
  assert(['localhost', '127.0.0.1'].includes(new URL(base).hostname));
  const root = path.resolve(output);
  assert(!root.startsWith(path.resolve(__dirname, '..') + path.sep));
  await fs.mkdir(root, { recursive: true });
  const browser = await chromium.launch({ headless: true });
  const context = await browser.newContext({ viewport: { width: 1440, height: 960 } });
  const page = await context.newPage(), errors = [];
  page.on('pageerror', error => errors.push(error.message));
  const ready = () => page.waitForFunction(() => document.documentElement.dataset.ready === 'true');
  try {
    await page.goto(base); await ready();
    await page.locator('#tour-skip').click();
    const before = (await (await context.request.get(base + '/api/jobs?limit=1')).json()).total;
    await page.locator('#guide-button').click();
    assert(await page.locator('#tour-card').isVisible());
    await page.locator('#tour-skip').click();
    assert.equal((await (await context.request.get(base + '/api/jobs?limit=1')).json()).total, before);
    await page.locator('#new-task').click();
    const catalog = await (await context.request.get(base + '/api/catalog')).json();
    const schema = (await (await context.request.get(base + '/api/parameters')).json()).methods;
    for (const method of catalog) {
      await chooseMethod(page, method.id);
      await chooseStage(page,'settings');
      const controls=(schema[method.id] || []).filter(parameter=>!parameter.key.endsWith('_stage'));
      assert.deepEqual(errors, [], method.id);
      assert.equal(await page.locator('#algorithm-params .parameter-field').count(), controls.length);
      assert.equal(await page.locator('#algorithm-params .parameter-field .help-button').count(), controls.length);
    }
    const first = await page.locator('.task-tab.active').getAttribute('data-task');
    await page.locator(`[data-task-menu="${first}"]`).click();
    await page.getByRole('menuitem', { name: '重命名', exact: true }).click();
    await page.locator('#name-value').fill('对比任务');
    await page.locator('#name-dialog button[value="save"]').click();
    await page.waitForFunction(() => document.querySelector('.task-tab.active').textContent.includes('对比任务'));
    assert.equal(await page.locator('#dock-right [data-panel="parameters"]').count(), 1);
    assert.equal(await page.locator('#dock-right [data-panel="information"]').count(), 1);
    await page.locator('#settings-button').click();
    await chooseOption(page, '#language-select', 'en');
    assert.equal(await page.locator('html').getAttribute('lang'), 'en');
    assert((await page.locator('.task-tab.active').textContent()).includes('对比任务'));
    await chooseOption(page, '#language-select', 'zh-CN');
    await page.locator('[data-panel="settings"] > .fixed-panel-head button').click();
    assert.equal(await page.evaluate(() => document.activeElement.id), 'settings-button');
    await page.waitForTimeout(250); await page.reload(); await ready();
    assert((await page.locator('.task-tab.active').textContent()).includes('对比任务'));
    for(const width of [1024,1280,1440]){
      await page.setViewportSize({width,height:800});
      assert(await page.locator('#inspector').isVisible());
      const inspector=await page.locator('#dock-right').boundingBox();
      assert(inspector.x>=0&&inspector.x+inspector.width<=width);
      const primary=await page.locator('#process-button').boundingBox();
      assert(primary.y+primary.height<=800);
    }
    await page.emulateMedia({ reducedMotion: 'reduce' });
    assert.equal(await page.locator('.tour-card').evaluate(el => getComputedStyle(el).animationName), 'none');
    assert.deepEqual(errors, []);
    const report = { result: 'PASS', modules: catalog.length, errors, checks: [
      'guide skip/reopen without a job', 'all module schema controls and help',
      'rename and IndexedDB reload', 'fixed editing column', 'language round trip and user names',
      'visible select keyboard interaction', 'dialog focus return', '1024–1440px desktop inspector and command', 'reduced motion',
    ] };
    await fs.writeFile(path.join(root, 'controls-report.json'), JSON.stringify(report, null, 2));
    console.log(JSON.stringify(report));
  } catch (error) {
    await page.screenshot({ path: path.join(root, 'failure.png') }); throw error;
  } finally { await browser.close(); }
}
runAcceptance(main).catch(error => { console.error(error); process.exitCode = 1; });
