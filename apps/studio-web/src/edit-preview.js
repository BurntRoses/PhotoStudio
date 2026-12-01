// Own only the currently mounted photo/recipe and its two preview sizes.
export class EditPreview {
  constructor({ current, allowed, snapshot, display, message }) {
    Object.assign(this, { current, allowed, snapshot, display, message });
    this.generation = 0;
    this.urls = new Map();
  }

  cancel() {
    clearTimeout(this.timer);
    this.controller?.abort();
    this.controller = null;
    this.pendingEdge = null;
    this.generation++;
  }

  release() {
    this.cancel();
    for (const url of this.urls.values()) URL.revokeObjectURL(url);
    this.urls.clear();
    this.key = null;
  }

  schedule(task, fast) {
    if (this.current() !== task || !this.allowed(task)) { this.cancel(); return; }
    const assetId = task.items[task.selected]?.assetId;
    if (!assetId) { this.release(); return; }
    const recipe = this.snapshot(task);
    const key = JSON.stringify([task.id, assetId, recipe]);
    if (key !== this.key) { this.release(); this.key = key; }
    const edge = fast ? 640 : 1600;
    const readyEdge = this.urls.has(1600) ? 1600 : edge;
    if (this.urls.has(readyEdge)) {
      this.display(task, this.urls.get(readyEdge));
      this.message(readyEdge === 640 ? '预览 · 640 px' : '预览已更新 · 32 位浮点');
      return;
    }
    if (this.pendingEdge === edge || this.pendingEdge === 1600) return;
    this.cancel();
    const generation = this.generation;
    const revision = task.previewRevision = (task.previewRevision || 0) + 1;
    const valid = () => generation === this.generation && this.current() === task &&
      this.allowed(task) && task.items[task.selected]?.assetId === assetId;
    this.pendingEdge = edge;
    this.timer = setTimeout(async () => {
      const controller = this.controller = new AbortController();
      let retry = false;
      this.message(fast ? '更新预览…' : '细化预览…');
      try {
        const response = await fetch('/api/edit/preview', {
          method: 'POST', headers: { 'Content-Type': 'application/json' }, signal: controller.signal,
          body: JSON.stringify({ asset_id: assetId, recipe, edge, task_id: task.id, revision }),
        });
        if (response.status === 429) {
          if (valid()) {
            retry = true;
            this.timer = setTimeout(() => { this.pendingEdge = null; this.schedule(task, fast); }, 500);
          }
          return;
        }
        if (!response.ok) {
          const data = await response.json();
          throw new Error(typeof data.detail === 'string' ? data.detail : '预览暂不可用');
        }
        const blob = await response.blob();
        if (!valid()) return;
        const url = URL.createObjectURL(blob);
        this.urls.set(edge, url);
        this.display(task, url);
        this.message(fast ? '预览 · 640 px' : '预览已更新 · 32 位浮点');
      } catch (error) {
        if (error.name !== 'AbortError' && valid()) this.message(error.message);
      } finally {
        if (generation === this.generation) {
          this.controller = null;
          if (!retry) this.pendingEdge = null;
        }
      }
    }, fast ? 100 : 40);
  }
}
