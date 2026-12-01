// Document operations are independent from the currently mounted UI.
export function applyAssetAnnotations(tasks, assets) {
  const byId = new Map();
  for (const asset of assets) if (!byId.has(asset.id)) byId.set(asset.id, asset);
  for (const task of tasks) for (const item of task.items) {
    const asset = byId.get(item.assetId);
    if (asset) for (const key of ['rating', 'flag', 'tags'])
      if (Object.hasOwn(asset, key)) item[key] = structuredClone(asset[key]);
  }
}

export class TaskDocuments {
  get current() {
    return this.tasks.find((t) => t.id === this.active);
  }
  create(name, source) {
    const task = source
      ? structuredClone(source)
      : {
          methodId: 'develop',
          drafts: {},
          items: [],
          selected: 0,
          zoom: 'fit',
          pan: { x: 0, y: 0 },
          compare: 50,
          view: 'original',
          log: [],
          runs: [],
          result: null,
        };
    Object.assign(task, {
      id: crypto.randomUUID(),
      name: name || `任务 ${++this.sequence}`,
      closed: false,
      busy: false,
      submitting: false,
      preflight: null,
      autoNamed: !name,
      explicitSaved: false,
    });
    if (source) { Object.assign(task, { runs: [], job: null, unread: false }); delete task.savedCheckpoint; delete task.savedAt; delete task.historyBusy; }
    this.tasks.push(task);
    this.active = task.id;
    return task;
  }
  remove(id) {
    this.close(id);
    this.tasks = this.tasks.filter(t => t.id !== id);
  }
  createForTool(source, methodId, name) {
    const task = this.create(name);
    task.methodId = methodId;
    const selected = Math.max(0, Math.min(source.selected || 0, source.items.length - 1));
    const items = methodId === 'develop' ? source.items.slice(selected, selected + 1) : source.items;
    task.items = structuredClone(items).map(item => ({ ...item, id: crypto.randomUUID(), ...(methodId === 'develop' ? { included: true } : {}) }));
    task.selected = methodId === 'develop' ? 0 : selected;
    task.sourceTaskId = source.id;
    return task;
  }
  close(id) {
    const task = this.tasks.find((t) => t.id === id);
    if (!task) return;
    task.closed = true;
    if (this.active === id)
      this.active = this.tasks.filter((t) => !t.closed).at(-1)?.id || 'library';
  }
  reopen(id) {
    const task = this.tasks.find((t) => t.id === id);
    if (task) {
      task.closed = false;
      this.active = id;
      task.unread = false;
    }
    return task;
  }
  reorder(id, before) {
    const index = this.tasks.findIndex((t) => t.id === id);
    const dest = this.tasks.findIndex((t) => t.id === before);
    if (index < 0 || dest < 0 || index === dest) return;
    const [task] = this.tasks.splice(index, 1);
    this.tasks.splice(
      this.tasks.findIndex((t) => t.id === before),
      0,
      task,
    );
  }
  snapshot(task, settings, batchId) {
    return structuredClone({
      taskId: task.id,
      taskName: task.name,
      method: task.methodId,
      toolMethod: task.methodId,
      settings,
      batch_id: batchId,
      items: task.items.filter((i) => i.included !== false),
    });
  }
}
