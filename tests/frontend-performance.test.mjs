import { test } from 'node:test';
import assert from 'node:assert/strict';
import { histogramData, ImageHistogram } from '../apps/studio-web/src/histogram.js';
import { applyAssetAnnotations } from '../apps/studio-web/src/tasks.js';
import { sequenceEntries } from '../apps/studio-web/src/sequence-strip.js';
import { request, endpoints } from '../apps/studio-web/src/api.js';

test('histogram conserves every opaque pixel in every channel across all byte values', () => {
  const pixels = new Uint8ClampedArray(256 * 8);
  for (let i = 0; i < 256; i++) pixels.set([i, 255 - i, i, 255, 0, 255, 0, 0], i * 8);
  const data = histogramData(pixels);
  assert.equal(data.count, 256); assert.equal(data.shadows, 2); assert.equal(data.highlights, 2);
  for (const bins of data.bins) assert.equal(bins.reduce((a, b) => a + b), 256);
  for (const bins of data.bins.slice(0, 3)) assert.ok(bins.every(value => value === 1));
});

test('image histogram reuses samples but refreshes changed sources, dimensions and same-URL loads', () => {
  let draws = 0, clears = 0, canvases = 0;
  const context = { clearRect() { clears++; }, drawImage() { draws++; },
    getImageData: () => ({ data: new Uint8ClampedArray([0, 128, 255, 255]) }) };
  const canvas = { getContext: () => context };
  const cache = new ImageHistogram(() => { canvases++; return canvas; });
  const image = { src: 'one', naturalWidth: 6000, naturalHeight: 4000 };
  const first = cache.read(image);
  assert.equal(cache.read(image), first); assert.equal(draws, 1);
  image.src = 'two'; assert.notEqual(cache.read(image), first); assert.equal(draws, 2);
  image.naturalWidth = 1000; cache.read(image); assert.equal(draws, 3);
  cache.invalidate(image); cache.read(image); assert.equal(draws, 4);
  assert.equal(canvases, 1); assert.equal(clears, draws);
  assert.ok(canvas.width <= 256 && canvas.height <= 160);
});

test('filtered sequence retains original indices and annotations update every shared asset independently', () => {
  const items = Array.from({ length: 600 }, (_, i) => ({ id: `item-${i}`, assetId: `asset-${i % 2}`,
    name: `${i}.png`, rating: i % 2 ? 5 : 0, tags: [] }));
  const task = { items, sequenceFilter: 'rated' };
  const entries = sequenceEntries(task);
  assert.equal(entries.length, 300);
  assert.equal(entries[299].index, 599); assert.equal(entries[299].item, items[599]);
  const other = { items: [structuredClone(items[0])] };
  const asset = { id: 'asset-0', tags: ['精选'], flag: 'pick' };
  applyAssetAnnotations([task, other], [asset]);
  assert.equal(other.items[0].flag, 'pick'); assert.equal(items[0].rating, 0);
  other.items[0].tags.push('私人'); asset.tags.push('新标签');
  assert.deepEqual(items[0].tags, ['精选']); assert.deepEqual(items[2].tags, ['精选']);
});

test('cancelled reads retain AbortError and list endpoints pass signals to fetch', async t => {
  const controller = new AbortController(), error = new DOMException('Cancelled', 'AbortError');
  const calls = [];
  t.mock.method(globalThis, 'fetch', async (path, options) => { calls.push([path, options]); throw error; });
  await assert.rejects(endpoints.assets({ q: 'test' }, { signal: controller.signal }), value => value === error);
  await assert.rejects(endpoints.collections({ signal: controller.signal }), value => value === error);
  assert.ok(calls.every(([, options]) => options.signal === controller.signal));
  t.mock.method(globalThis, 'fetch', async () => { throw new TypeError('offline'); });
  await assert.rejects(request('/api/assets'), /无法连接本地引擎/);
});
