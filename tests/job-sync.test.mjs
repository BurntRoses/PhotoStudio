import { test } from 'node:test';
import assert from 'node:assert/strict';
import { JobSync, eventJobIds } from '../apps/studio-web/src/job-sync.js';
import { subscribeJobs } from '../apps/studio-web/src/feedback.js';

const deferred = () => {
  let resolve, reject;
  const promise = new Promise((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
};
const settle = () => new Promise(resolve => setImmediate(resolve));
const owners = (...ids) => new Map(ids.map(id => [id, { id }]));

test('coalesces notifications and ignores jobs owned by another workspace', async () => {
  const calls = [], batches = [];
  const sync = new JobSync({ watchers: owners('a', 'b'),
    fetchJob: async id => { calls.push(id); return { id, status: 'running' }; },
    apply: batch => batches.push(batch) });
  const first = sync.refresh(['a', 'unrelated', 'a']);
  assert.equal(sync.refresh(['a', 'b']), first);
  await first;
  assert.deepEqual(calls, ['a', 'b']);
  assert.equal(batches.length, 1);
  assert.deepEqual(batches[0].map(result => result.info.id), ['a', 'b']);
  assert.equal(sync.queued.size, 0); assert.equal(sync.results.length, 0);
  assert.equal(sync.pending, null); assert.equal(sync.timer, null);
});

test('keeps a newer notification received while reading the same job', async () => {
  const first = deferred(), calls = [], versions = [];
  const sync = new JobSync({ watchers: owners('a'), fetchJob: id => {
    calls.push(id); return calls.length === 1 ? first.promise : Promise.resolve({ revision: 2 });
  }, apply: batch => versions.push(...batch.map(result => result.info.revision)) });
  const work = sync.refresh(['a']); await settle();
  assert.equal(sync.refresh(['a', 'a']), work);
  first.resolve({ revision: 1 }); await work;
  assert.deepEqual(calls, ['a', 'a']); assert.deepEqual(versions, [1, 2]);
});

test('reconnects with at most six requests and delivers progress before a slow read finishes', async t => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const slow = deferred(), count = 120, updates = [];
  let active = 0, peak = 0;
  const sync = new JobSync({ watchers: owners(...Array.from({ length: count }, (_, i) => `${i}`)),
    fetchJob: async id => {
      peak = Math.max(peak, ++active);
      if (id === '0') await slow.promise;
      else await Promise.resolve();
      active--; return { id };
    }, apply: batch => updates.push(...batch.map(result => result.info.id)) });
  const work = sync.refresh();
  t.after(() => slow.resolve());
  await settle(); t.mock.timers.tick(16);
  assert.equal(peak, 6); assert.equal(updates.length, count - 1);
  slow.resolve(); await work;
  assert.equal(updates.length, count); assert.equal(active, 0);
});

test('a failed read does not discard other updates and a later refresh recovers', async () => {
  const error = new Error('offline'), batches = [];
  let offline = true;
  const sync = new JobSync({ watchers: owners('a', 'b'), fetchJob: async id => {
    if (id === 'a' && offline) throw error;
    return { id, status: 'finished' };
  }, apply: batch => batches.push(batch) });
  await sync.refresh();
  assert.equal(batches[0][0].error, error);
  assert.equal(batches[0][1].info.id, 'b');
  offline = false; await sync.refresh(['a']);
  assert.equal(batches[1][0].info.status, 'finished');
});

test('drops removed and replaced owners, including notifications queued before completion', async () => {
  const pending = deferred(), watchers = owners('a'), batches = [];
  const sync = new JobSync({ watchers, fetchJob: () => pending.promise, apply: batch => batches.push(batch) });
  const work = sync.refresh(); await settle();
  watchers.set('a', { id: 'replacement' });
  pending.resolve({ status: 'finished' }); await work;
  assert.equal(batches.length, 0);
  watchers.delete('a'); await sync.refresh(['a']);
  assert.equal(batches.length, 0);

  watchers.set('a', { id: 'new' });
  sync.apply = batch => { batches.push(batch); watchers.delete('a'); sync.refresh(['a']); };
  await sync.refresh();
  assert.equal(batches.length, 1);
});

test('targeted traffic does not postpone the independent full recovery poll', async t => {
  let now = 100;
  t.mock.method(Date, 'now', () => now);
  const sync = new JobSync({ watchers: owners('a'), fetchJob: async () => ({}), apply() {} });
  await sync.refresh(); assert.equal(sync.lastFullPoll, 100);
  now = 200; await sync.refresh(['a']); assert.equal(sync.lastFullPoll, 100);
  now = 300; await sync.refresh(); assert.equal(sync.lastFullPoll, 300);
});

test('reads valid incremental events and falls back on malformed payloads', () => {
  assert.deepEqual(eventJobIds('{"items":[{"id":"a","revision":2},{"id":"b"}]}'), ['a', 'b']);
  assert.deepEqual(eventJobIds('{"items":[]}'), []);
  for (const data of ['broken', 'null', '{}', '{"items":[null]}', '{"items":[{"id":2}]}'])
    assert.equal(eventJobIds(data), undefined);
});

test('SSE supplies changed IDs, reconnects with a full read, and closes on page exit', t => {
  const handlers = new Map(), pageHandlers = new Map(), calls = [];
  let closed = false;
  class EventSource {
    addEventListener(name, callback) { handlers.set(name, callback); }
    close() { closed = true; }
  }
  const mocks = { window: { EventSource }, EventSource,
    addEventListener: (name, callback) => pageHandlers.set(name, callback) };
  for (const [key, value] of Object.entries(mocks)) {
    const previous = Object.getOwnPropertyDescriptor(globalThis, key);
    Object.defineProperty(globalThis, key, { value, configurable: true });
    t.after(() => previous ? Object.defineProperty(globalThis, key, previous) : delete globalThis[key]);
  }
  const live = subscribeJobs(ids => calls.push(ids));
  assert.equal(live(), false);
  handlers.get('connected')(); assert.equal(live(), true);
  handlers.get('jobs')({ data: '{"items":[{"id":"a"}]}' });
  handlers.get('jobs')({ data: 'invalid' });
  assert.deepEqual(calls, [undefined, ['a'], undefined]);
  pageHandlers.get('pagehide')(); assert(closed);
});
