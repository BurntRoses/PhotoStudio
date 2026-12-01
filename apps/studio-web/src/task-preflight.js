// Async preparation belongs to the task, independent of the mounted controls.
// Keep one pending check and one batch request per task; neither is serialized.
export class TaskPreflight {
  constructor({ endpoints, settings, started, completed, failed }) {
    Object.assign(this, { endpoints, settings, started, completed, failed });
    this.pending = new WeakMap();
    this.batches = new WeakMap();
  }

  sync(task) {
    const items = task.items.map(item => ({ id: item.id, assetId: item.assetId, included: item.included !== false }));
    const batchKey = items.map(item => `${item.id}:${item.assetId}:${item.included}`).join('|');
    const methodId = task.methodId, parameters = structuredClone(this.settings(task).parameters);
    const key = methodId + ':' + batchKey + ':' + JSON.stringify(parameters);
    const previous = this.pending.get(task);
    if (previous?.key === key && task.checkToken === previous.token) return previous.promise;
    previous?.controller.abort();
    if (task.preflightKey === key && task.preflight && !task.checking) return Promise.resolve();

    const entry = { key, token: {}, controller: new AbortController() };
    this.pending.set(task, entry);
    task.checkToken = entry.token;
    task.checking = true;
    task.preflight = null;
    this.started(task);
    const active = () => this.pending.get(task) === entry && task.checkToken === entry.token && task.methodId === methodId;
    entry.promise = (async () => {
      try {
        if (task.batchKey !== batchKey) {
          const batch = await this.prepareBatch(task, batchKey, items);
          if (!active()) return;
          Object.assign(task, batch, { batchKey });
          this.batches.delete(task);
        }
        const report = task.runBatch
          ? await this.endpoints.preflight(task.runBatch.batch_id, methodId, parameters, { signal: entry.controller.signal })
          : null;
        if (!active()) return;
        Object.assign(task, { preflight: report, preflightKey: key, checking: false });
        this.completed(task);
      } catch (error) {
        if (!active()) return;
        task.checking = false;
        task.preflightKey = null;
        task.preflight = { ready: false, errors: [error.message] };
        this.failed(task, error);
      } finally {
        if (this.pending.get(task) === entry) this.pending.delete(task);
      }
    })();
    return entry.promise;
  }

  prepareBatch(task, key, items) {
    const previous = this.batches.get(task);
    if (previous?.key === key) return previous.promise;
    const entry = { key };
    entry.promise = (async () => {
      const all = items.map(item => item.assetId);
      const included = items.filter(item => item.included).map(item => item.assetId);
      const batch = all.length ? await this.endpoints.assetBatch(all) : null;
      const runBatch = included.length
        ? included.length === all.length ? batch : await this.endpoints.assetBatch(included)
        : null;
      return { batch, runBatch };
    })().catch(error => {
      if (this.batches.get(task) === entry) this.batches.delete(task);
      throw error;
    });
    this.batches.set(task, entry);
    return entry.promise;
  }
}
