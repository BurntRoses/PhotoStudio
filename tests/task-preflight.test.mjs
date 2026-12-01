import test from 'node:test';
import assert from 'node:assert/strict';
import { TaskPreflight } from '../apps/studio-web/src/task-preflight.js';

const deferred = () => { let resolve, reject; const promise = new Promise((a, b) => { resolve = a; reject = b; }); return { promise, resolve, reject }; };
const tick = () => new Promise(resolve => setImmediate(resolve));
const task = () => ({ methodId: 'focus', items: [{ id: 'one', assetId: 'a' }, { id: 'two', assetId: 'b', included: false }], parameters: { radius: 2 } });
function fixture(endpoints) {
  const events = [];
  const sync = new TaskPreflight({ endpoints, settings: t => ({ parameters: t.parameters }),
    started: t => events.push(['started', t]), completed: t => events.push(['completed', t]), failed: (t, e) => events.push(['failed', t, e]) });
  return { sync, events };
}

test('120 identical checks share one all/included batch pair, one report and one completion', async () => {
  const first = deferred(), calls = [], checks = [];
  const { sync, events } = fixture({ assetBatch: async ids => { calls.push(ids); if (calls.length === 1) await first.promise; return { batch_id: ids.join(), count: ids.length }; },
    preflight: async (...args) => { checks.push(args); return { ready: true }; } });
  const t = task(), runs = Array.from({ length: 120 }, () => sync.sync(t));
  assert(runs.every(p => p === runs[0])); first.resolve(); await Promise.all(runs);
  assert.deepEqual(calls, [['a', 'b'], ['a']]); assert.equal(checks.length, 1);
  assert.deepEqual(events.map(e => e[0]), ['started', 'completed']); assert.equal(t.checking, false);
  await sync.sync(t); assert.equal(checks.length, 1);
});

test('parameter changes during batch creation reuse mutations and check only the latest snapshot', async () => {
  const gate = deferred(), batches = [], checks = [];
  const { sync } = fixture({ assetBatch: async ids => { batches.push(ids); await gate.promise; return { batch_id: ids.join() }; },
    preflight: async (id, method, parameters) => { checks.push([id, method, parameters]); return { ready: true }; } });
  const t = task(), promises = [];
  for (let i = 0; i < 20; i++) { t.parameters.radius = i; promises.push(sync.sync(t)); }
  gate.resolve(); await Promise.all(promises);
  assert.equal(batches.length, 2); assert.deepEqual(checks, [['a', 'focus', { radius: 19 }]]);
});

test('new checks abort stale reads and late replies cannot overwrite the current report', async () => {
  const reads = [];
  const { sync, events } = fixture({ assetBatch: async ids => ({ batch_id: ids.join() }),
    preflight: (id, method, params, options) => { const d = deferred(); reads.push({ ...d, method, params, signal: options.signal }); return d.promise; } });
  const t = task(), a = sync.sync(t); await tick();
  t.methodId = 'hdr_fusion'; t.parameters.radius = 9;
  const b = sync.sync(t); await tick();
  assert(reads[0].signal.aborted); assert.equal(reads[1].params.radius, 9);
  reads[1].resolve({ ready: true, owner: 'new' }); await b;
  reads[0].resolve({ ready: false, owner: 'old' }); await a;
  assert.equal(t.preflight.owner, 'new'); assert.equal(events.filter(e => e[0] === 'completed').length, 1);
});

test('source edits and independent tasks keep batches and reports isolated', async () => {
  const gates = [], batches = [];
  const { sync } = fixture({ assetBatch: ids => { const d = deferred(); gates.push(d); batches.push(ids); return d.promise; },
    preflight: async id => ({ ready: true, batch: id }) });
  const a = task(), b = task(); a.items[1].included = true; b.items = [];
  const old = sync.sync(a); a.items.reverse(); const latest = sync.sync(a), empty = sync.sync(b);
  gates[1].resolve({ batch_id: 'reversed' }); await latest;
  gates[0].resolve({ batch_id: 'old' }); await old; await empty;
  assert.deepEqual(batches, [['a', 'b'], ['b', 'a']]);
  assert.equal(a.batch.batch_id, 'reversed'); assert.equal(b.batch, null); assert.equal(b.checking, false);
});

test('batch and check failures can retry, and manual document invalidation discards late results', async () => {
  let count = 0, check = 0;
  const { sync, events } = fixture({ assetBatch: async ids => { if (++count === 1) throw new Error('batch failed'); return { batch_id: ids.join() }; },
    preflight: async () => { if (++check === 1) throw new Error('read failed'); return { ready: true }; } });
  const t = task(); await sync.sync(t); await sync.sync(t); await sync.sync(t);
  assert.equal(t.preflight.ready, true); assert.equal(events.filter(e => e[0] === 'failed').length, 2);
  const d = deferred(); sync.endpoints.preflight = () => d.promise; t.preflight = null;
  const pending = sync.sync(t); await tick(); t.checkToken = null; t.checking = false;
  d.resolve({ ready: false }); await pending; assert.equal(t.preflight, null);
});

test('returning to an old successful key after an interrupted check remains retryable', async () => {
  let fail = false, calls = 0;
  const { sync } = fixture({ assetBatch: async ids => ({ batch_id: ids.join() }), preflight: async () => {
    calls++; if (fail) throw new Error('offline'); return { ready: true };
  } });
  const t = task(); await sync.sync(t);
  t.preflight = null; fail = true; await sync.sync(t);
  assert.equal(t.preflightKey, null); fail = false; await sync.sync(t);
  assert.equal(calls, 3); assert.equal(t.preflight.ready, true);
});
