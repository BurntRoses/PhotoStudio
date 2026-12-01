import { editState } from './edit-state.js';

// Own one mounted mask preview, including its request and image decoding.
export class MaskPreview {
  constructor({ current, active, display, message }) {
    Object.assign(this, { current, active, display, message });
    this.generation = 0;
  }

  release() {
    clearTimeout(this.timer);
    this.controller?.abort();
    this.controller = null;
    this.generation++;
    if (this.image) {
      this.image.onload = this.image.onerror = null;
      this.image.src = '';
    }
    if (this.url) URL.revokeObjectURL(this.url);
    this.url = this.image = this.key = null;
    this.ready = false;
  }

  schedule(task, maskId) {
    const assetId = task.items[task.selected]?.assetId;
    if (this.current() !== task || !this.active() || !assetId) { this.release(); return; }
    const state = editState(task);
    const key = JSON.stringify([task.id, assetId, state.recipe, maskId]);
    if (key === this.key) {
      if (this.ready) this.display(this.image);
      return;
    }
    this.release();
    this.key = key;
    // Snapshot only new work; resize/view refreshes reuse the decoded image.
    const recipe = structuredClone(state.recipe), revision = state.revision;
    const generation = this.generation;
    const valid = () => this.generation === generation && this.current() === task &&
      this.active() && task.items[task.selected]?.assetId === assetId;
    const request = async () => {
      if (!valid()) return;
      const controller = this.controller = new AbortController();
      try {
        const response = await fetch('/api/edit/preview', {
          method: 'POST', headers: { 'Content-Type': 'application/json' }, signal: controller.signal,
          body: JSON.stringify({ asset_id: assetId, recipe, edge: 800, task_id: task.id, revision, mask_id: maskId }),
        });
        if (!valid()) return;
        if (response.status === 429) { this.timer = setTimeout(request, 600); return; }
        if (!response.ok) { this.key = null; return; }
        const blob = await response.blob();
        if (!valid()) return;
        const url = this.url = URL.createObjectURL(blob), image = this.image = new Image();
        const decoded = success => {
          URL.revokeObjectURL(url);
          image.onload = image.onerror = null;
          if (!valid()) return;
          this.url = null;
          this.ready = success;
          if (success) this.display(image);
          else this.key = null;
        };
        image.onload = () => decoded(true);
        image.onerror = () => decoded(false);
        image.src = url;
      } catch (error) {
        if (valid()) {
          this.key = null;
          if (error.name !== 'AbortError') this.message('选区预览暂不可用');
        }
      } finally {
        if (valid()) this.controller = null;
      }
    };
    this.timer = setTimeout(request, 260);
  }
}
