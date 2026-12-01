// One chronological, serializable history per task. Failed network writes leave
// the entry in place so undo can safely retry.
export function taskHistory(task) { return task.history ??= {past: [], future: []}; }
export function migrateHistory(task) {
  if(task.history||!task.edit)return;
  const state=task.edit,current=structuredClone(state.recipe);
  task.history={past:[],future:[]};
  const recipes=[...(state.past||[]),current];
  for(let i=0;i<recipes.length-1;i++)recordChange(task,'recipe',recipes[i],recipes[i+1],'照片调整');
  let before=current;
  const future=[];
  for(const after of [...(state.future||[])].reverse()){future.push({kind:'recipe',before:structuredClone(before),after:structuredClone(after),label:'照片调整'});before=after;}
  task.history.future=future.reverse();state.past=[];state.future=[];
}
export function recordChange(task, kind, before, after, label) {
  if (JSON.stringify(before) === JSON.stringify(after)) return false;
  const history = taskHistory(task);
  history.past.push(structuredClone({kind, before, after, label}));
  history.past = history.past.slice(-50);
  // Count the JSON array once, newest first. The newest change is retained even
  // if it alone exceeds the budget; no repeated serialization while shifting.
  let size = 2;
  for (let i = history.past.length - 1; i >= 0; i--) {
    size += JSON.stringify(history.past[i]).length + (i < history.past.length - 1 ? 1 : 0);
    if (size > 4_000_000) {
      history.past.splice(0, Math.min(i + 1, history.past.length - 1));
      break;
    }
  }
  history.future = [];
  return true;
}
export function pendingChange(task, redo = false) { return taskHistory(task)[redo ? 'future' : 'past'].at(-1); }
export function finishHistory(task, entry, redo = false) {
  const history = taskHistory(task), from = history[redo ? 'future' : 'past'];
  if (from.at(-1) !== entry) return false;
  from.pop(); history[redo ? 'past' : 'future'].push(entry); return true;
}
export function sequenceSnapshot(task) { return {items: structuredClone(task.items), selected: task.items[task.selected]?.id}; }
