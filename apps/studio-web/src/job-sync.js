// SSE is an invalidation signal; job details still come from the existing API.
// Keep notifications arriving during a read, and bound I/O after reconnects.
export class JobSync {
  constructor({ watchers, fetchJob, apply, concurrency = 6 }) {
    this.watchers = watchers;
    this.fetchJob = fetchJob;
    this.apply = apply;
    this.concurrency = concurrency;
    this.queued = new Set();
    this.results = [];
    this.lastFullPoll = 0;
  }

  refresh(ids) {
    if (ids === undefined) {
      this.lastFullPoll = Date.now();
      ids = this.watchers.keys();
    }
    for (const id of ids) if (this.watchers.has(id)) this.queued.add(id);
    if (!this.pending && this.queued.size) {
      this.pending = Promise.resolve().then(() => this.drain());
    }
    return this.pending || Promise.resolve();
  }

  async drain() {
    try {
      while (this.queued.size) {
        const ids = [...this.queued];
        this.queued.clear();
        let next = 0;
        await Promise.all(Array.from({ length: Math.min(this.concurrency, ids.length) }, async () => {
          while (next < ids.length) {
            const id = ids[next++], watcher = this.watchers.get(id);
            if (!watcher) continue;
            let result;
            try { result = { watcher, info: await this.fetchJob(id) }; }
            catch (error) { result = { watcher, error }; }
            // A late response must not update a removed/replaced task owner.
            if (this.watchers.get(id) === watcher) {
              this.results.push({ id, ...result });
              this.timer ??= setTimeout(() => this.flush(), 16);
            }
          }
        }));
        this.flush();
      }
    } finally { this.pending = null; }
  }

  flush() {
    clearTimeout(this.timer);
    this.timer = null;
    const results = this.results.splice(0).filter(({ id, watcher }) => this.watchers.get(id) === watcher);
    if (results.length) this.apply(results);
  }
}

export function eventJobIds(data) {
  try {
    const { items } = JSON.parse(data);
    if (Array.isArray(items) && items.every(item => typeof item?.id === 'string'))
      return items.map(item => item.id);
  } catch {}
  // Unrecognised notifications fall back to a full refresh.
}
