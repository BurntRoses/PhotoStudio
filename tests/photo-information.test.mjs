import test from 'node:test';
import assert from 'node:assert/strict';
import { PhotoInformation } from '../apps/studio-web/src/photo-information.js';

const node = () => ({ dataset: {}, textContent: '', innerHTML: '' });
const task = (assetId = 'a') => ({ id: 'task', methodId: 'focus', selected: 0, items: [{ assetId }] });
const asset = { name: '<photo>.png', width: 960, height: 580, type: 'png', source_bit_depth: 8 };
const deferred = () => { let resolve, reject; const promise = new Promise((a, b) => { resolve = a; reject = b; }); return { promise, resolve, reject }; };

test('metadata reuse still refreshes tool and output precision without duplicate HTTP reads', async () => {
  let calls = 0;
  const root = node(), caption = node(), t = task();
  const info = new PhotoInformation({ root, caption, fetchAsset: async () => { calls++; return asset; } });
  await info.render(t); assert(root.innerHTML.includes('&lt;photo&gt;'));
  t.methodId = 'develop'; t.result = { data: { precision: { output_bit_depth: 16 } } };
  info.pause();
  await info.render(t); assert(caption.textContent.endsWith('处理 32 位浮点 · 输出 16 位'));
  assert.equal(calls, 1);
});

test('rapid selection aborts stale requests, shares the pending selection and never publishes late metadata', async () => {
  const reads = [], root = node(), caption = node();
  const info = new PhotoInformation({ root, caption, fetchAsset: (id, { signal }) => { const d = deferred(); reads.push({ ...d, id, signal }); return d.promise; } });
  const a = info.render(task()), same = info.render(task()); assert.equal(a, same);
  const b = info.render(task('b')); assert(reads[0].signal.aborted);
  reads[1].resolve({ ...asset, name: 'latest.png' }); await b;
  const markup = root.innerHTML; reads[0].resolve(asset); await a; assert.equal(root.innerHTML, markup);
  const c = info.render(task('c')); info.render(null); assert(reads[2].signal.aborted);
  reads[2].resolve(asset); await c; assert.equal(root.textContent, '选择照片查看信息'); assert.equal(caption.textContent, '—');
});

test('failed metadata reads can retry the same photo', async () => {
  let calls = 0;
  const root = node(), info = new PhotoInformation({ root, caption: node(), fetchAsset: async () => { if (++calls === 1) throw new Error('offline'); return asset; } });
  await info.render(task()); assert.equal(root.textContent, 'offline');
  await info.render(task()); assert.equal(calls, 2); assert(root.innerHTML.includes('<dl>'));
});
