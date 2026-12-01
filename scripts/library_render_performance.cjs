#!/usr/bin/env node
// Compare equal library payloads with the archived source in an isolated browser.
const { runAcceptance } = require('./browser_acceptance.cjs');
const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const path = require('node:path');
async function main([base, output, baseline = '/tmp/photostudio-perf-baseline/apps/studio-web']) {
  assert(['127.0.0.1', 'localhost'].includes(new URL(base).hostname));
  await fs.mkdir(output, { recursive: true });
  const current = path.resolve(__dirname, '../apps/studio-web'), names = ['library.js', 'library-view.js', 'examples.js', 'example-state.js'];
  const browser = await chromium.launch(), results = {};
  const items = Array.from({ length: 60 }, (_, index) => ({ id: index.toString(16).padStart(16, '0'), name: `image-${String(index).padStart(3, '0')}.jpg`, type: 'jpg', bytes: 4096 + index, created_at: '2026-01-01T00:00:00Z', source: 'import', trashed: 0, rating: 0, flag: '', tags: [] }));
  const image = await fs.readFile(path.join(current, 'assets/examples/lily-focus-thumb.jpg'));
  try {
    for (const [variant, source] of [['before', baseline], ['after', current]]) {
      const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, reducedMotion: 'reduce' });
      await context.addInitScript(() => { window.__libraryPerf = { sampleInfoRenders: 0, sampleRenderMs: 0, sampleRenders: 0 }; });
      await context.route('**/studio-assets/src/*.js', async route => {
        const file = path.basename(new URL(route.request().url()).pathname);
        if (!names.includes(file)) return route.continue();
        let code = await fs.readFile(path.join(source, 'src', file), 'utf8');
        if (file === 'library.js') code = code.replace('this.workspace = workspace;', 'this.workspace = workspace; window.__libraryInstance=this;');
        if (file === 'examples.js') {
          code = code.replaceAll('card.sampleInfo.render(', '(window.__libraryPerf.sampleInfoRenders++,card.sampleInfo).render(');
          code = code.replace(/function render\(\)\{([\s\S]*?)\n  }\n  async function load/, (_, body) => 'function render(){const started=performance.now();try{' + body + '\n}finally{window.__libraryPerf.sampleRenders++;window.__libraryPerf.sampleRenderMs+=performance.now()-started;}\n  }\n  async function load');
        }
        await route.fulfill({ contentType: 'text/javascript', body: code });
      });
      await context.route('**/api/assets?**', route => route.fulfill({ json: { items, total: items.length, offset: 0, limit: 60 } }));
      await context.route(/\/api\/assets\/[0-9a-f]+\/preview\?/, route => route.fulfill({ contentType: 'image/jpeg', body: image }));
      const page = await context.newPage(), errors = [];
      page.on('pageerror', error => errors.push(error.message));
      await page.goto(base); await page.waitForSelector('html[data-ready=true]');
      if (await page.locator('#tour-skip').isVisible()) await page.locator('#tour-skip').click();
      await page.waitForFunction(() => document.querySelectorAll('.asset-card').length === 60 && document.querySelector('#asset-grid').getAttribute('aria-busy') === 'false');
      const selection = await page.evaluate(() => {
        const library = window.__libraryInstance;
        library.selected = new Set(library.items.filter((_, index) => index % 2 === 0).map(item => item.id));
        library.selection();
        const observer = new MutationObserver(() => {});
        observer.observe(document.querySelector('.library-main'), { subtree: true, childList: true, attributes: true, characterData: true });
        const started = performance.now();
        for (let index = 0; index < 100; index++) library.selection();
        const ms = performance.now() - started, mutations = observer.takeRecords().length;
        observer.disconnect();
        return { ms, mutations, selected: document.querySelectorAll('.asset-card.selected').length, count: document.querySelector('#selection-count').textContent };
      });
      const grid = await page.evaluate(async items => {
        const { renderAssetGrid } = await import('/studio-assets/src/library-view.js');
        const root = document.querySelector('#asset-grid'), original = [...root.children];
        renderAssetGrid(root, items);
        const observer = new MutationObserver(() => {}); observer.observe(root, { subtree: true, childList: true, attributes: true, characterData: true });
        const started = performance.now(); for (let index = 0; index < 100; index++) renderAssetGrid(root, items);
        const result = { ms: performance.now() - started, mutations: observer.takeRecords().length, identities: [...root.children].every((card, index) => card === original[index]) };
        observer.disconnect();
        renderAssetGrid(root,items.map((item,index)=>index===0?{...item,name:'renamed.jpg'}:item));
        window.__libraryInstance.selection();
        result.contentUpdateRetainsSelection=root.firstElementChild.querySelector('input').checked&&root.firstElementChild.querySelector('.asset-open').getAttribute('aria-pressed')==='true';
        renderAssetGrid(root,items);window.__libraryInstance.selection();return result;
      }, items);
      await page.locator('#examples-button').click(); await page.waitForSelector('.example-card');
      await page.waitForFunction(() => document.querySelector('#example-progress').textContent === '');
      const samples = await page.evaluate(async () => {
        const root = document.querySelector('#example-cards'), cards = [...root.children], selector = document.querySelector('#sample-method-filter');
        const observer = new MutationObserver(() => {}); observer.observe(root, { subtree: true, childList: true, attributes: true, characterData: true });
        const started = performance.now(); window.__libraryPerf.sampleRenderMs=0;window.__libraryPerf.sampleRenders=0;
        for (let index = 0; index < 100; index++) selector.dispatchEvent(new Event('change'));
        const result = { ms: performance.now() - started, mutations: observer.takeRecords().length, renderMs: window.__libraryPerf.sampleRenderMs, renders: window.__libraryPerf.sampleRenders, identities: [...root.children].every((card, index) => card === cards[index]) };
        observer.disconnect(); return result;
      });
      await page.evaluate(() => { window.__libraryPerf.sampleInfoRenders=0; });
      for (let index = 0; index < 5; index++) {
        const response = page.waitForResponse(response => new URL(response.url()).pathname === '/api/algorithm-examples');
        await page.locator('#refresh-examples').click(); await response;
        await page.waitForTimeout(20);
      }
      const refresh = await page.evaluate(() => ({ sampleInfoRenders: window.__libraryPerf.sampleInfoRenders, cards: document.querySelectorAll('.example-card').length }));
      assert.deepEqual(errors, []);
      assert.equal(selection.selected, 30); assert(grid.identities && samples.identities && grid.contentUpdateRetainsSelection);
      results[variant] = { selection, grid, samples, refresh };
      await context.close();
    }
    assert.equal(results.after.selection.selected, results.before.selection.selected);
    assert.equal(results.after.selection.count, results.before.selection.count);
    assert.equal(results.after.refresh.cards, results.before.refresh.cards);
    assert(results.after.selection.mutations < results.before.selection.mutations);
    assert(results.after.samples.mutations < results.before.samples.mutations);
    assert(results.after.refresh.sampleInfoRenders < results.before.refresh.sampleInfoRenders);
    const report = { result: 'PASS', browser: browser.version(), workload: { assets: 60, selectionCalls: 100, equalGridCalls: 100, sampleRenders: 100, metadataRefreshes: 5 }, ...results };
    await fs.writeFile(path.join(output, 'library-render-performance.json'), JSON.stringify(report, null, 2));console.log(JSON.stringify(report));
  } finally { await browser.close(); }
}
if (require.main === module) runAcceptance(main).catch(error => { console.error(error); process.exitCode=1; });
module.exports={main};
