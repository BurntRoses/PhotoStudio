import { test } from 'node:test';
import assert from 'node:assert/strict';
import { Workspace } from '../apps/studio-web/src/workspace.js';
import { TaskRunController } from '../apps/studio-web/src/task-run-controller.js';
import { JobsPanel } from '../apps/studio-web/src/jobs-panel.js';

const deferred = () => {
  let resolve, reject;
  const promise = new Promise((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
};
function fixture(overrides = {}) {
  const workspace = new Workspace(), watchers = new Map(), calls = [];
  const api = { history: async () => ({ items: [], total: 0 }), ...overrides };
  const view = Object.fromEntries(['releaseCanvas', 'renderTask', 'renderTabs', 'renderRunBar', 'persist',
    'hydrateRunLog', 'log', 'toast', 'clearStagePreview', 'selectSettings', 'pollJobs', 'taskRemoved']
    .map(name => [name, (...args) => calls.push([name, ...args])]));
  let controller;
  Object.assign(view, { mounted: () => workspace.active, activate(id) { controller.navigated(); workspace.active = id; calls.push(['activate', id]); } });
  const storage = new Map();
  controller = new TaskRunController({ workspace, catalog: [{ id: 'clahe' }, { id: 'focus' }], schema: {}, api, watchers, view,
    save: async () => calls.push(['save']), storage: { read: key => storage.get(key), write: (key, value) => storage.set(key, value) } });
  controller.panel = { renderHistory: (...args) => calls.push(['history', ...args]),
    renderSavedTasks: () => calls.push(['saved']), historyError: message => calls.push(['error', message]) };
  return { controller, workspace, watchers, calls, api, view, storage };
}
const info = (id = 'run') => ({ id, method: 'clahe', status: 'finished', task_name: 'Saved',
  run_number: 3, settings: { max_edge: 800 }, batch_id: 'batch', name: 'Local contrast', result: { outputs: [] } });
const batch = { asset_ids: ['photo'], names: ['photo.png'] };

test('a synchronous burst shares one history read and one result render', async () => {
  let reads = 0;
  const { controller, calls } = fixture({ history: async () => { reads++; return { items: [info()], total: 1 }; } });
  await Promise.all(Array.from({ length: 12 }, () => controller.refreshHistory()));
  assert.equal(reads, 1); assert.equal(calls.filter(([kind]) => kind === 'history').length, 1);
  assert.equal(controller.hasRecord('run'), true);
});

test('completion during a history read requests one successor and skips the stale render', async () => {
  const first = deferred(); let reads = 0;
  const { controller, calls } = fixture({ history: () => ++reads === 1 ? first.promise : Promise.resolve({ items: [info('new')], total: 1 }) });
  const pending = controller.refreshHistory(); await Promise.resolve();
  controller.refreshHistory(); controller.refreshHistory(); first.resolve({ items: [info('old')], total: 1 });
  await pending;
  assert.equal(reads, 2); assert.equal(controller.hasRecord('new'), true); assert.equal(controller.hasRecord('old'), false);
  assert.equal(calls.filter(([kind]) => kind === 'history').length, 1);
});

test('refresh in the reader-finalizer gap chains its successor for all waiting callers', async () => {
  const next = deferred(); let reads = 0, overlap, finished = false;
  const { controller } = fixture({ history: () => {
    if (++reads > 1) return next.promise;
    queueMicrotask(() => queueMicrotask(() => { overlap = controller.refreshHistory(); }));
    return Promise.resolve({ items: [info('old')], total: 1 });
  } });
  const initial = controller.refreshHistory().then(() => { finished = true; });
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(reads, 2); assert.equal(finished, false);
  next.resolve({ items: [info('new')], total: 1 });
  await Promise.all([initial, overlap]);
  assert.equal(controller.hasRecord('new'), true); assert.equal(controller.hasRecord('old'), false);
  assert.equal(controller.historyPending, null);
});

test('history failures keep records and permit a later successful refresh', async () => {
  const { controller, calls, api } = fixture({ history: async () => { throw new Error('offline'); } });
  controller.history = [info()]; controller.total = 1;
  await controller.refreshHistory(); assert.equal(controller.hasRecord('run'), true);
  assert.deepEqual(calls.at(-1), ['error', 'offline']);
  api.history = async () => ({ items: [], total: 0 }); await controller.refreshHistory();
  assert.equal(controller.history.length, 0); assert.equal(calls.at(-1)[0], 'history');
});

test('double restoration shares a request while newer navigation keeps foreground ownership', async () => {
  const pendingJob = deferred(); let reads = 0;
  const { controller, workspace, calls } = fixture({ job: () => { reads++; return pendingJob.promise; }, batch: async () => batch });
  const first = controller.restore('run'), second = controller.restore('run');
  assert.equal(first, second); controller.navigated(); workspace.active = 'jobs';
  pendingJob.resolve(info()); await first;
  assert.equal(reads, 1); assert.equal(workspace.tasks.length, 1); assert.equal(workspace.active, 'jobs');
  assert.equal(calls.some(([kind]) => kind === 'activate'), false);
  assert.equal(workspace.tasks[0].runs[0].number, 3);
});

test('failed restoration creates no document and deletion invalidates a pending restore', async () => {
  const first = fixture({ job: async () => info(), batch: async () => { throw new Error('missing batch'); } });
  await first.controller.restore('run'); assert.equal(first.workspace.tasks.length, 0);
  const pendingBatch = deferred();
  const { controller, workspace } = fixture({ job: async () => info(), batch: () => pendingBatch.promise, deleteJob: async () => ({ deleted: 'run' }) });
  const pending = controller.restore('run'); await Promise.resolve();
  await controller.deleteRun('run'); pendingBatch.resolve(batch); await pending;
  assert.equal(workspace.tasks.length, 0);
});

test('rapid retry preserves task context, numbering, snapshot and queue ownership', async () => {
  const request = deferred(); let retries = 0, payload;
  const { controller, workspace, watchers } = fixture({ retry: (id, context) => { retries++; payload = context; return request.promise; } });
  const task = workspace.create('Renamed'); task.runs = [{ id: 'old', number: 4, status: 'finished', snapshot: { method: 'clahe', items: [] } }];
  const pending = controller.retry('old'); controller.retry('old');
  request.resolve({ job_id: 'new' }); await pending;
  assert.equal(retries, 1); assert.deepEqual(payload, { client_task_id: task.id, task_name: 'Renamed', run_number: 5 });
  assert.equal(task.runs.at(-1).number, 5); assert.equal(task.processRunId, 'new');
  assert.equal(watchers.get('new').t, task);
  assert.notEqual(task.runs[0].snapshot, task.runs[1].snapshot);
});

test('geometry retries remain preparation state and saved-task failure rolls back', async () => {
  const { controller, workspace } = fixture({ retry: async () => ({ job_id: 'new-review' }) });
  const task = workspace.create('Geometry'); task.preparationReview = { jobId: 'old-review', busy: false, pending: false };
  await controller.retry('old-review'); assert.equal(task.runs.length, 0); assert.equal(task.preparationReview.jobId, 'new-review');
  await controller.deleteSaved(task.id); assert.equal(workspace.tasks.length, 1);
  task.preparationReview.busy = false; task.preparationReview.pending = false;
  controller.save = async () => { throw new Error('storage full'); };
  workspace.active = 'jobs'; await controller.deleteSaved(task.id);
  assert.equal(workspace.tasks[0], task); assert.equal(task.closed, false); assert.equal(workspace.active, 'jobs');
});

test('record deletion clears owned state once and saved deletion clears automatic restoration only', async () => {
  let deletes = 0;
  const { controller, workspace, storage, watchers } = fixture({ deleteJob: async () => { deletes++; } });
  const task = workspace.create('A'); task.runs = [{ id: 'run', status: 'finished' }]; task.result = { runId: 'run' };
  watchers.set('run', {}); const deleted = controller.deleteRun('run'); controller.deleteRun('run'); await deleted;
  assert.equal(deletes, 1); assert.equal(task.result, null); assert.equal(task.runs.length, 0); assert.equal(watchers.has('run'), false);
  task.runs = [{ id: 'kept-on-server', status: 'finished' }]; storage.set('photostudio.lastJob.legacy', 'kept-on-server');
  workspace.active = 'jobs'; await controller.deleteSaved(task.id);
  assert.equal(workspace.tasks.length, 0); assert.equal(deletes, 1); assert.equal(storage.get('photostudio.lastJob.legacy'), '');
});

test('unchanged saved rows are reconciled once and hidden saved views do no row work', () => {
  const previous = globalThis.document;
  const task = { id: 'saved', name: 'A', methodId: 'clahe', items: [], runs: [], explicitSaved: true, closed: false };
  const elements = new Map(['.saved-task-open', 'b', 'small', 'span', 'time', '.job-menu-trigger']
    .map(selector => [selector, { dataset: {}, textContent: '' }]));
  const row = { dataset: { savedId: task.id }, querySelector: selector => elements.get(selector) };
  let rowReads = 0;
  const root = { get children() { rowReads++; return [row]; }, querySelector: () => null };
  const page = { dataset: { view: 'drafts' } }, search = { value: '' };
  globalThis.document = { getElementById: id => ({ 'saved-tasks': root, 'jobs-page': page, 'job-search': search })[id] };
  try {
    const panel = { workspace: { tasks: [task] }, methods: new Map([['clahe', 'Contrast']]) };
    for (let i = 0; i < 4; i++) JobsPanel.prototype.renderSavedTasks.call(panel);
    assert.equal(rowReads, 2); // one traversal plus its position check
    assert.equal(elements.get('b').textContent, 'A');
    task.name = 'Renamed'; JobsPanel.prototype.renderSavedTasks.call(panel);
    assert.equal(rowReads, 4); assert.equal(elements.get('b').textContent, 'Renamed');
    page.dataset.view = 'runs'; task.name = 'Later';
    JobsPanel.prototype.renderSavedTasks.call(panel); assert.equal(rowReads, 4);
    page.dataset.view = 'drafts'; JobsPanel.prototype.renderSavedTasks.call(panel);
    assert.equal(rowReads, 6); assert.equal(elements.get('b').textContent, 'Later');
  } finally { if (previous === undefined) delete globalThis.document; else globalThis.document = previous; }
});
