import { test } from 'node:test';
import assert from 'node:assert/strict';
import { EditPreview } from '../apps/studio-web/src/edit-preview.js';
import { MaskPreview } from '../apps/studio-web/src/mask-preview.js';
import { jobOwners } from '../apps/studio-web/src/jobs-panel.js';

const settle = () => new Promise(resolve => setImmediate(resolve));
function fixture(t) {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const task = { id: 'task', items: [{ assetId: 'one' }], selected: 0, recipe: { exposure: 0 }, view: 'original' };
  const calls = [], shown = [], revoked = [], messages = [];
  let next = 0, current = task;
  t.mock.method(URL, 'createObjectURL', () => `blob:${++next}`);
  t.mock.method(URL, 'revokeObjectURL', url => revoked.push(url));
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    calls.push({ ...JSON.parse(options.body), signal: options.signal });
    return { ok: true, status: 200, blob: async () => new Blob(['preview']) };
  });
  const preview = new EditPreview({ current: () => current, allowed: task => task.view !== 'result' && !task.holding,
    snapshot: task => structuredClone(task.recipe), display: (task, url) => shown.push([task.view, url]),
    message: text => messages.push(text) });
  t.after(() => preview.release());
  return { task, calls, shown, revoked, messages, preview, switchTask: value => current = value };
}

test('same photo/recipe reuses the ready preview across views and does not downgrade quality', async t => {
  const f = fixture(t);
  f.preview.schedule(f.task, false); t.mock.timers.tick(40); await settle();
  f.task.view = 'compare'; f.preview.schedule(f.task, false);
  f.preview.schedule(f.task, true);
  assert.equal(f.calls.length, 1); assert.equal(f.calls[0].edge, 1600);
  assert.deepEqual(f.shown, [['original', 'blob:1'], ['compare', 'blob:1'], ['compare', 'blob:1']]);
});

test('fast preview upgrades once and owns at most two URLs until recipe or photo changes', async t => {
  const f = fixture(t);
  f.preview.schedule(f.task, true); t.mock.timers.tick(100); await settle();
  f.preview.schedule(f.task, false); t.mock.timers.tick(40); await settle();
  assert.deepEqual(f.calls.map(call => call.edge), [640, 1600]); assert.equal(f.preview.urls.size, 2);
  f.task.recipe.exposure = 1; f.preview.schedule(f.task, false);
  assert.deepEqual(f.revoked, ['blob:1', 'blob:2']);
  t.mock.timers.tick(40); await settle();
  assert.equal(f.calls[2].recipe.exposure, 1);
  f.task.items[0].assetId = 'two'; f.preview.schedule(f.task, false);
  assert.deepEqual(f.revoked, ['blob:1', 'blob:2', 'blob:3']);
});

test('coalesces repeated schedules, promotes scheduled fast work and retains a full request', async t => {
  const f = fixture(t);
  f.preview.schedule(f.task, true); f.preview.schedule(f.task, true);
  f.preview.schedule(f.task, false); f.preview.schedule(f.task, true);
  t.mock.timers.tick(100); await settle();
  assert.equal(f.calls.length, 1); assert.equal(f.calls[0].edge, 1600);
});

test('late responses cannot replace a newer recipe even when fetch ignores abort', async t => {
  const f = fixture(t), pending = [];
  t.mock.method(globalThis, 'fetch', (url, options) => new Promise(resolve => pending.push({ options, resolve })));
  f.preview.schedule(f.task, false); t.mock.timers.tick(40);
  f.task.recipe.exposure = 2; f.preview.schedule(f.task, false); t.mock.timers.tick(40);
  assert.ok(pending[0].options.signal.aborted);
  const response = () => ({ ok: true, status: 200, blob: async () => new Blob(['preview']) });
  pending[1].resolve(response()); await settle(); pending[0].resolve(response()); await settle();
  assert.deepEqual(f.shown, [['original', 'blob:1']]);
});

test('holding the original, switching tasks or releasing prevents late preview installation', async t => {
  const f = fixture(t), pending = [];
  t.mock.method(globalThis, 'fetch', () => new Promise(resolve => pending.push(resolve)));
  for (const action of [() => f.task.holding = true, () => f.switchTask({}), () => f.preview.release()]) {
    f.task.holding = false; f.switchTask(f.task);
    f.preview.schedule(f.task, false); t.mock.timers.tick(40);
    action(); pending.at(-1)({ ok: true, status: 200, blob: async () => new Blob() }); await settle();
  }
  assert.equal(f.shown.length, 0);
});

test('rate limits retry only the current request and release cancels the retry timer', async t => {
  const f = fixture(t);
  t.mock.method(globalThis, 'fetch', async () => ({ status: 429 }));
  f.preview.schedule(f.task, false); t.mock.timers.tick(40); await settle();
  f.preview.release(); t.mock.timers.tick(1000); await settle();
  assert.equal(f.task.previewRevision, 1);
  f.preview.schedule(f.task, false); t.mock.timers.tick(40); await settle();
  t.mock.timers.tick(500); t.mock.timers.tick(40); await settle();
  assert.equal(f.task.previewRevision, 3);
});

test('failed previews can be retried, and release revokes ready URLs', async t => {
  const f = fixture(t);
  t.mock.method(globalThis, 'fetch', async () => ({ ok: false, status: 400, json: async () => ({ detail: '无法读取' }) }));
  f.preview.schedule(f.task, false); t.mock.timers.tick(40); await settle();
  assert.equal(f.messages.at(-1), '无法读取'); assert.equal(f.preview.pendingEdge, null);
  t.mock.method(globalThis, 'fetch', async () => ({ ok: true, status: 200, blob: async () => new Blob() }));
  f.preview.schedule(f.task, false); t.mock.timers.tick(40); await settle();
  f.preview.release(); assert.deepEqual(f.revoked, ['blob:1']); assert.equal(f.preview.urls.size, 0);
});

test('job ownership indexes every run once and retains the first owner of duplicate IDs', () => {
  const tasks = Array.from({ length: 1000 }, (_, task) => ({ runs: Array.from({ length: 20 }, (_, run) => ({ id: `${task}:${run}` })) }));
  tasks.push({ runs: [{ id: '0:0' }] });
  const owners = jobOwners(tasks);
  assert.equal(owners.size, 20000); assert.equal(owners.get('0:0').task, tasks[0]);
  assert.equal(owners.get('999:19').run, tasks[999].runs[19]);
});

function maskFixture(t) {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const task = { id: 'mask-task', selected: 0, items: [{ assetId: 'one' }, { assetId: 'two' }],
    edit: { revision: 0, recipe: { adjustments: {}, masks: [{ id: 'mask', components: [] }] } } };
  let current = task, active = true, next = 0;
  const calls = [], images = [], revoked = [], shown = [], messages = [];
  t.mock.method(URL, 'createObjectURL', () => `blob:mask-${++next}`);
  t.mock.method(URL, 'revokeObjectURL', url => revoked.push(url));
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    calls.push({ ...JSON.parse(options.body), signal: options.signal });
    return { ok: true, status: 200, blob: async () => new Blob() };
  });
  const previousImage = Object.getOwnPropertyDescriptor(globalThis, 'Image');
  globalThis.Image = class { constructor() { images.push(this); } };
  t.after(() => previousImage ? Object.defineProperty(globalThis, 'Image', previousImage) : delete globalThis.Image);
  const preview = new MaskPreview({ current: () => current, active: () => active,
    display: image => shown.push(image), message: message => messages.push(message) });
  t.after(() => preview.release());
  return { task, preview, calls, images, revoked, shown, messages,
    switchTask: task => current = task, deactivate: () => active = false };
}

test('mask preview reuses decoding and snapshots only new recipe work', async t => {
  const f = maskFixture(t);
  f.preview.schedule(f.task, 'mask');
  f.task.edit.recipe.adjustments.exposure = 1;
  t.mock.timers.tick(260); await settle();
  assert.deepEqual(f.calls[0].recipe.adjustments, {}, 'scheduled recipe must be independent');
  f.images[0].onload();
  f.task.edit.recipe.adjustments = {};
  f.preview.schedule(f.task, 'mask');
  assert.equal(f.calls.length, 1); assert.equal(f.images.length, 1);
  assert.deepEqual(f.shown, [f.images[0], f.images[0]]);
  assert.deepEqual(f.revoked, ['blob:mask-1']);
});

test('mask release cancels decoding and invalidates late responses even after returning to the same key', async t => {
  const f = maskFixture(t), pending = [];
  t.mock.method(globalThis, 'fetch', (url, options) => new Promise(resolve => pending.push({ options, resolve })));
  f.preview.schedule(f.task, 'mask'); t.mock.timers.tick(260);
  f.preview.release(); f.preview.schedule(f.task, 'mask'); t.mock.timers.tick(260);
  const response = () => ({ ok: true, status: 200, blob: async () => new Blob() });
  pending[1].resolve(response()); await settle();
  pending[0].resolve(response()); await settle();
  assert.ok(pending[0].options.signal.aborted); assert.equal(f.images.length, 1);
  const lateLoad = f.images[0].onload;
  f.preview.release();
  assert.equal(f.images[0].src, ''); assert.equal(f.images[0].onload, null);
  lateLoad(); assert.equal(f.shown.length, 0);
});

test('mask selection changes, source changes and tool switches reject late image decoding', async t => {
  const f = maskFixture(t);
  for (const action of [() => f.task.selected = 1, () => f.switchTask({}), () => f.deactivate()]) {
    f.task.selected = 0; f.switchTask(f.task);
    f.preview.release(); f.preview.schedule(f.task, 'mask'); t.mock.timers.tick(260); await settle();
    action(); f.images.at(-1).onload();
  }
  assert.equal(f.shown.length, 0);
});

test('mask rate limits retain one retry and errors remain retryable', async t => {
  const f = maskFixture(t);
  let count = 0;
  t.mock.method(globalThis, 'fetch', async () => { count++; return { status: 429 }; });
  f.preview.schedule(f.task, 'mask'); t.mock.timers.tick(260); await settle();
  f.preview.schedule(f.task, 'mask'); t.mock.timers.tick(600); await settle();
  assert.equal(count, 2);
  f.preview.release(); t.mock.timers.tick(1200); await settle(); assert.equal(count, 2);
  t.mock.method(globalThis, 'fetch', async () => { count++; throw new Error('offline'); });
  for (let i = 0; i < 2; i++) {
    f.preview.schedule(f.task, 'mask'); t.mock.timers.tick(260); await settle();
  }
  assert.equal(count, 4); assert.equal(f.messages.length, 2);
});
