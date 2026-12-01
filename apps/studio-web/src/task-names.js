export function uniqueTaskName(base, tasks, id) {
  base = base.trim().slice(0, 72) || '未命名';
  const names = new Set(tasks.filter(t => t.id !== id).map(t => t.name));
  let name = base, n = 2;
  while (names.has(name)) name = `${base} (${n++})`;
  return name;
}
export function automaticTaskName(task, title) {
  const first = task.items?.[0]?.name?.replace(/\.[^.]+$/, '');
  if (!first) return title;
  const stem = task.items.length > 1 ? first.replace(/[-_ ]?\d+$/, '') || first : first;
  return `${stem.slice(0, 42)} · ${title}`;
}
export function updateTaskName(task, title, tasks) {
  if (!task.autoNamed) return;
  task.name = uniqueTaskName(automaticTaskName(task, title), tasks, task.id);
}
