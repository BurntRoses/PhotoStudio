import { ACTIVE } from './job-state.js';

export const taskHasActiveRun = task => !!(task.submitting || task.runs.some(run => ACTIVE.has(run.status)) ||
  [task, ...Object.values(task.toolViews || {})].some(view => view.preparationReview?.pending || view.preparationReview?.busy));

// Remove references to a deleted engine record, including inactive tool views.
// Input photos, edit recipes, drafts and other runs retain their ownership.
export function forgetRun(tasks, id) {
  for (const task of tasks) {
    task.runs = task.runs.filter(run => run.id !== id);
    if (task.job?.id === id || task.job === id) task.job = null;
    for (const view of [task, ...Object.values(task.toolViews || {})]) {
      const affected = view.result?.runId === id || view.preparationReview?.jobId === id || view.processRunId === id;
      if (view.result?.runId === id) { view.result = null; view.view = 'original'; }
      if (view.preparationReview?.jobId === id) view.preparationReview = null;
      if (view.processRunId === id) view.processRunId = null;
      if (affected && !view.result && ['process', 'inspect', 'result'].includes(view.workflowStage)) view.workflowStage = 'settings';
    }
  }
}
