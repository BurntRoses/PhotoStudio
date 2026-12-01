// Exercise an exported, fully offline point-cloud viewer with real GPU context
// loss and input. Usage: node scripts/cloud_viewer_smoke.cjs /absolute/viewer.html [output]
const { chromium } = require('playwright');
const fs = require('node:fs/promises');
const path = require('node:path');
const os = require('node:os');
const { pathToFileURL } = require('node:url');

function instrument() {
  const state = window.__cloudProbe = {
    id: Math.random().toString(36).slice(2), created: { buffers: 0, shaders: 0, programs: 0 },
    deleted: { buffers: 0, shaders: 0, programs: 0 }, uploads: [], draws: [], frames: [],
    contexts: [], lifecycle: [], gpuTimes: [], timerDisjoint: false,
  };
  const live = { buffers: new Set(), shaders: new Set(), programs: new Set() };
  const context = HTMLCanvasElement.prototype.getContext;
  HTMLCanvasElement.prototype.getContext = function (type, ...args) {
    const gl = context.call(this, type, ...args);
    if (gl && /^webgl/.test(type) && this.id === 'c') window.__cloudGL = gl;
    return gl;
  };
  const prototype = WebGLRenderingContext.prototype;
  for (const [kind, single] of [['buffers', 'Buffer'], ['shaders', 'Shader'], ['programs', 'Program']]) {
    const create = prototype['create' + single], remove = prototype['delete' + single];
    prototype['create' + single] = function (...args) {
      const value = create.apply(this, args);
      if (value) { state.created[kind]++; live[kind].add(value); }
      return value;
    };
    prototype['delete' + single] = function (value) {
      if (live[kind].delete(value)) state.deleted[kind]++;
      return remove.call(this, value);
    };
  }
  const upload = prototype.bufferData, draw = prototype.drawArrays;
  prototype.bufferData = function (target, data, usage) {
    state.uploads.push({ bytes: typeof data === 'number' ? data : data?.byteLength || 0, usage });
    return upload.apply(this, arguments);
  };
  prototype.drawArrays = function (mode, first, count) {
    state.draws.push({ mode, count });
    return draw.apply(this, arguments);
  };
  const raf = window.requestAnimationFrame;
  window.requestAnimationFrame = function (callback) {
    if (callback.name !== 'draw') return raf.call(this, callback);
    return raf.call(this, time => {
      const gl = window.__cloudGL, ext = window.__cloudTimer;
      const query = ext && gl && !gl.isContextLost() ? ext.createQueryEXT() : null;
      if (query) ext.beginQueryEXT(ext.TIME_ELAPSED_EXT, query);
      const started = performance.now(), count = state.draws.length;
      try { callback(time); }
      finally {
        state.frames.push({ cpu: performance.now() - started, time, calls: state.draws.length - count });
        if (query) {
          ext.endQueryEXT(ext.TIME_ELAPSED_EXT);
          const poll = () => {
            if (gl.isContextLost()) return;
            if (gl.getParameter(ext.GPU_DISJOINT_EXT)) { state.timerDisjoint = true; ext.deleteQueryEXT(query); return; }
            if (!ext.getQueryObjectEXT(query, ext.QUERY_RESULT_AVAILABLE_EXT)) { setTimeout(poll, 15); return; }
            state.gpuTimes.push(ext.getQueryObjectEXT(query, ext.QUERY_RESULT_EXT) / 1e6);
            ext.deleteQueryEXT(query);
          };
          setTimeout(poll, 15);
        }
      }
    });
  };
  document.addEventListener('webglcontextlost', () => {
    state.contexts.push('lost');
    for (const values of Object.values(live)) values.clear();
  }, true);
  document.addEventListener('webglcontextrestored', () => state.contexts.push('restored'), true);
  for (const type of ['pagehide', 'pageshow']) window.addEventListener(type, event => {
    state.lifecycle.push({ type, persisted: event.persisted });
  });
  window.__cloudSnapshot = () => JSON.parse(JSON.stringify({ ...state,
    live: Object.fromEntries(Object.entries(live).map(([key, value]) => [key, value.size])),
    yaw: document.querySelector('#c')?.dataset.yaw,
    zoom: document.querySelector('#c')?.dataset.zoom,
    renderer: document.querySelector('#c')?.dataset.renderer,
  }));
}

const quantile = (values, fraction) => [...values].sort((a, b) => a - b)[Math.floor((values.length - 1) * fraction)] || 0;
async function main(input, output) {
  await fs.mkdir(output, { recursive: true });
  const browser = await chromium.launch({ args: ['--use-angle=metal', '--enable-gpu'] });
  const report = { file: path.resolve(input), results: [], errors: [], network: [] };
  const check = (name, pass, details = {}) => report.results.push({ name, result: pass ? 'PASS' : 'FAIL', ...details });
  const settle = page => page.waitForTimeout(85);
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
    page.on('pageerror', error => report.errors.push(error.message));
    page.on('console', message => { if (message.type() === 'error') report.errors.push(message.text()); });
    page.on('request', request => { if (/^https?:/.test(request.url())) report.network.push(request.url()); });
    await page.addInitScript(instrument);
    await page.goto(pathToFileURL(path.resolve(input)).href);
    await page.waitForFunction(() => document.querySelector('#c')?.dataset.yaw);
    report.model = await page.evaluate(() => {
      const model = JSON.parse(document.querySelector('#model').textContent), gl = window.__cloudGL;
      const debug = gl?.getExtension('WEBGL_debug_renderer_info');
      return { points: model.points.length, cameras: model.cameras.length, kind: model.kind,
        gpu: gl ? gl.getParameter(debug ? debug.UNMASKED_RENDERER_WEBGL : gl.RENDERER) : null };
    });
    const initial = await page.evaluate(() => window.__cloudSnapshot());
    check('file:// initializes the complete real model on WebGL', initial.renderer === 'webgl' && report.model.points > 0, report.model);
    check('two fixed buffers and one complete point upload', initial.live.buffers === 2 && initial.uploads.filter(item => item.bytes === report.model.points * 24).length === 1,
      { live: initial.live, uploads: initial.uploads });
    const idleStart = initial.frames.length;
    await page.waitForTimeout(250);
    check('static viewer schedules no continuous draw', (await page.evaluate(() => window.__cloudSnapshot())).frames.length === idleStart);
    await page.screenshot({ path: path.join(output, 'offline-initial.png') });

    await page.locator('#c').focus();
    await page.keyboard.press('ArrowRight'); await settle(page);
    const right = await page.locator('#c').getAttribute('data-yaw');
    await page.keyboard.press('+'); await settle(page);
    const enlarged = await page.locator('#c').getAttribute('data-zoom');
    await page.keyboard.press('Home'); await settle(page);
    check('canvas keyboard rotation, zoom and Home reset', Number(right) > Number(initial.yaw) && Number(enlarged) > 1
      && await page.locator('#c').getAttribute('data-yaw') === initial.yaw
      && await page.locator('#c').getAttribute('data-zoom') === '1.0000');

    await page.locator('#sources').click();
    const options = page.locator('#source-menu [role=option]');
    check('source menu opens and focuses the first camera', await options.count() === report.model.cameras
      && await options.first().evaluate(element => element === document.activeElement));
    await page.keyboard.press('End');
    const endFocused = await options.last().evaluate(element => element === document.activeElement);
    await page.keyboard.press('ArrowDown');
    const wrapped = await options.first().evaluate(element => element === document.activeElement);
    await page.keyboard.press('Escape');
    check('source keyboard wraps, closes and returns trigger focus', endFocused && wrapped
      && await page.locator('#source-menu').isHidden()
      && await page.locator('#sources').evaluate(element => element === document.activeElement));
    await page.locator('#sources').click(); await options.nth(3).click(); await settle(page);
    check('source selection displays embedded source image', await page.locator('#photo').isVisible()
      && await page.locator('#photo-image').evaluate(image => image.complete && image.naturalWidth > 0)
      && await options.nth(3).getAttribute('aria-selected') === 'true');
    await page.locator('#align').click(); await settle(page);
    check('align to the selected reconstructed camera', await page.locator('#align').getAttribute('aria-pressed') === 'true'
      && await page.locator('#c').getAttribute('data-yaw') === '0.0000');
    await page.screenshot({ path: path.join(output, 'source-aligned.png') });
    await page.locator('#reset').click(); await settle(page);
    check('fit resets source alignment', await page.locator('#align').getAttribute('aria-pressed') === 'false');

    const beforeDrag = await page.evaluate(() => {
      window.__cloudTimer = window.__cloudGL.getExtension('EXT_disjoint_timer_query');
      return window.__cloudSnapshot();
    });
    const session = await page.context().newCDPSession(page);
    await session.send('Performance.enable');
    const beforeMetrics = await session.send('Performance.getMetrics');
    const bounds = await page.locator('#c').boundingBox();
    await page.mouse.move(bounds.x + bounds.width * .28, bounds.y + bounds.height * .50);
    await page.mouse.down();
    for (let index = 0; index < 90; index++) {
      await page.mouse.move(bounds.x + bounds.width * (.28 + index / 90 * .34),
        bounds.y + bounds.height * (.50 + Math.sin(index / 14) * .07));
    }
    await page.mouse.up(); await page.waitForTimeout(150);
    const afterMetrics = await session.send('Performance.getMetrics');
    const afterDrag = await page.evaluate(() => { window.__cloudTimer = null; return window.__cloudSnapshot(); });
    const dragFrames = afterDrag.frames.slice(beforeDrag.frames.length), gpu = afterDrag.gpuTimes.slice(beforeDrag.gpuTimes.length);
    const metric = (data, name) => data.metrics.find(item => item.name === name)?.value || 0;
    check('real drag rotates without rebuilding or uploading buffers', afterDrag.yaw !== beforeDrag.yaw
      && afterDrag.created.buffers === beforeDrag.created.buffers && afterDrag.uploads.length === beforeDrag.uploads.length,
      { frames: dragFrames.length, final_yaw: afterDrag.yaw, live: afterDrag.live });
    check('each dense-cloud rotation frame submits at most two draws', dragFrames.length > 25
      && dragFrames.every(frame => frame.calls <= 2)
      && afterDrag.draws.slice(beforeDrag.draws.length).filter(draw => draw.mode === 0).every(draw => draw.count === report.model.points));
    report.rotation = { points: report.model.points, frames: dragFrames.length,
      callback_cpu_ms: { median: quantile(dragFrames.map(frame => frame.cpu), .5), p95: quantile(dragFrames.map(frame => frame.cpu), .95) },
      frame_gap_ms: { median: quantile(dragFrames.slice(1).map((frame, index) => frame.time - dragFrames[index].time), .5),
        p95: quantile(dragFrames.slice(1).map((frame, index) => frame.time - dragFrames[index].time), .95) },
      gpu_ms: gpu.length ? { samples: gpu.length, median: quantile(gpu, .5), p95: quantile(gpu, .95), disjoint: afterDrag.timerDisjoint } : null,
      task_ms: (metric(afterMetrics, 'TaskDuration') - metric(beforeMetrics, 'TaskDuration')) * 1000 };

    const beforePan = await page.locator('#c').getAttribute('data-yaw');
    await page.keyboard.down('Shift');
    await page.mouse.move(bounds.x + 500, bounds.y + 300); await page.mouse.down();
    await page.mouse.move(bounds.x + 565, bounds.y + 325, { steps: 5 }); await page.mouse.up();
    await page.keyboard.up('Shift'); await settle(page);
    check('Shift drag pans without changing rotation', await page.locator('#c').getAttribute('data-yaw') === beforePan);
    const zoomBefore = Number(await page.locator('#c').getAttribute('data-zoom'));
    await page.mouse.wheel(0, -120); await settle(page);
    check('wheel zoom remains interactive', Number(await page.locator('#c').getAttribute('data-zoom')) > zoomBefore);
    await page.locator('#cloud').click(); await settle(page);
    const noCloud = await page.evaluate(() => window.__cloudSnapshot().draws.slice(-1)[0]);
    check('cloud toggle switches off point submissions', await page.locator('#cloud').getAttribute('aria-pressed') === 'false' && noCloud.mode === 1);
    await page.locator('#cloud').click(); await settle(page);

    await page.evaluate(() => {
      window.__cloudLoss = window.__cloudGL.getExtension('WEBGL_lose_context');
      window.__cloudLoss.loseContext();
    });
    await page.waitForFunction(() => window.__cloudGL.isContextLost()); await settle(page);
    check('real context loss shows readable status', await page.locator('#render-status').textContent() === '图形上下文已中断');
    await page.evaluate(() => window.__cloudLoss.restoreContext());
    await page.waitForFunction(() => !window.__cloudGL.isContextLost()); await settle(page);
    const recovered = await page.evaluate(() => window.__cloudSnapshot());
    check('real context restore rebuilds two buffers and redraws', recovered.live.buffers === 2
      && recovered.renderer === 'webgl' && await page.locator('#render-status').textContent() === '',
      { contexts: recovered.contexts, live: recovered.live });
    for (let cycle = 0; cycle < 2; cycle++) {
      await page.evaluate(() => { window.__cloudLoss = window.__cloudGL.getExtension('WEBGL_lose_context'); window.__cloudLoss.loseContext(); });
      await page.waitForFunction(() => window.__cloudGL.isContextLost()); await settle(page);
      await page.evaluate(() => window.__cloudLoss.restoreContext());
      await page.waitForFunction(() => !window.__cloudGL.isContextLost()); await settle(page);
    }
    const repeated = await page.evaluate(() => window.__cloudSnapshot());
    check('repeated real context recovery keeps fixed resource counts', repeated.live.buffers === 2 && repeated.live.shaders === 2 && repeated.live.programs === 1,
      { live: repeated.live, created: repeated.created });

    await page.evaluate(() => window.dispatchEvent(new PageTransitionEvent('pagehide', { persisted: true })));
    await page.waitForFunction(() => window.__cloudGL.isContextLost()); await settle(page);
    const hidden = await page.evaluate(() => window.__cloudSnapshot());
    check('pagehide releases all buffers, shaders and programs', Object.values(hidden.live).every(value => value === 0), { live: hidden.live });
    await page.evaluate(() => window.dispatchEvent(new PageTransitionEvent('pageshow', { persisted: true })));
    let lifecycleRecovered = true;
    try { await page.waitForFunction(() => !window.__cloudGL.isContextLost(), null, { timeout: 1800 }); }
    catch { lifecycleRecovered = false; }
    await settle(page);
    const shown = await page.evaluate(() => window.__cloudSnapshot());
    check('persisted pageshow restores the actual lost GPU context', lifecycleRecovered && shown.live.buffers === 2,
      { live: shown.live, contexts: shown.contexts, lifecycle: shown.lifecycle });
    // Restore with the saved test extension after a failed recovery so the final
    // screenshot and remaining checks do not hide the first failing lifecycle.
    if (!lifecycleRecovered) {
      await page.evaluate(() => window.__cloudLoss.restoreContext());
      await page.waitForFunction(() => !window.__cloudGL.isContextLost()); await settle(page);
    }
    await page.screenshot({ path: path.join(output, 'after-context-recovery.png') });
    const historyBefore = await page.evaluate(() => window.__cloudProbe.id);
    const away = path.join(output, 'away.html'); await fs.writeFile(away, '<!doctype html><title>away</title>');
    await page.goto(pathToFileURL(away).href); await page.goBack();
    await page.waitForFunction(() => document.querySelector('#c')?.dataset.yaw); await settle(page);
    const historyAfter = await page.evaluate(() => window.__cloudSnapshot());
    report.history = { actual_bfcache: historyBefore === historyAfter.id, lifecycle: historyAfter.lifecycle };
    check('actual file navigation and back yields an interactive viewer', historyAfter.renderer === 'webgl'
      && !await page.evaluate(() => window.__cloudGL.isContextLost()), report.history);

    const fallback = await browser.newPage({ viewport: { width: 1440, height: 900 } });
    fallback.on('pageerror', error => report.errors.push('fallback: ' + error.message));
    fallback.on('request', request => { if (/^https?:/.test(request.url())) report.network.push(request.url()); });
    await fallback.addInitScript(instrument);
    await fallback.addInitScript(() => {
      const original = HTMLCanvasElement.prototype.getContext;
      HTMLCanvasElement.prototype.getContext = function (type, ...args) {
        return /^webgl/.test(type) ? null : original.call(this, type, ...args);
      };
      const draw = CanvasRenderingContext2D.prototype.fillRect, clear = CanvasRenderingContext2D.prototype.clearRect;
      window.__cloudFallbackPoints = 0;
      CanvasRenderingContext2D.prototype.clearRect = function (...args) { window.__cloudFallbackPoints = 0; return clear.apply(this, args); };
      CanvasRenderingContext2D.prototype.fillRect = function (...args) { window.__cloudFallbackPoints++; return draw.apply(this, args); };
    });
    await fallback.goto(pathToFileURL(path.resolve(input)).href);
    await fallback.waitForFunction(() => document.querySelector('#c')?.dataset.yaw);
    const fallbackInitial = await fallback.evaluate(() => ({ ...window.__cloudSnapshot(), points: window.__cloudFallbackPoints,
      canvases: document.querySelectorAll('main canvas').length }));
    check('no-GPU fallback displays sampled points and preserves the input surface', fallbackInitial.renderer === 'canvas2d'
      && fallbackInitial.canvases === 2 && fallbackInitial.points > 0 && fallbackInitial.points <= 20000,
      { renderer: fallbackInitial.renderer, points: fallbackInitial.points, canvases: fallbackInitial.canvases });
    await fallback.locator('#c').focus(); await fallback.keyboard.press('ArrowLeft'); await settle(fallback);
    check('no-GPU keyboard still changes the rendered view', await fallback.locator('#c').getAttribute('data-yaw') !== fallbackInitial.yaw);
    await fallback.locator('#sources').click(); await fallback.locator('#source-menu [role=option]').first().click();
    await fallback.locator('#align').click(); await settle(fallback);
    check('no-GPU source photos and camera alignment remain usable', await fallback.locator('#photo').isVisible()
      && await fallback.locator('#align').getAttribute('aria-pressed') === 'true');
    await fallback.screenshot({ path: path.join(output, 'no-gpu-fallback.png') });
    check('viewer requires zero network requests', report.network.length === 0);
    check('all exercised states have zero JavaScript errors', report.errors.length === 0, { errors: report.errors });
  } catch (error) {
    report.errors.push(error.stack); check('acceptance completed without interruption', false);
  } finally { await browser.close(); }
  report.result = report.results.some(item => item.result === 'FAIL') ? 'FAIL' : 'PASS';
  await fs.writeFile(path.join(output, 'cloud-viewer-report.json'), JSON.stringify(report, null, 2) + '\n');
  console.log(JSON.stringify({ result: report.result, checks: report.results.length,
    failed: report.results.filter(item => item.result === 'FAIL'), rotation: report.rotation,
    report: path.join(output, 'cloud-viewer-report.json') }, null, 2));
  return report;
}
if (require.main === module) {
  const [input, destination] = process.argv.slice(2);
  if (!input) { console.error('Usage: node scripts/cloud_viewer_smoke.cjs /absolute/viewer.html [output]'); process.exitCode = 2; }
  else (async () => {
    const temporary = destination ? null : await fs.mkdtemp(path.join(os.tmpdir(), 'photostudio-cloud-viewer-'));
    try { const report = await main(input, destination || temporary); if (report.result !== 'PASS') process.exitCode = 1; }
    finally { if (temporary) await fs.rm(temporary, { recursive: true, force: true }); }
  })().catch(error => { console.error(error); process.exitCode = 1; });
}
module.exports = { main };
