import { metadataRows } from './library-view.js';

// Retain only the selected asset's metadata. Switching photos cancels stale GETs;
// changing tools or output precision reuses metadata and refreshes the caption.
export class PhotoInformation {
  constructor({ root, caption, fetchAsset }) {
    Object.assign(this, { root, caption, fetchAsset });
  }

  render(task) {
    this.task = task;
    const item = task?.items[task.selected];
    this.root.dataset.key = item ? `${task.id}:${item.assetId}` : '';
    if (!item) {
      this.release();
      this.root.textContent = '选择照片查看信息';
      this.caption.textContent = '—';
      return;
    }
    if (this.assetId === item.assetId && this.asset) {
      this.updateCaption();
      return;
    }
    if (this.assetId === item.assetId && this.pending) return this.pending;
    this.release();
    this.task = task;
    this.assetId = item.assetId;
    const controller = this.controller = new AbortController();
    this.pending = this.fetchAsset(item.assetId, { signal: controller.signal }).then(asset => {
      if (this.controller !== controller) return;
      this.asset = asset;
      this.root.innerHTML = `<dl>${metadataRows(asset)}</dl>`;
      this.updateCaption();
    }).catch(error => {
      if (this.controller === controller) this.root.textContent = error.message;
    }).finally(() => {
      if (this.controller === controller) this.pending = null;
    });
    return this.pending;
  }

  updateCaption() {
    const asset = this.asset, task = this.task;
    const value =
      `${asset.width && asset.height ? `${asset.width} × ${asset.height}` : '—'} · ${asset.source_bit_depth ? asset.source_bit_depth + ' bit' : '—'} · ${asset.type.toUpperCase()}${task.methodId === 'develop' ? ' · 处理 32 位浮点' : ''}${task.result?.data?.precision?.output_bit_depth ? ' · 输出 ' + task.result.data.precision.output_bit_depth + ' 位' : ''}`;
    if (value !== this.captionValue) { this.caption.textContent = value; this.captionValue = value; }
  }

  pause() {
    this.controller?.abort();
    this.controller = this.pending = this.task = null;
  }

  release() {
    this.pause();
    this.asset = this.assetId = this.captionValue = null;
  }
}
