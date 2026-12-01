// Tool changes retain document data; only the mounted view changes.
const viewDefaults = {
  view: 'original', zoom: 'fit', pan: { x: 0, y: 0 }, compare: 50,
  compareDirection: 'vertical', compareSwapped: false, parameterScroll: 0, result: null,
  workflowStage:null, processRunId:null, preparationReview:null, prepOptions:null, candidateOptions:null,
};
const viewKeys = Object.keys(viewDefaults);
export const runTool = (run, fallback) => run.snapshot?.toolMethod ||
  (run.snapshot?.method === 'registration' ? fallback : run.snapshot?.method) || fallback;

export function normalizeToolResult(task) {
  if (!task.result) return;
  const id = runTool({ snapshot: task.result.snapshot }, task.methodId);
  if (id === task.methodId) return;
  task.toolViews ??= {};
  const state = task.toolViews[id] ??= structuredClone(viewDefaults);
  state.result ??= task.result;
  state.view = 'result';
  task.result = null;
  task.view = 'original';
}

export function toolHasWork(task, defaults, adjustmentSchema = []) {
  if (!task.items.length) return false;
  if (task.submitting || task.result || task.runs.some(r => runTool(r, task.methodId) === task.methodId)) return true;
  const draft = task.drafts[task.methodId];
  if (draft && Object.keys(defaults).some(key => key === 'parameters'
    ? Object.entries({ ...defaults.parameters, ...draft.parameters }).some(([k, v]) => v !== defaults.parameters[k])
    : (draft[key] ?? defaults[key]) !== defaults[key])) return true;
  if (task.methodId !== 'develop' || !task.edit) return false;
  const recipe = task.edit.recipe;
  const neutral = Object.fromEntries(adjustmentSchema.map(s => [s.key, s.default]));
  return Object.entries(recipe.adjustments).some(([key, value]) => value !== (neutral[key] ?? 0)) ||
    Object.values(recipe.curves).some(points => points.length &&
      (points[0][0] !== 0 || points.at(-1)[0] !== 1 || points.some(([x, y]) => x !== y))) ||
    recipe.masks.length > 0 || recipe.format !== 'tiff' || recipe.input_encoding !== 'srgb';
}

export function switchTaskTool(task, id) {
  if (task.methodId === id) return false;
  normalizeToolResult(task);
  // Older registration snapshots did not record the originating tool.
  for (const run of task.runs) if (run.snapshot?.method === 'registration') run.snapshot.toolMethod ??= task.methodId;
  task.toolViews ??= {};
  task.toolViews[task.methodId] = structuredClone(Object.fromEntries(viewKeys.map(key => [key, task[key] ?? viewDefaults[key]])));
  task.methodId = id;
  Object.assign(task, structuredClone(task.toolViews[id] || viewDefaults));
  if (!task.result) {
    const run = task.runs.findLast(r => runTool(r, id) === id && r.info?.result);
    if (run) task.result = resultFromRun(run);
  }
  task.preflight = null;
  task.preflightKey = null;
  task.checkToken = null;
  task.checking = false;
  return true;
}

const resultFromRun = run => ({ data: run.info.result, runId: run.id, snapshot: run.snapshot, name: run.info.name });

// A late completion belongs to its original tool, including after navigation.
export function recordToolResult(task, run) {
  const id = runTool(run, task.methodId);
  task.toolViews ??= {};
  const state = task.toolViews[id] ??= structuredClone(viewDefaults);
  const previous = id === task.methodId ? task.result : state.result;
  if (previous && task.runs.find(r => r.id === previous.runId)?.number > run.number) return false;
  state.result = resultFromRun(run);
  if (id !== task.methodId) return false;
  task.result = state.result;
  return true;
}
