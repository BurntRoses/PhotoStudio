import { $ } from './controls.js';
import { retainedTask } from './task-state.js';
import { STATUS, ACTIVE } from './job-state.js';
import { openTaskMenu } from './task-menu.js';
import { taskHasActiveRun } from './task-records.js';

// Cache the source text, since the language observer may translate the DOM text.
const texts = new WeakMap();
function text(node, value) {
  value = String(value);
  if (texts.get(node) !== value) { node.textContent = value; texts.set(node, value); }
}

export function jobOwners(tasks) {
  const owners = new Map();
  for (const task of tasks) for (const run of task.runs)
    if (!owners.has(run.id)) owners.set(run.id, { task, run });
  return owners;
}

function rows(root, items, dataKey, create, update, empty) {
  const existing = new Map([...root.children].filter(el => el.dataset[dataKey])
    .map(el => [el.dataset[dataKey], el]));
  if (items.length) root.querySelector('.soft')?.remove();
  for (const [index, item] of items.entries()) {
    let row = existing.get(item.id);
    if (!row) { row = create(); row.dataset[dataKey] = item.id; }
    existing.delete(item.id);
    update(row, item);
    if (root.children[index] !== row) root.insertBefore(row, root.children[index] || null);
  }
  for (const row of existing.values()) row.remove();
  if (!items.length && !root.querySelector('.soft')) {
    const placeholder = document.createElement('p');
    placeholder.className = 'soft'; placeholder.textContent = empty; root.append(placeholder);
  }
}

export class JobsPanel {
  constructor(workspace, catalog, actions = {}) {
    this.workspace = workspace;
    this.methods = new Map(catalog.map(method => [method.id, method.title]));
    this.actions = actions;
    this.history = [];
    const dialog = document.createElement('dialog');
    dialog.id = 'task-delete-dialog';
    dialog.setAttribute('aria-labelledby', 'task-delete-title');
    dialog.innerHTML = '<h2 id="task-delete-title"></h2><p class="task-delete-name" data-user-content></p><p class="task-delete-copy"></p><div class="dialog-actions"><button type="button" data-delete-cancel>取消</button><button type="button" class="accent-btn" data-delete-confirm>删除</button></div>';
    document.body.append(dialog); this.dialog = dialog;
    dialog.querySelector('[data-delete-cancel]').onclick = () => dialog.close('cancel');
    dialog.querySelector('[data-delete-confirm]').onclick = () => dialog.close('delete');
    $('jobs-page').addEventListener('click', event => {
      const button = event.target.closest('[data-run-menu],[data-saved-menu]');
      if (!button) return;
      const commands = [];
      if (button.dataset.runMenu) {
        const item = this.history.find(item => item.id === button.dataset.runMenu);
        if (!item) return;
        commands.push(['打开文件夹', () => this.actions.openFolder?.(item.id)]);
        if (!ACTIVE.has(item.status)) commands.push(['删除记录', async () => {
          if (await this.confirmDelete('run', item.task_name || item.name)) this.actions.deleteRun?.(item.id);
        }]);
      } else {
        const task = this.workspace.tasks.find(task => task.id === button.dataset.savedMenu);
        if (!task) return;
        const job = task.runs.at(-1);
        if (job) commands.push(['打开文件夹', () => this.actions.openFolder?.(job.id)]);
        if (!taskHasActiveRun(task)) commands.push(['删除任务', async () => {
          if (await this.confirmDelete('task', task.name)) this.actions.deleteSaved?.(task.id);
        }]);
      }
      if (commands.length) openTaskMenu(button, commands, { align: 'end' });
    });
  }

  confirmDelete(kind, name) {
    const dialog = this.dialog;
    if (dialog.open) return Promise.resolve(false);
    text(dialog.querySelector('h2'), kind === 'run' ? '删除运行记录？' : '删除保存的任务？');
    text(dialog.querySelector('.task-delete-name'), name);
    text(dialog.querySelector('.task-delete-copy'), kind === 'run' ? '将删除本次运行记录和生成文件。' : '将删除此任务的草稿和保存状态。运行记录可在任务中心查看。');
    dialog.returnValue = '';
    return new Promise(resolve => {
      dialog.addEventListener('close', () => resolve(dialog.returnValue === 'delete'), { once: true });
      dialog.showModal(); dialog.querySelector('[data-delete-cancel]').focus();
    });
  }

  renderSavedTasks() {
    const root = $('saved-tasks');
    if (!root || $('jobs-page').dataset.view !== 'drafts') return;
    const query = $('job-search').value.trim().toLocaleLowerCase();
    const tasks = this.workspace.tasks.filter(task => retainedTask(task) &&
      task.name.toLocaleLowerCase().includes(query));
    const key = JSON.stringify([query, tasks.map(task => [task.id, task.name, task.methodId, task.items.length,
      task.runs.length, task.explicitSaved, task.closed, task.savedAt, task.submitting])]);
    if (key === this.savedKey) return;
    this.savedKey = key;
    rows(root, tasks, 'savedId', () => {
      const row = document.createElement('article'); row.className = 'saved-task';
      row.innerHTML = '<button class="saved-task-open"><b></b><small></small></button><div class="saved-task-meta"><span></span><time></time></div><button class="job-menu-trigger" type="button" aria-label="任务操作"><span aria-hidden="true">⋯</span></button>';
      return row;
    }, (row, task) => {
      const button = row.querySelector('.saved-task-open');
      if (button.dataset.openSaved !== task.id) button.dataset.openSaved = task.id;
      text(row.querySelector('b'), task.name);
      text(row.querySelector('small'), `${this.methods.get(task.methodId) || ''} · ${task.items.length} 张 · ${task.runs.length} 次运行`);
      text(row.querySelector('span'), `${task.explicitSaved ? '已保存' : '运行快照'} · ${task.closed ? '已关闭' : '已打开'}`);
      text(row.querySelector('time'), task.savedAt ? new Date(task.savedAt).toLocaleString('zh-CN') : '');
      const menu = row.querySelector('.job-menu-trigger');
      if(menu.dataset.savedMenu!==task.id)menu.dataset.savedMenu=task.id;
      const disabled=!!task.submitting||(task.runs.length===0&&!task.explicitSaved);
      if(menu.disabled!==disabled)menu.disabled=disabled;
    }, '暂无保存的任务');
  }

  renderHistory(history, total = history.length) {
    $('recent-jobs').querySelector('.jobs-error')?.remove();
    this.history = history;
    const filter = $('job-filter').value, query = $('job-search').value.trim().toLocaleLowerCase();
    const items = history.filter(item => (!filter || (filter === 'active' ? ACTIVE.has(item.status) : item.status === filter)) &&
      `${item.task_name || ''} ${item.name || ''}`.toLocaleLowerCase().includes(query));
    text($('jobs-summary'), `${history.filter(item => ACTIVE.has(item.status)).length} 个运行中 · ${history.filter(item => item.status === 'finished').length} 个已完成`);
    this.renderSavedTasks();
    text($('job-total'), `${items.length} / ${total}`);
    const owners = jobOwners(this.workspace.tasks);
    rows($('recent-jobs'), items, 'historyId', () => {
      const row = document.createElement('div'); row.className = 'history-row';
      row.innerHTML = '<button class="history-item"><span></span><small></small></button><span class="history-status"></span><div class="job-actions"><button class="retry-button"></button><button class="job-menu-trigger" type="button" aria-label="运行操作"><span aria-hidden="true">⋯</span></button></div>';
      return row;
    }, (row, item) => {
      const { task, run } = owners.get(item.id) || {};
      const open = row.querySelector('.history-item');
      if (open.dataset.jobId !== item.id) open.dataset.jobId = item.id;
      text(open.querySelector('span'), (task?.name || item.task_name || item.name) + (run ? ' · #' + run.number : ''));
      text(open.querySelector('small'), `${item.name} · ${item.count || 0} 张 · ${new Date(item.created_at).toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' })}`);
      const status = row.querySelector('.history-status'), statusClass = `history-status ${item.status}`;
      if (status.className !== statusClass) status.className = statusClass;
      text(status, STATUS[item.status]);
      const action = row.querySelector('.retry-button'), active = ACTIVE.has(item.status);
      const key = active ? 'cancelJob' : 'retryJob', other = active ? 'retryJob' : 'cancelJob';
      if (action.dataset[key] !== item.id) action.dataset[key] = item.id;
      if (other in action.dataset) delete action.dataset[other];
      text(action, active ? '取消' : item.status === 'finished' ? '再次运行' : '重试');
      const menu=row.querySelector('.job-menu-trigger');
      if(menu.dataset.runMenu!==item.id)menu.dataset.runMenu=item.id;
    }, '没有符合条件的运行记录');
  }

  historyError(message) {
    const root=$('recent-jobs');
    let error=root.querySelector('.jobs-error');
    if(!error){error=document.createElement('p');error.className='jobs-error soft';error.setAttribute('role','status');root.prepend(error);}
    text(error,message);
  }
}
