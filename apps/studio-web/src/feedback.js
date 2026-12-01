import { $ } from './controls.js';
import { enter } from './motion.js';
import { runTool } from './tool-state.js';
import { ACTIVE } from './job-state.js';
import { eventJobIds } from './job-sync.js';
export class RunFeedback {
  constructor(openJobs) {
    this.run = null;
    this.key = '';
    $('run-monitor-jobs').onclick = openJobs;
    this.timer = setInterval(() => this.clock(), 1000);
  }
  clock() {
    const info = this.run?.info;
    if (!info) return;
    if (
      !ACTIVE.has(this.run.status) &&
      info.finished_at &&
      Date.now() - Date.parse(info.finished_at) > 4500
    ) {
      $('run-monitor').classList.add('hidden');
      this.run = null;
      this.key = '';
      return;
    }
    const from = info.started_at || info.created_at;
    const elapsed = from
      ? Math.max(
          0,
          Math.floor(
            ((info.finished_at ? Date.parse(info.finished_at) : Date.now()) - Date.parse(from)) /
              1000,
          ),
        )
      : 0;
    if (info.finished_at && info.started_at) {
      $('run-time').textContent =
        `${Math.max(0, (Date.parse(info.finished_at) - Date.parse(info.started_at)) / 1000).toFixed(1)}s`;
      return;
    }
    $('run-time').textContent =
      `${this.run.status === 'queued' ? '等待 ' : ''}${Math.floor(elapsed / 60)}:${String(elapsed % 60).padStart(2, '0')}`;
  }
  update(task) {
    const run = task?.runs.findLast(r => runTool(r, task.methodId) === task.methodId),
      monitor = $('run-monitor');
    const active = ACTIVE.has(run?.status);
    const recent = run?.status==='failed'&&run?.info?.finished_at && Date.now() - Date.parse(run.info.finished_at) < 4500;
    const visible = !!task && (active || recent);
    monitor.classList.toggle('hidden', !visible);
    if (!visible) {
      this.run = null;
      this.key = '';
      return;
    }
    this.run = run;
    const detail = run.info?.progress_detail;
    const key = `${task.id}:${run.id}:${run.status}`;
    if (this.key !== key) {
      enter(monitor, 0);
      this.key = key;
    }
    monitor.dataset.state = run.status;
    $('run-phase').textContent = run.cancelPending
      ? '正在取消'
      : detail?.label ||
        {
          queued: '等待计算',
          running: '计算影像',
          finished: '处理完成',
          failed: '处理失败',
          cancelled: '已取消',
        }[run.status];
    const position = run.info?.queue_position;
    $('run-detail').textContent = run.cancelPending
      ? '等待当前计算步骤结束'
      : run.status === 'queued'
        ? `队列${position ? '第 ' + position + ' 项' : ''} · 可继续编辑其他任务`
        : run.status === 'finished'
          ? `#${run.number} · 已更新结果与输出文件`
          : run.info?.error || run.info?.progress || `#${run.number} · 正在准备引擎`;
    const stage = detail?.stage_index ?? (active ? 0 : 4);
    [...$('run-stages').children].forEach((el, i) => {
      el.classList.toggle('complete', i < stage);
      el.classList.toggle('active', run.status === 'running' && i === stage);
    });
    const progress = $('job-progress');
    progress.removeAttribute('aria-valuenow');
    if (detail?.total) {
      progress.setAttribute('aria-valuenow', detail.current);
      progress.setAttribute('aria-valuemax', detail.total);
    }
    progress.setAttribute('aria-valuetext', detail?.message || $('run-detail').textContent);
    this.clock();
  }
}
export function subscribeJobs(refresh) {
  let live = false;
  if (!window.EventSource) return () => false;
  const stream = new EventSource('/api/events');
  stream.addEventListener('connected', () => {
    live = true;
    refresh();
  });
  stream.addEventListener('jobs', event => {
    live = true;
    refresh(eventJobIds(event.data));
  });
  stream.onerror = () => {
    live = false;
  };
  addEventListener('pagehide', () => stream.close(), { once: true });
  // BFCache restores the page without boot(); reload the stream after a persisted return.
  addEventListener('pageshow', (e) => {
    if (e.persisted) location.reload();
  });
  return () => live;
}
