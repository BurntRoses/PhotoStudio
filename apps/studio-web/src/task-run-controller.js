import { ACTIVE } from './job-state.js';
import { freshSettings } from './workspace.js';
import { preparationKey } from './preparation.js';
import { workflowKey, defaultStage } from './workflow-model.js';
import { runTool, switchTaskTool } from './tool-state.js';
import { exampleResultView } from './example-state.js';
import { forgetRun, taskHasActiveRun } from './task-records.js';

// Task-center commands own their requests and document mutations. The view
// adapter connects the existing workbench without owning DOM or navigation.
export class TaskRunController {
  constructor({ workspace, catalog, schema, api, watchers, view, save, storage }) {
    Object.assign(this, { workspace, catalog, schema, api, watchers, view, save, storage });
    this.history = []; this.total = 0;
    this.navigationRevision = 0; this.restoreIntent = 0; this.historyRevision = 0;
    this.restoring = new Map(); this.retrying = new Set();
    this.deletingRuns = new Set(); this.deletingTasks = new Set();
    this.actions = { deleteRun: id => this.deleteRun(id), deleteSaved: id => this.deleteSaved(id),
      openFolder: id => this.openFolder(id) };
  }

  navigated() { this.navigationRevision++; }
  settings(task) {
    return task.drafts[task.methodId] ??= freshSettings(this.catalog.find(method => method.id === task.methodId), this.schema[task.methodId]);
  }
  preparationKey(task) { return preparationKey(task, this.settings(task)); }
  hasRecord(id) { return this.history.some(item => item.id === id); }
  renderHistory() { this.panel?.renderHistory(this.history, this.total); }
  renderSavedTasks() { this.panel?.renderSavedTasks(); }
  enter() { this.renderHistory(); return this.refreshHistory(); }

  restore(id) {
    if (this.restoring.has(id)) return this.restoring.get(id).promise;
    const intent = ++this.restoreIntent, navigation = this.navigationRevision;
    const entry = { cancelled: false };
    entry.promise = this.restoreRecord(id,
      () => this.navigationRevision === navigation && this.restoreIntent === intent,
      () => !entry.cancelled).finally(() => this.restoring.delete(id));
    this.restoring.set(id, entry);
    return entry.promise;
  }

  async restoreRecord(id, shouldActivate, valid) {
    const { workspace, api, view } = this;
    try {
      for (const task of workspace.tasks) {
        if (task.preparationReview?.jobId === id) {
          workspace.reopen(task.id);
          const review = task.preparationReview;
          task.workflowStage = review.state?.stage === 'awaiting_registration_confirmation' ? 'align' : review.state ? 'crop' : 'align';
          view.activate(task.id);
          return task;
        }
        const run = task.runs.find(run => run.id === id);
        if (!run) continue;
        const tool = runTool(run, task.methodId);
        if (tool !== task.methodId) {
          if (workspace.current === task) view.releaseCanvas();
          switchTaskTool(task, tool);
        }
        if (run.info?.result) {
          task.result = { data: run.info.result, runId: id, snapshot: run.snapshot, name: run.info.name };
          task.view = exampleResultView(run, run.info.result);
        }
        task.processRunId = run.id; task.workflowStage = 'process';
        view.hydrateRunLog(task, run);
        workspace.reopen(task.id);
        if (view.mounted() === task.id) { view.renderTask(); view.persist(); }
        else view.activate(task.id);
        return task;
      }
      const info = await api.job(id);
      let origin = info;
      const sources = new Set([id]);
      while (origin.settings?.source_job) {
        if (sources.has(origin.settings.source_job)) throw new Error('运行来源记录循环');
        sources.add(origin.settings.source_job); origin = await api.job(origin.settings.source_job);
      }
      const isPreparation = origin.method === 'review_registration';
      const tool = isPreparation ? origin.settings.method : origin.method === 'registration' ? 'average' : origin.method;
      if (!this.catalog.some(method => method.id === tool)) throw new Error('此运行记录没有可恢复的处理工具');
      const [batch, review] = await Promise.all([
        api.batch(origin.batch_id),
        isPreparation && info.status === 'finished' ? api.review(id) : Promise.resolve(null),
      ]);
      if (!valid()) return;
      const previousActive = workspace.active, foreground = shouldActivate();
      const task = workspace.create(info.task_name || info.name);
      task.methodId = tool;
      task.drafts[tool] = { ...freshSettings(this.catalog.find(method => method.id === tool), this.schema[tool]), ...origin.settings };
      task.items = batch.asset_ids.map((assetId, index) => ({ id: crypto.randomUUID(), assetId, name: batch.names[index], included: true }));
      const run = { id, status: info.status, number: info.run_number || 1, info,
        snapshot: { taskId: task.id, taskName: task.name, method: info.method, toolMethod: tool,
          settings: task.drafts[tool], batch_id: origin.batch_id,
          workflowConfirmation: !!info.settings?.source_job && info.method !== 'resolution_infer',
          items: structuredClone(task.items) } };
      if (isPreparation) {
        task.prepOptions = { algorithm: origin.settings.algorithm, reference_index: origin.settings.reference_index ?? null };
        task.preparationReview = { jobId: id, key: this.preparationKey(task), pending: ACTIVE.has(info.status), busy: ACTIVE.has(info.status), state: review,
          ...(['failed', 'cancelled', 'interrupted'].includes(info.status) ? { error: info.error || '准备已取消，可重新准备' } : {}) };
      } else task.runs.push(run);
      if (info.result && !isPreparation) {
        run.snapshot.workflowKey = workflowKey(task, this.settings(task));
        task.result = { data: info.result, runId: id, snapshot: run.snapshot, name: info.name };
        task.view = 'result';
        if (info.method === 'registration') task.preparedBatch = info.result.prepared_batch_id;
      }
      if (ACTIVE.has(run.status) && !isPreparation) this.watchers.set(id, { t: task, run });
      task.workflowStage = info.result && !isPreparation ? 'process' : defaultStage(task);
      if (!isPreparation) { task.processRunId = id; if (!ACTIVE.has(run.status)) task.workflowStage = 'process'; }
      view.hydrateRunLog(task, run);
      if (foreground) { view.activate(task.id); view.selectSettings(); }
      else { workspace.active = previousActive; view.renderTabs(); }
      return task;
    } catch (error) { view.toast(`无法恢复任务：${error.message}`); }
  }

  async retry(id) {
    if (this.retrying.has(id)) return;
    this.retrying.add(id);
    const { workspace, api, view } = this;
    try {
      let task = workspace.tasks.find(task => task.runs.some(run => run.id === id) || task.preparationReview?.jobId === id);
      if (!task) task = await this.restore(id);
      if (!task) return;
      const source = task.runs.find(run => run.id === id), number = (task.runs.at(-1)?.number || 0) + 1;
      const job = await api.retry(id, { client_task_id: task.id, task_name: task.name, run_number: number });
      if (!source && task.preparationReview?.jobId === id) {
        task.preparationReview = { jobId: job.job_id, key: this.preparationKey(task), pending: true, busy: true, state: null };
        task.workflowStage = 'align';
        if (workspace.current === task) view.renderTask();
        view.renderTabs(); this.refreshHistory();
        return;
      }
      const run = { id: job.job_id, status: 'queued', number, snapshot: structuredClone(source.snapshot) };
      task.runs.push(run); task.processRunId = run.id; task.workflowStage = 'process'; view.clearStagePreview();
      this.watchers.set(run.id, { t: task, run });
      this.storage.write(`photostudio.lastJob.${workspace.serverId || 'legacy'}`, run.id);
      view.log(task, `#${run.number} 按原始快照重试`);
      view.renderTabs(); this.refreshHistory(); view.pollJobs();
      if (workspace.current === task) view.renderRunBar();
    } catch (error) { view.toast(error.message); }
    finally { this.retrying.delete(id); }
  }

  refreshHistory() {
    this.historyRevision++;
    // Synchronous callers share the first read. Invalidations arriving during
    // that read request one successor, so newer completion/deletion wins.
    this.historyPending ??= Promise.resolve().then(() => this.readHistory())
      .finally(() => {
        this.historyPending = null;
        // An invalidation can arrive after the reader returns but before this
        // finalizer runs. Chain its successor so existing callers await it too.
        if (this.historyReadRevision !== this.historyRevision) return this.refreshHistory();
      });
    return this.historyPending;
  }

  async readHistory() {
    let revision;
    do {
      revision = this.historyRevision;
      try {
        const data = await this.api.history();
        if (revision !== this.historyRevision) continue;
        this.history = data.items; this.total = data.total;
        this.renderHistory();
      } catch (error) {
        if (revision === this.historyRevision) this.panel?.historyError(error.message);
      }
    } while (revision !== this.historyRevision);
    this.historyReadRevision = revision;
  }

  async deleteRun(id) {
    if (this.deletingRuns.has(id)) return;
    this.deletingRuns.add(id);
    try {
      await this.api.deleteJob(id);
      const restoring = this.restoring.get(id); if (restoring) restoring.cancelled = true;
      this.historyRevision++;
      this.watchers.delete(id); forgetRun(this.workspace.tasks, id);
      this.history = this.history.filter(run => run.id !== id); this.total = Math.max(this.history.length, this.total - 1);
      this.renderHistory();
      await this.save();
      this.view.renderTabs(); await this.refreshHistory();
      this.view.toast('运行记录已删除');
    } catch (error) { this.view.toast(error.message); }
    finally { this.deletingRuns.delete(id); }
  }

  async deleteSaved(id) {
    const { workspace, view, storage } = this, task = workspace.tasks.find(task => task.id === id);
    if (!task || taskHasActiveRun(task) || this.deletingTasks.has(id)) return;
    this.deletingTasks.add(id);
    const tasks = [...workspace.tasks], active = workspace.active, wasClosed = task.closed;
    workspace.remove(id);
    try {
      await this.save();
      for (const key of [`photostudio.lastJob.${workspace.serverId || 'legacy'}`, 'photostudio.lastJob']) {
        if (task.runs.some(run => run.id === storage.read(key))) storage.write(key, '');
      }
      view.taskRemoved(id); view.renderTabs(); this.renderSavedTasks();
      view.toast('任务已删除');
    } catch {
      workspace.tasks = tasks; workspace.active = active; task.closed = wasClosed;
      view.toast('删除状态保存失败，请重试');
    } finally { this.deletingTasks.delete(id); }
  }

  async openFolder(id) {
    try { await this.api.openJobFolder(id); this.view.toast('已打开文件夹'); }
    catch (error) { this.view.toast(error.message); }
  }
}
