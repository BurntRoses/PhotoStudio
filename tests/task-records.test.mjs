import { test } from 'node:test';
import assert from 'node:assert/strict';
import { Workspace } from '../apps/studio-web/src/workspace.js';
import { forgetRun, taskHasActiveRun } from '../apps/studio-web/src/task-records.js';

test('deleted run references stay removed after persistence while drafts and other results survive', () => {
  const workspace = new Workspace(), task = workspace.create('A');
  task.items = [{ id: 'photo', assetId: 'original' }];
  task.drafts.focus = { parameters: { focus_smooth: 3 } };
  task.runs = [{ id: 'removed', status: 'finished' }, { id: 'kept', status: 'finished' }];
  task.result = { runId: 'removed' }; task.processRunId = 'removed'; task.workflowStage = 'result';
  task.toolViews = { focus: { result: { runId: 'removed' }, view: 'result', workflowStage: 'inspect' },
    average: { result: { runId: 'kept' }, view: 'result', workflowStage: 'result' } };
  forgetRun(workspace.tasks, 'removed');
  const restored = new Workspace(workspace.serialize()).tasks[0];
  assert.deepEqual(restored.runs.map(run => run.id), ['kept']);
  assert.equal(restored.result, null); assert.equal(restored.workflowStage, 'settings');
  assert.equal(restored.toolViews.focus.result, null);
  assert.equal(restored.toolViews.average.result.runId, 'kept');
  assert.deepEqual(restored.items, [{ id: 'photo', assetId: 'original' }]);
  assert.equal(restored.drafts.focus.parameters.focus_smooth, 3);
});

test('deleting another record leaves an active process view intact', () => {
  const workspace = new Workspace(), task = workspace.create('A');
  task.runs = [{ id: 'running', status: 'running' }];
  task.processRunId = 'running'; task.workflowStage = 'process';
  forgetRun(workspace.tasks, 'other');
  assert.equal(task.workflowStage, 'process'); assert.equal(task.processRunId, 'running');
  assert.equal(taskHasActiveRun(task), true);
  task.runs[0].status = 'finished'; assert.equal(taskHasActiveRun(task), false);
  task.submitting = true; assert.equal(taskHasActiveRun(task), true);
});

test('removing a saved task preserves engine-record owners and stays removed after reload', () => {
  const workspace = new Workspace(), a = workspace.create('A'), b = workspace.create('B');
  a.explicitSaved = true; a.runs = [{ id: 'run-A', status: 'finished' }];
  b.runs = [{ id: 'run-B', status: 'finished' }];
  workspace.active = 'jobs'; workspace.remove(a.id);
  const restored = new Workspace(workspace.serialize());
  assert.equal(restored.tasks.some(task => task.id === a.id), false);
  assert.equal(restored.tasks[0].runs[0].id, 'run-B'); assert.equal(restored.active, 'jobs');
});

test('preparation jobs keep saved tasks protected while geometry runs, including inactive tools', () => {
  const workspace = new Workspace(), task = workspace.create('A');
  task.preparationReview = { pending: true };
  assert.equal(taskHasActiveRun(task), true);
  task.preparationReview = { pending: false, busy: false };
  assert.equal(taskHasActiveRun(task), false);
  task.toolViews = { focus: { preparationReview: { busy: true } } };
  assert.equal(taskHasActiveRun(task), true);
});
