import { setupPreparation, approvedPreparation, preparationKey } from './preparation.js';
import { WorkflowShell } from './workflow-shell.js';
import { ReviewCanvas } from './review-canvas.js';
import { CandidateReview } from './candidate-review.js';
import { previewSettings, workflowKey, candidateSpec, candidateStale, latestRun, workflowCommand, recordRunProgress, processPlan, processRun, needsPreparation } from './workflow-model.js';
import { resultMedia, exportOutput } from './result-media.js';
import { SelectionResult } from './selection-result.js';
import { setupCanvasInteraction } from './canvas-interaction.js';
import { setupSelectMenus } from './select-menu.js';
import { setupComponentMotion } from './component-motion.js';
import { setupMethodIconMotion } from './method-icon-motion.js';
import { setupAnchoredPopover } from './floating.js';
import { mountJobsSegments } from './vendor/prescription-ui.js';
import { MODULE_GROUPS, moduleIcon, orderedModules } from './navigation.js';
import { setupSequenceDrag } from './sequence-drag.js';
import { saveCheckpoint, hasDraftChanges, closeDocument, sequenceMatches } from './task-state.js';
import { updateTaskName, uniqueTaskName } from './task-names.js';
import { TabStrip } from './tab-strip.js';
import { openTaskMenu } from './task-menu.js';
import { setupModuleIcons } from './module-icons.js';
import { exampleResultView } from './example-state.js';
import { toolHasWork, switchTaskTool, recordToolResult, runTool } from './tool-state.js';
import { setupModelSettings } from './model-settings.js';
import { PhotoEditor } from './editor.js';
import { editState, editSnapshot } from './edit-state.js';
import { taskHistory, recordChange, pendingChange, finishHistory, sequenceSnapshot } from './history.js';
import { createCanvasView } from './canvas-view.js';
import { EditPreview } from './edit-preview.js';
import { JobsPanel } from './jobs-panel.js';
import { TaskRunController } from './task-run-controller.js';
import { TaskPreflight } from './task-preflight.js';
import { PhotoInformation } from './photo-information.js';
import { STATUS, ACTIVE } from './job-state.js';
import { JobSync } from './job-sync.js';
import { ResultPanel } from './result-panel.js';
import { sequenceEntries, renderSequenceStrip } from './sequence-strip.js';
import { applyAssetAnnotations } from './tasks.js';
import {setupLanguage,translate} from './i18n.js';
import { endpoints } from './api.js';
import { Workspace, loadWorkspace, saveWorkspace, flushWorkspace, freshSettings } from './workspace.js';
import {
  $,
  icon,
  escapeHTML,
  toast,
  askName,
  helpButton,
  parameterControls,
  dependencies,
} from './controls.js';
import { Panels } from './panels.js';
import { Library } from './library.js';
import { setupHelp, setupTour } from './help.js';
import { enter, show, hide, setupDisclosureMotion, setupDialogMotion, springNumber, finishSpring } from './motion.js';
import { setupExamples } from './examples.js';
import { RunFeedback, subscribeJobs } from './feedback.js';

const MOD = /Mac|iPhone|iPad/.test(navigator.platform) ? '⌘' : 'Ctrl';
let workspace = new Workspace(),
  catalog = [],
  scenes = [],
  schema = {},
  panels,
  library,
  query = '',
  devicePerformance,
  feedback,
  editor,
  editPreview;
let tabStrip, preparation, resultPanel, jobsPanel, workflow, candidateReview, reviewCanvas, selectionResult;
let hasColmap=false;
let stagePreview=null,primaryPending=false,componentFeedback=()=>{};
let annotationQueue=Promise.resolve();
let mountedActive=null, lastTaskId=null, jobsView='runs', holdingView=null, previewAsset=null, switchingTool=false;
let taskRuns;
let importing = false,
  sequenceSelection = new Set(),
  sequenceAnchor = 0;
const watchers = new Map();
const jobSync = new JobSync({ watchers, fetchJob: endpoints.job, apply: applyJobUpdates });
const pollJobs = ids => jobSync.refresh(ids);
const current = () => workspace.current;
const canvasView = createCanvasView({ current, commit: () => persist(), curvePaint: () => editor?.curvePaint?.() });
const { setSrc, applyCompare, updateViewport, zoom, stepZoom, scheduleHistogram } = canvasView;
const method = (t) => catalog.find((m) => m.id === t?.methodId);
const settings = (t) => (t.drafts[t.methodId] ??= freshSettings(method(t), schema[t.methodId]));
const photoInformation = new PhotoInformation({ root: $('photo-information'), caption: $('image-metadata'), fetchAsset: endpoints.asset });
const taskPreflight = new TaskPreflight({
  endpoints, settings:t=>previewSettings(t,settings(t)),
  started(t) { if (current() === t) renderRunBar(); },
  completed(t) {
    if (current() === t) {
      renderPreflight();
      renderFilmstrip();
      if ($('base-image').getAttribute('src') !== originalUrl(t) && t.view === 'original') renderCanvas();
      renderRunBar();
    }
    persist();
  },
  failed(t, error) {
    if (current() === t) { renderPreflight(); renderRunBar(); }
    log(t, error.message);
  },
});
const syncTask = t => taskPreflight.sync(t);
const persist = () => {
  if (!panels) return;
  updateHistoryControls();
  if(current())current().sequenceSelection=[...sequenceSelection];
  $('save-status').textContent = '正在保存…';
  saveWorkspace(
    workspace,
    () => {
      $('save-status').textContent = '工作区保存失败，请检查浏览器存储空间';
    },
    () => {
      $('save-status').textContent = '工作区已保存';
    },
  );
};
const localGet = (k) => {
  try {
    return localStorage.getItem(k);
  } catch {
    return null;
  }
};
const localSet = (k, v) => {
  try {
    localStorage.setItem(k, v);
  } catch {}
};
function log(t, message, update = true) {
  if (!t) return;
  t.log.push(`[${new Date().toLocaleTimeString()}] ${message}`);
  t.log = t.log.slice(-250);
  if (update) {
    if (current() === t) renderLog();
    persist();
  }
}
async function hydrateRunLog(t, run) {
  if (!t || !run?.id) return;
  try {
    const data = await endpoints.jobLog(run.id);
    run.processLog = Array.isArray(data.lines) ? data.lines : [];
    if(!t.log.length)t.log=run.processLog.slice();
    if (current() === t) {renderLog();renderRunBar();}
    persist();
  } catch {
    run.logUnavailable=true;
    if(current()===t)workflow?.render(workspace.active);
  }
}
function renderLog() {
  const t = current();
  $('log-count').textContent = t?.log.length || 0;
  $('log-content').textContent = t?.log.join('\n') || '选择任务查看日志';
}
function status(message, error = false) {
  $('action-status').textContent = message;
  $('action-status').classList.toggle('error', error);
}
function renderTabs() {
  $('library-tab').setAttribute('aria-selected', String(workspace.active === 'library'));
  tabStrip?.render(workspace.tasks.filter(t=>!t.closed), workspace.active, (t) => {
      const run = t.runs.at(-1),
        state = run?.status;
      return `<button role="tab" aria-selected="${workspace.active === t.id}" title="${escapeHTML(t.name)}${state ? ' · ' + STATUS[state] : ''}" data-activate="${t.id}">${icon(moduleIcon(t.methodId))}<span class="tab-status ${state || 'draft'} ${t.unread ? 'unread' : ''}"></span><span class="task-tab-name">${escapeHTML(t.name)}</span>${hasDraftChanges(t)?'<small class="draft-dot" title="未保存更改">•</small>':''}</button><button class="tab-options" data-task-menu="${t.id}" title="任务选项" aria-label="${escapeHTML(t.name)}的选项">⋯</button><button class="tab-close" data-close="${t.id}" title="关闭任务" aria-label="关闭 ${escapeHTML(t.name)}">${icon('close')}</button>`;
    });
  $('jobs-tab').setAttribute('aria-selected',String(workspace.active==='jobs'));
  const n = workspace.tasks.reduce(
    (sum, t) => sum + t.runs.filter((r) => ACTIVE.has(r.status)).length,
    0,
  );
  $('queue-count').textContent = n;
  $('queue-count').classList.toggle('hidden', !n);
  library?.taskOptions();
  persist();
}
function activate(id) {
  taskRuns?.navigated();
  if(mountedActive===id){if(workflow?.context){document.dispatchEvent(new Event('studio-overlay'));workflow.context=null;workflow.render(id);}return;}
  document.dispatchEvent(new Event('studio-overlay'));
  const previous=workspace.tasks.find(t=>t.id===mountedActive);if(previous){previous.parameterScroll=$('inspector').querySelector('.panel-body').scrollTop;previous.sequenceSelection=[...sequenceSelection];}
  releaseCanvas();mountedActive=id;
  workspace.active = id;
  showStagePreview(null);if(workflow)workflow.context=null;
  const t = current();
  if (t) t.unread = false;
  sequenceSelection=new Set(t?.sequenceSelection||[]);
  renderTabs();
  const pages=[['library-page',workspace.active==='library'],['jobs-page',workspace.active==='jobs'],['task-page',!!t]];
  pages.forEach(([page,visible])=>visible?show($(page),3):hide($(page)));
  panels.taskVisible(!!t);
  workflow?.render(id);
  feedback?.update(t);

  $('save-button').disabled = !t?.result?.data?.outputs?.length;
  renderLog();
  if (!t) {
    $('workspace-method').textContent = workspace.active==='jobs'?'任务中心':'素材库';
    $('bottom-summary').textContent = $('workspace-method').textContent;
    if(workspace.active==='jobs')taskRuns.enter();else library?.refresh();
    return;
  }
  lastTaskId=t.id;renderTask();
  $('inspector').querySelector('.panel-body').scrollTop=t.parameterScroll||0;
  syncTask(t);persist();
}
function createTask(ids = [], source) {
  const t = workspace.create(source ? uniqueTaskName(`${source.name.slice(0, 60)} 副本`,workspace.tasks) : undefined, source);
  updateTaskName(t,method(t)?.title||'照片调整',workspace.tasks);
  activate(t.id);saveCheckpoint(t,false);renderTabs();
  if (ids.length) appendTask(t.id, ids);
  return t;
}
async function chooseProcessing(id,context={}) {
  const source=context.source;
  if(context.inPlace&&source){activate(source.id);mountModule(source,id);return;}
  let ids=context.ids;
  if(context.continuation&&source?.result){
    const response=await fetch(`/api/jobs/${source.result.runId}/edit-source`,{method:'POST'});
    const data=await response.json();if(!response.ok)throw new Error(data.detail||'此产物不能作为照片输入');ids=[data.item.id];
  }
  const t=source&&!context.continuation?workspace.createForTool(source,id,uniqueTaskName(`${method(source)?.title||source.name} · ${catalog.find(m=>m.id===id).title}`,workspace.tasks)):workspace.create();
  t.methodId=id;t.workflowStage='inputs';
  if(context.continuation)t.parentResult={taskId:source.id,runId:source.result.runId,outputs:structuredClone(source.result.data.outputs)};
  if(workflow)workflow.context=null;activate(t.id);saveCheckpoint(t,false);renderTabs();
  if(ids?.length)await appendTask(t.id,ids);else await syncTask(t);
  persist();
}
function showStagePreview(data){
  if(data&&clearHold())renderCanvas();
  stagePreview=data;reviewCanvas?.show(data);
  for(const id of ['viewer','empty','selection-result','view-switch','compare-options','hold-result'])$(id).classList.toggle('stage-obscured',!!data);
  document.querySelector('.viewer-tools').classList.toggle('stage-obscured',!!data);
}
function stageChanged(t){clearHold();showStagePreview(null);if(['inputs','settings'].includes(t.workflowStage))t.view='original';else if(t.result)t.view='result';preparation?.render();candidateReview?.render();renderCanvas();renderRunBar();persist();}
function workflowAction(t=current()){
  const command=workflowCommand(t,t&&method(t),t?settings(t):{},!!t?.preparationReview&&t.preparationReview.key!==preparationKeyFor(t));
  if(t?.methodId==='colmap3d'&&!hasColmap&&['confirm','retry'].includes(command.id)){
    return {label:'检查 COLMAP',run:async()=>{
      hasColmap=!!(await endpoints.system()).colmap;
      renderRunBar();
      toast(hasColmap?'已检测到 COLMAP，可以开始重建。':'未检测到 COLMAP，请先完成安装。');
    }};
  }
  if(command.id==='prepare')return preparation.action()||{label:'请检查准备状态',disabled:true};
  const actions={import:()=>$('file-input').click(),stage:()=>{t.workflowStage=command.next;stageChanged(t);},export:()=>$('save-button').click(),confirm:confirmCandidate,retry:()=>retryJob(command.runId),submit:()=>submit()};
  return {...command,run:actions[command.id]};
}
function preparationKeyFor(t){return preparationKey(t,settings(t));}
async function performPrimary(event){
  if(primaryPending||event?.detail>1||event?.repeat)return;
  const action=workflowAction();if(!action||action.disabled)return;
  primaryPending=true;const button=$('process-button');button.setAttribute('aria-busy','true');
  try{await action.run?.();componentFeedback(button);}catch(e){toast(e.message);}
  finally{primaryPending=false;button.removeAttribute('aria-busy');}
}
async function confirmCandidate(){
  const t=current(),source=t?.result,spec=t&&candidateSpec(t);if(!source||!spec||t.submitting||candidateStale(t,settings(t)))return;
  let payload;try{payload=candidateReview.payload();}catch(e){toast(e.message);return;}
  t.submitting=true;renderRunBar();
  const number=(t.runs.at(-1)?.number||0)+1;
  try{
    const job=await endpoints.confirmCandidate(source.runId,spec.endpoint,{...payload,client_task_id:t.id,task_name:t.name,run_number:number});
    const snapshot={...structuredClone(source.snapshot),workflowConfirmation:!spec.inference,sourceRunId:source.runId,confirmation:{endpoint:spec.endpoint,...payload}};
    if(spec.inference){snapshot.settings.parameters.sr_stage='preview';snapshot.workflowKey=workflowKey(t,settings(t));}
    const run={id:job.job_id,number,status:'queued',snapshot};t.runs.push(run);t.processRunId=run.id;watchers.set(run.id,{t,run});t.workflowStage='process';
    if(current()===t){showStagePreview(null);renderCanvas();}renderTabs();pollJobs();
  }catch(e){toast(e.message);log(t,e.message);}finally{t.submitting=false;if(current()===t)renderRunBar();persist();}
}
async function appendTask(id, ids) {
  const t = workspace.tasks.find((t) => t.id === id);
  if (!t || !ids.length) return;
  if (t.items.length + ids.length > 600) {
    toast('每个任务最多 600 张素材，请分成多个任务');
    return;
  }
  try {
    const batch = await endpoints.assetBatch(ids);
    t.items.push(
      ...ids.map((assetId, i) => ({
        id: crypto.randomUUID(),
        assetId,
        name: batch.names[i],
        included: true,
        ...(batch.annotations?.[i]||{}),
      })),
    );
    log(t, `添加 ${ids.length} 张素材`);
    updateTaskName(t,method(t)?.title||'照片调整',workspace.tasks);renderTabs();
    await syncTask(t);
    if (current() === t) {
      renderFilmstrip();
      renderCanvas();
    }
    toast(`已添加到「${t.name}」`, () => activate(t.id));
    persist();
  } catch (e) {
    toast(e.message);
  }
}
async function importFiles(files) {
  if (!files?.length || importing) return;
  const target = current();
  importing = true;
  $('import-button').disabled = true;
  $('bottom-summary').textContent = `正在导入 ${files.length} 张素材…`;
  try {
    const result = await endpoints.importAssets(files);
    const invalid=(result.items||[]).filter(i=>i.invalid);
    if(invalid.length)toast(`${invalid.length} 张素材无法读取，请查看导入检查`);
    if (target)
      await appendTask(
        target.id,
        result.items.map((a) => a.id),
      );
    if(!target&&workspace.active==='library'&&workspace.library.section==='examples')await library.scope('all');
    else await library.refresh();
    toast(
      `已导入 ${result.count} 张素材`,
      workspace.active === 'library' ? () => createTask(result.items.map((a) => a.id)) : undefined,
      '创建任务',
    );
    $('bottom-summary').textContent = `已导入 ${result.count} 张素材`;
  } catch (e) {
    toast(`导入失败：${e.message}`);
    $('bottom-summary').textContent = e.message;
  } finally {
    importing = false;
    $('import-button').disabled = false;
    $('file-input').value = '';
  }
}
function renderModules() {
  const active=current()?.methodId;
  if($('modules').dataset.key!==query){
    const list=orderedModules(catalog).filter(m=>`${m.title} ${m.subtitle} ${translate(m.title,'en')} ${translate(m.subtitle,'en')} ${m.search||''} ${m.id}`.toLowerCase().includes(query));
    const item=m=>`<button class="module-item" aria-pressed="false" data-method="${m.id}" title="${escapeHTML(m.subtitle)}">${icon(moduleIcon(m.id))}<span class="module-copy"><span class="module-name">${escapeHTML(m.title)}</span></span></button>`;
    $('module-count').textContent=`${list.length} / ${catalog.length}`;
    $('modules').innerHTML=MODULE_GROUPS.map(g=>{
      const items=list.filter(m=>g.ids.includes(m.id));if(!items.length)return '';
      const contents=items.map(item).join('');
      if(g.name==='基础')return `<div class="module-primary">${contents}</div>`;
      const open=query||g.ids.includes(active)||workspace.navigation.groups?.[g.name];
      return `<details class="module-group" data-group="${g.name}" ${open?'open':''}><summary>${g.name}<small>${items.length}</small></summary>${contents}</details>`;
    }).join('')||'<p class="module-empty">没有匹配的工具</p>';
    $('modules').dataset.key=query;
  }
  document.querySelectorAll('[data-method],[data-quick-method]').forEach(b=>{
    const selected=(b.dataset.method||b.dataset.quickMethod)===active;
    b.classList.toggle('active',selected);b.setAttribute('aria-pressed',String(selected));
    if(selected&&b.closest('details'))b.closest('details').open=true;
  });
  $('mobile-module').value=active||'develop';
}
function setSidebar(collapsed,focus=false,save=true){
  const page=$('task-page'),from=$('sidebar').getBoundingClientRect().width;
  workspace.navigation.collapsed=collapsed;
  page.classList.toggle('sidebar-collapsed',collapsed);
  if(save&&innerWidth>600){
    const target=collapsed?40:parseFloat(getComputedStyle(page).getPropertyValue('--sidebar-width'));
    page.style.setProperty('--sidebar-live',`${from}px`);page.classList.add('sidebar-animating');
    springNumber(page,target,{read:()=>from,write:value=>page.style.setProperty('--sidebar-live',`${value}px`),finish:()=>{page.classList.remove('sidebar-animating');page.style.removeProperty('--sidebar-live');}});
  }
  $('sidebar-collapse').setAttribute('aria-expanded',String(!collapsed));
  $('sidebar-expand').setAttribute('aria-expanded',String(!collapsed));
  $('sidebar-content').inert=collapsed;
  $('sidebar-rail').inert=!collapsed;
  if(focus)$(collapsed?'sidebar-expand':'sidebar-collapse').focus({preventScroll:true});
  if(save)persist();
}
function mountModule(t, id) {
  t.parameterScroll = $('inspector').querySelector('.panel-body').scrollTop;
  releaseCanvas();
  switchTaskTool(t, id);
  updateTaskName(t,catalog.find(m=>m.id===id)?.title||id,workspace.tasks);
  settings(t);
  renderTask();
  $('inspector').querySelector('.panel-body').scrollTop = t.parameterScroll || 0;
  renderTabs();
  syncTask(t);
}
async function selectModule(id, trigger = document.activeElement) {
  const t = current();
  if (!t || t.methodId === id || switchingTool || !catalog.some(m => m.id === id)) return;
  const previous = t.methodId, next = catalog.find(m => m.id === id);
  if (!toolHasWork(t, freshSettings(method(t), schema[t.methodId]), editor?.schema)) {
    mountModule(t, id);
    return;
  }
  switchingTool = true;
  // Select controls keep showing the mounted tool until navigation commits.
  renderModules();
  const scene = scenes.find(s => s.methods.includes(previous));
  if (scene) $('scene-select').value = scene.id;
  const dialog = $('switch-tool-dialog');
  $('switch-tool-title').textContent = `打开${next.title}`;
  $('switch-tool-copy').textContent = `「${t.name}」的调整与结果会继续保留。`;
  $('switch-tool-new-copy').textContent = id === 'develop'
    ? `使用当前照片「${t.items[t.selected]?.name || t.items[0].name}」，独立精修`
    : `沿用 ${t.items.length} 张素材与顺序，独立调整和处理`;
  $('switch-tool-error').textContent = '';
  $('switch-tool-status').textContent = '';
  let saving = false;
  const disabled = value => {
    saving = value;
    dialog.setAttribute('aria-busy', String(value));
    dialog.querySelectorAll('button').forEach(b => b.disabled = value);
    $('switch-tool-status').textContent = value ? '正在保存…' : '';
  };
  const apply = async fork => {
    if (saving || current() !== t || t.methodId !== previous) return;
    disabled(true);
    $('switch-tool-error').textContent = '';
    const checkpoint = t.savedCheckpoint, savedAt = t.savedAt, explicitSaved = t.explicitSaved;
    let created;
    try {
      if (fork) saveCheckpoint(t);
      try { await flushWorkspace(workspace); }
      catch (error) { Object.assign(t, { savedCheckpoint: checkpoint, savedAt, explicitSaved }); throw error; }
      if (fork) {
        t.sequenceSelection = [...sequenceSelection];
        const base = `${t.name} · ${next.title}`.slice(0, 72);
        let name = base, suffix = 2;
        while (workspace.tasks.some(task => task.name === name)) name = `${base} (${suffix++})`;
        created = workspace.createForTool(t, id, name);
        workspace.active = t.id;
        settings(created);
        saveCheckpoint(created,false);
        await flushWorkspace(workspace);
        dialog.close('new');
        activate(created.id);
        toast(`已保存「${t.name}」`, () => activate(t.id), '返回原任务');
      } else {
        mountModule(t, id);
        await flushWorkspace(workspace);
        dialog.close('current');
        toast(`已保留「${catalog.find(m => m.id === previous).title}」草稿与结果`, () => selectModule(previous), '切回');
      }
    } catch {
      if (created) workspace.tasks = workspace.tasks.filter(task => task !== created);
      if (t.methodId !== previous) mountModule(t, previous);
      $('switch-tool-error').textContent = '保存失败，请检查浏览器存储空间后重试。';
    } finally {
      disabled(false);
    }
  };
  $('switch-tool-new').onclick = () => apply(true);
  $('switch-tool-current').onclick = () => apply(false);
  $('switch-tool-cancel').onclick = () => dialog.close('cancel');
  dialog.oncancel = event => { if (saving) event.preventDefault(); };
  try {
    await new Promise(resolve => {
      dialog.onclose = resolve;
      dialog.showModal();
      $('switch-tool-new').focus();
    });
  } finally {
    switchingTool = false;
    renderModules();
    const focus = trigger?.matches('select') ? trigger.nextElementSibling : trigger;
    if (focus?.isConnected && focus.getClientRects().length) focus.focus();
  }
}
function renderTask() {
  const t = current();
  if (!t) return;
  const m = method(t),
    s = settings(t);
  renderModules();
  const scene=scenes.find(s=>s.methods.includes(t.methodId));if($('scene-select')&&scene){$('scene-select').value=scene.id;$('scene-select').title=scene.requirements;}
  const editing = t.methodId === 'develop';
  $('photo-editor').classList.toggle('hidden', !editing);
  for(const id of ['processing-parameter-title','algorithm-params','alignment-options'])$(id).classList.toggle('hidden',editing);
  if (editing) editor?.refresh();
  $('mask-overlay').classList.toggle('hidden', !editing);
  renderAstroInputs(t);
  $('workspace-method').textContent = m.title;
  $('bottom-summary').textContent=`${t.name} · ${t.items.filter(i=>i.included!==false).length} 张参与`;
  $('settings-title').firstChild.textContent = m.title;
  $('capture-title').textContent = m.title;
  $('capture-summary').textContent = m.subtitle;
  $('inspected-module').textContent = m.title;
  $('capture-tips').innerHTML = (m.tips || [])
    .map((text) => `<li>${escapeHTML(text)}</li>`)
    .join('');
  $('capture-checks').innerHTML = (m.check || [])
    .map((text) => `<p class="checkline">${escapeHTML(text)}</p>`)
    .join('');
  for (const [id, key] of [
    ['resolution', 'max_edge'],
    ['fps', 'fps'],
  ])
    $(id).value = s[key];
  for (const [id, key] of [
    ['auto-align', 'auto_align'],
    ['auto-crop', 'auto_crop'],
    ['size-match', 'size_match'],
  ])
    $(id).checked = s[key];
  for (const id of ['auto-align', 'auto-crop']) $(id).disabled = m.supports_registration === false;
  $('size-match').disabled = m.supports_size_matching === false;
  $('auto-crop').disabled = m.supports_registration === false || !s.auto_align;
  $('auto-crop').closest('label').title = !s.auto_align ? '开启自动对齐后可裁剪公共区域' : '';
  $('precision-notice').classList.toggle('hidden', t.methodId !== 'precision_average');
  $('fps-field').classList.toggle('hidden', !['timelapse', 'deflicker'].includes(t.methodId));
  let parameterBefore;
  parameterControls($('algorithm-params'), (schema[t.methodId] || []).filter(spec=>!spec.key.endsWith('_stage')), s.parameters, event => {
    if(event.phase==='begin')parameterBefore=structuredClone(s);
    if(event.phase==='commit'){
      const before=parameterBefore||{...structuredClone(s),parameters:{...s.parameters,[event.key]:event.before}};
      recordChange(t,'parameters',{methodId:t.methodId,settings:before},{methodId:t.methodId,settings:structuredClone(s)},'处理参数');parameterBefore=null;syncTask(t);preparation?.render();
    }
    persist();
    if (t.methodId === 'precision_average') renderCanvas();
  });
  renderPreflight();
  renderFilmstrip();
  renderCanvas();
  renderRunBar();
  renderLog();
  chooseTab('settings');
}
function renderAstroInputs(t){
  const root=$('astro-inputs');if(!root)return;root.classList.toggle('hidden',t.methodId!=='astro_stack');root.replaceChildren();if(t.methodId!=='astro_stack')return;
  const title=document.createElement('details');title.open=true;title.className='edit-section';title.innerHTML='<summary>天文素材角色</summary>';
  title.append(helpButton('银河序列使用亮场。深空需要亮场、匹配暗场、平场，以及偏置场或暗平场。自动识别读取 FITS 头和文件名；可逐项修正。'));
  const list=document.createElement('div');list.className='astro-roles';
  for(const item of t.items.filter(i=>i.included!==false)){
    const row=document.createElement('label');row.className='astro-role';const name=document.createElement('span');name.textContent=item.name;name.title=item.name;
    const role=document.createElement('select');role.setAttribute('aria-label',`${item.name} 校准角色`);
    for(const [v,l] of [['auto','自动识别'],['light','亮场'],['dark','暗场'],['flat','平场'],['bias','偏置场'],['darkflat','暗平场']])role.add(new Option(l,v));
    role.value=item.calibrationRole||'auto';role.onchange=()=>{item.calibrationRole=role.value;persist();};row.append(name,role);list.append(row);
  }title.append(list);root.append(title);
  const sky=editSnapshot(t).masks.find(m=>m.id===editState(t).maskId);
  if(sky){const button=document.createElement('button');button.textContent='采用当前局部选区作为天空';button.onclick=()=>{t.skyMask=structuredClone(sky);persist();toast('天空选区已保存');};title.append(button);}
  if(t.skyMask){const clear=document.createElement('button');clear.textContent='清除手工天空范围';clear.onclick=()=>{delete t.skyMask;persist();renderAstroInputs(t);};title.append(clear);}
}
function renderPreflight() {
  const t = current(),
    report = t?.preflight;
  const summary=$('import-summary'),error=!!report?.errors?.length;
  summary.title=t?.checking?'检查中…':error?'请调整素材':report?.ready?'素材检查通过':'查看素材检查';
  summary.classList.toggle('has-error',error);
  summary.disabled=!t?.items.length;
  $('inspected-count').textContent =
    `${t?.items.filter((i) => i.included !== false).length || 0} 张参与处理`;
  $('preflight').innerHTML = !report
    ? '<p>添加素材后自动检查；排除的照片不参与检查。</p>'
    : `<p class="${report.ready ? 'okay' : 'error'}">${report.ready ? '素材检查通过' : '请调整素材'}</p>` +
      [...(report.errors || []), ...(report.warnings || [])]
        .map((text) => `<p>${escapeHTML(text)}</p>`)
        .join('');
  preparation?.render();
}
function chooseTab(tab) {
  if(tab==='inspect'){panels.open('import-review');return;}
  if(tab==='capture'){panels.open('capture-reference');return;}
  $('tab-settings').classList.toggle('hidden',current()?.workflowStage!=='settings');
  if(current())current().panelTab='settings';
}
function renderRunBar() {
  const t = current();
  if (!t) return;
  let preparationError='';
  try{approvedPreparation(t,settings(t));}catch(e){preparationError=e.message;}
  const run = t.runs.findLast(r => runTool(r, t.methodId) === t.methodId),
    active = ACTIVE.has(run?.status);
  $('scene-analysis').textContent=t.result?.data?.analysis?.method===t.methodId ? [...t.result.data.analysis.reasons.map(r=>`${(schema[t.methodId]||[]).find(s=>s.key===r.parameter)?.label||r.parameter} ${t.result.data.analysis.parameters[r.parameter]??r.value} · ${r.manual_override?'采用手动值':r.reason}`),...t.result.data.analysis.warnings].join('\n') : '';
  $('analysis-details').classList.toggle('hidden',!$('scene-analysis').textContent);
  $('cancel-button').classList.toggle('hidden', !active);
  $('cancel-button').disabled = !!run?.cancelPending;
  $('cancel-button').textContent = run?.cancelPending ? '正在取消…' : '取消运行';
  $('job-progress').classList.toggle('hidden', !active);
  const progress = run?.info?.progress || '',
    match = progress.match(/(\d+)\/(\d+)/);
  $('job-progress').classList.toggle('determinate', !!match);
  $('job-progress').firstElementChild.style.width = match
    ? `${Math.min(100, (Number(match[1]) / Math.max(1, Number(match[2]))) * 100)}%`
    : '35%';
  const msg = t.submitting
    ? '正在保存本次运行…'
    : t.checking
      ? '正在检查素材…'
      : active
        ? `${run.snapshot?.taskName || t.name} · #${run.number} · ${progress || STATUS[run.status]}`
        : run?.status === 'failed'
          ? `${run.info?.error || '处理失败'} · 可在任务中心重试`
          : t.preflight?.ready
            ? preparationError || '素材检查通过'
            : t.preflight?.errors?.[0] || '添加素材后开始处理';
  status(msg, run?.status === 'failed');
  const stale=candidateStale(t,settings(t));
  $('save-button').disabled = !t.result?.data?.outputs?.length || !!candidateSpec(t) || stale;
  feedback?.update(t);
  workflow?.render(workspace.active);
  const action=workflowAction(t);
  $('process-button').textContent=action?.label||'检查当前阶段';$('process-button').disabled=!!action?.disabled;
  if(!active&&!t.submitting&&!t.checking){
    const stageMessages={align:'检查参考帧和对齐结果。',crop:'确认共同裁切范围。',inspect:stale?'设置已改变，请重新生成候选。':'等待人工确认。',result:stale?'当前显示上次成片。':'成品已就绪。'};
    if(t.workflowStage==='process'){
      const viewed=processRun(t),plan=processPlan(t.methodId,viewed,t);
      if(!ACTIVE.has(plan.status))status(plan.failed?viewed?.info?.error||plan.current:plan.awaitingReview?'候选已就绪，等待人工检查。':'处理已完成，等待查看结果。',plan.status==='failed');
    }
    if(stageMessages[t.workflowStage])status(stageMessages[t.workflowStage]);
    if(t.preparationReview?.busy)status(t.preparationReview.progress||'正在准备工作帧…');
  }
  candidateReview?.render();
}
function validateDraft(t) {
  const s = settings(t);
  for (const input of current()===t?document.querySelectorAll('[data-param]'):[]) {
    if (!input.checkValidity() || input.value === '') {
      input.reportValidity();
      input.focus();
      throw new Error('请调整标出的参数后再次处理');
    }
  }
  return structuredClone({...s, ...(t.methodId === 'develop' ? {edit_recipe: editSnapshot(t)} : {}),...(t.methodId==='astro_stack'?{astro_options:{roles:t.items.filter(i=>i.included!==false).map(i=>i.calibrationRole||'auto'),sky_mask:t.skyMask||null}}:{})});
}
async function submit() {
  const t = current();
  if (!t?.runBatch || t.checking || t.submitting || !t.preflight?.ready || ACTIVE.has(latestRun(t)?.status)) return;
  let draft;
  try {
    draft = previewSettings(t,validateDraft(t));
    if(needsPreparation(t,method(t),draft,!!t.preparationReview&&t.preparationReview.key!==preparationKey(t,draft)))throw new Error('请先确认对齐和裁切');
    approvedPreparation(t, draft);
  } catch (e) {
    toast(e.message);
    return;
  }
  t.submitting = true;
  renderRunBar();
  const snapshot = workspace.snapshot(t, draft, approvedPreparation(t, draft)||t.runBatch.batch_id);
  snapshot.workflowKey=workflowKey(t,settings(t));
  const number = (t.runs.at(-1)?.number || 0) + 1;
  try {
    const payload = {
      batch_id: snapshot.batch_id,
      method: snapshot.method,
      ...snapshot.settings,
      performance_mode: $('performance-mode').value,
      client_task_id: t.id,
      task_name: t.name,
      run_number: number,
    };
    const job=await endpoints.run(payload);
    const run = { id: job.job_id, number, status: 'queued', snapshot };
    t.runs.push(run);
    t.processRunId=run.id;
    t.workflowStage='process';if(current()===t)showStagePreview(null);
    watchers.set(run.id, { t, run });
    localSet(`photostudio.lastJob.${workspace.serverId || 'legacy'}`, run.id);
    log(t, `#${number} ${method(t).title} · 已提交`);
    renderTabs();
    refreshHistory();
    pollJobs();
    return run;
  } catch (e) {
    log(t, `提交失败：${e.message}`);
    toast(e.message);
    if (current() === t) status(e.message, true);
  } finally {
    t.submitting = false;
    if (current() === t) renderRunBar();
    persist();
  }
}
function applyJobUpdates(results) {
  let tabsChanged = false, completed = false, visibleChanged = false, connectionError = false, resultChanged = false, logged = false;
  for (const { watcher: { t, run }, info, error } of results) {
    visibleChanged ||= current() === t;
    if (error) {
      if (!run.connectionError) {
        run.connectionError = true;
        log(t, error.message, false);
        logged = true;
      }
      connectionError ||= current() === t;
      continue;
    }
    const old = run.info?.progress;
    tabsChanged ||= run.status !== info.status;
    run.info = info;
    recordRunProgress(run,info);
    run.status = info.status;
    run.connectionError = false;
    if (info.progress !== old) {
      log(t, `#${run.number} ${info.progress || STATUS[info.status]}`, false);
      logged = true;
    }
    if (!ACTIVE.has(info.status)) {
      watchers.delete(run.id);
      run.cancelPending = false;
      if (info.status === 'finished') {
        const visible = recordToolResult(t, run);
        const state=t.toolViews[runTool(run,t.methodId)];
        if(state.result?.runId===run.id){state.workflowStage='process';state.processRunId=run.id;}
        if(visible){t.workflowStage='process';t.processRunId=run.id;}
        if(run.experience==='example' && t.toolViews[runTool(run,t.methodId)]?.result?.runId===run.id){
          const state=t.toolViews[runTool(run,t.methodId)];
          Object.assign(state,{view:exampleResultView(run,info.result),compare:50,compareDirection:'vertical',zoom:'fit'});
          if(visible)Object.assign(t,{view:state.view,compare:50,compareDirection:'vertical',zoom:'fit'});
        }
        t.unread = current() !== t || !visible;
        if (current() === t && visible) {
          t.workflowStage='process';showStagePreview(null);
          resultChanged = true;
        }
        toast(
          `「${run.snapshot?.taskName || t.name}」#${run.number} ${processPlan(runTool(run,t.methodId),run,t).awaitingReview?'候选已就绪，等待检查':'已完成'}`,
          () => {
            restoreJob(run.id);
          },
          '查看过程',
        );
      } else
        toast(
          `「${t.name}」#${run.number} ${STATUS[info.status]}`,
          () => {
            panels.open('jobs', 'float');
            refreshHistory();
          },
          '查看记录',
        );
      hydrateRunLog(t,run);
      completed = true;
    }
  }
  if (resultChanged) renderCanvas();
  if (visibleChanged) {
    renderLog();
    renderRunBar();
    if (connectionError) status('连接暂时中断，正在重新连接…', true);
  }
  if (tabsChanged) renderTabs();
  else if (logged) persist();
  if (completed) { refreshHistory(); refreshCacheStatus(); }
}
async function cancelRun(run) {
  if (!run || !ACTIVE.has(run.status) || run.cancelPending) return;
  run.cancelPending = true;
  renderRunBar();
  try {
    await endpoints.cancel(run.id);
    pollJobs();
  } catch (e) {
    run.cancelPending = false;
    toast(e.message);
  }
  renderRunBar();
}
function restoreJob(id) { return taskRuns.restore(id); }
function retryJob(id) { return taskRuns.retry(id); }
function refreshHistory() { return taskRuns.refreshHistory(); }
function renderHistory() { taskRuns.renderHistory(); }
function releaseCanvas() {
  clearHold();
  canvasView.release();
  photoInformation.pause();
  editor?.release();
  editPreview?.release();
  $('preview-loading').classList.add('hidden');
  previewAsset=null;
  for (const id of ['base-image', 'result-image', 'edit-image', 'result-html']) setSrc($(id), '');
  const video = $('result-video');
  video.pause();
  video.removeAttribute('src');
  video.load();
  $('image-stage').style.transform = '';
}
function originalUrl(t, index = t.selected, edge = 2400, compare = false) {
  const snapshot = compare ? t.result?.snapshot : null,
    batch = compare ? snapshot?.batch_id : t.batch?.batch_id,
    id = snapshot?.method || t.methodId,
    s = snapshot?.settings || settings(t),
    item = (compare ? snapshot?.items : t.items)?.[index];
  if (!item) return '';
  const linear =
    id === 'precision_average' &&
    (/\.(nef|nrw|cr2|cr3|arw|dng|raf|orf|rw2|pef)$/i.test(item?.name || '') ||
      s.parameters?.tiff_linear === 'on');
  return item?.assetId
    ? endpoints.assetPreview(item.assetId, edge, linear)
    : batch ? endpoints.preview(batch, index, edge, linear) : '';
}
function renderCanvas() {
  const t = current();
  if (!t) return;
  const mediaInfo=resultMedia(t.result?.data,t.methodId,t.resultViewer);
  const kind = mediaInfo.kind,
    outputs = t.result?.data?.outputs || [];
  const original=originalUrl(t), hasOriginal=!!original, hasResult=kind!=='none';
  const editing=t.methodId==='develop';
  const resultItems=t.result?.snapshot?.items||[];
  const snapshotIndex=resultItems.findIndex(item=>item.assetId===t.items[t.selected]?.assetId);
  const prepared=t.result?.data?.preparation||t.result?.data?.focus_confirmation?.preparation;
  const preparedReference=prepared?.review_id&&/^[a-f0-9]{16}$/.test(prepared.review_id)&&
    !t.result?.snapshot?.confirmation?.rect;
  const unmapped=['panorama','channel_align','registration'].includes(t.methodId)||
    (!!t.result?.snapshot?.confirmation?.rect&&!preparedReference);
  const resultOriginal=kind==='image'&&!unmapped
    ? preparedReference ? `/outputs/${prepared.review_id}/crop_preview.png` : originalUrl(t,snapshotIndex,2400,true)
    : '';
  const compareEdit=editing&&hasOriginal&&t.workflowStage!=='result';
  const canCompare=!!(compareEdit||resultOriginal);
  if ((t.view==='result'&&!hasResult)||(t.view==='compare'&&!canCompare)) t.view='original';
  const canHold=!stagePreview&&(t.view==='original'?(editing?hasOriginal:hasOriginal&&kind==='image')
    : t.view==='result'?!!resultOriginal:canCompare);
  if(!canHold)clearHold();
  const held=holdingView?.task===t;
  const view=held?(t.view==='original'&&!editing?'result':'source'):t.view;
  const compare=view==='compare', liveCompare=compare&&compareEdit;
  const adjusted=view==='original'&&editing&&hasOriginal;
  const showEdit=adjusted||liveCompare;
  const sourceForResult=(compare&&!liveCompare)||(held&&t.view==='result')||(held&&t.view==='compare'&&!compareEdit);
  const before=sourceForResult&&t.result?.snapshot?.method==='registration'
    ? outputs.find(o=>o.name==='before_overlay.png') : null;
  const media=view==='result'&&['video','html','selection'].includes(kind);
  canvasView.setMode(media?'media':view==='result'?'result':compare?'compare':adjusted?'adjusted':'original');
  $('empty').classList.toggle('hidden', hasOriginal || hasResult);
  $('empty').querySelector('h1').textContent=t.methodId==='colmap3d'?'导入拍摄视角':method(t)?.min===1?'打开照片':'打开照片序列';
  $('viewer').classList.toggle('hidden', !hasOriginal && !hasResult);
  setSrc($('base-image'),before?.url||(sourceForResult?resultOriginal||original:original));
  const asset=editing?t.items[t.selected]?.assetId:null;
  if(previewAsset!==asset){previewAsset=asset;setSrc($('edit-image'),'');}
  const image=mediaInfo.image;
  const video=kind==='video'?mediaInfo.primary:null,html=kind==='html'?mediaInfo.primary:null;
  const showResultImage=kind==='image'&&(view==='result'||compare&&!liveCompare);
  setSrc($('result-image'),kind==='image'?image?.url:'');
  $('drop-target').classList.toggle('showing-media', media);
  if (!media) {
    $('result-video').pause();
    setSrc($('result-video'), '');
    setSrc($('result-html'), '');
  } else {
    setSrc($('result-video'), kind === 'video' ? video.url : '');
    setSrc($('result-html'), kind === 'html' ? html.url : '');
  }
  $('image-stage').classList.toggle('hidden', media);
  $('overlay').classList.toggle('hidden',!showResultImage&&!showEdit);
  $('overlay').classList.toggle('edit-overlay',showEdit);
  $('result-image').classList.toggle('hidden',!showResultImage);
  $('edit-image').classList.toggle('hidden',!showEdit||!$('edit-image').hasAttribute('src'));
  $('image-stage').classList.toggle('temporarily-comparing',held);
  $('mask-overlay').classList.toggle('hide-mask',!adjusted);
  for (const id of ['compare-line', 'compare-labels'])
    $(id).classList.toggle('hidden', !compare);
  $('compare-labels').lastElementChild.textContent=liveCompare?'当前调整':'处理结果';
  $('compare-labels').firstElementChild.textContent=!liveCompare&&preparedReference?'对齐参考':'原图';
  $('result-video').classList.toggle('hidden', !media || kind !== 'video');
  $('result-html').classList.toggle('hidden', !media || kind !== 'html');
  document.querySelectorAll('[data-view]').forEach((b) => {
    b.classList.toggle('active', b.dataset.view === t.view);
    b.setAttribute('aria-pressed', String(b.dataset.view === t.view));
    if(b.dataset.view==='original')b.textContent=editing?'调整':'原图';
    b.disabled=b.dataset.view==='compare'?!canCompare:b.dataset.view==='result'?!hasResult:!hasOriginal;
  });
  const split=t.view==='compare',direction=$('compare-direction');
  $('compare-options').classList.toggle('hidden',!split);
  direction.setAttribute('aria-pressed',String(t.compareDirection==='horizontal'));
  direction.title=t.compareDirection==='horizontal'?'切换为左右分屏':'切换为上下分屏';
  direction.setAttribute('aria-label',direction.title);
  $('compare-swap').title=t.compareDirection==='horizontal'?'交换上下':'交换左右';
  $('compare-swap').setAttribute('aria-label',$('compare-swap').title);
  const hold=$('hold-result');
  hold.disabled=!canHold;
  const holdLabel=t.view==='original'&&!editing?'按住查看结果':'按住查看原图';
  hold.title=holdLabel;hold.setAttribute('aria-label',holdLabel);hold.classList.toggle('holding',held);
  applyCompare();
  $('document-title').textContent =
    t.view === 'original'||(t.view==='compare'&&compareEdit)
      ? t.items[t.selected]?.name || '未添加素材'
      : `${t.result?.name || '处理结果'} · #${t.runs.find((r) => r.id === t.result?.runId)?.number || 1}`;
  const stale=candidateStale(t,settings(t));
  resultPanel.render(t, kind, stale);selectionResult?.render(t);
  $('canvas-note').textContent =
    held?(view==='source'?'正在查看原图':'正在查看结果')
    : compare
      ? '拖动分界线比较'
      : view === 'original'
        ? (editing?'调整预览':'原图预览')
        : `运行结果 · ${t.result?.snapshot?.taskName || t.name}`;
  for (const id of ['zoom-fit', 'zoom-out', 'zoom-in', 'zoom-actual'])
    $(id).disabled = media || (!hasOriginal && !hasResult);
  updateViewport();
  scheduleHistogram();
  editor?.paintOverlay();
  if(showEdit)scheduleEditPreview(t,false);
  renderPhotoInformation();
  $('save-button').disabled = !outputs.length || !!candidateSpec(t) || stale;
  if(!['align','crop','inspect'].includes(t.workflowStage))showStagePreview(null);
  else if(stagePreview)showStagePreview(stagePreview);
  workflow?.render(workspace.active);candidateReview?.render();
}
async function refineResult(t) {
  try {
    const response = await fetch(`/api/jobs/${t.result.runId}/edit-source`, { method: 'POST' });
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail);
    const task = workspace.create(`${t.name} · 精修`);
    task.methodId = 'develop'; activate(task.id);
    await appendTask(task.id, [data.item.id]);
    chooseTab('settings'); panels.open('parameters');
  } catch (error) { toast(error.message); }
}
function scheduleEditPreview(t, fast) {
  editPreview?.schedule(t, fast);
}
function setView(view) {
  const t = current();
  if (!t||stagePreview) return;
  clearHold();
  if(view==='original'&&t.methodId==='develop'&&t.workflowStage==='result'){
    t.workflowStage='settings';stageChanged(t);return;
  }
  t.view = view;
  renderCanvas();
  persist();
}
function startHold(input){
  const task=current();
  if(!task||holdingView||$('hold-result').disabled||stagePreview||workflow?.context)return false;
  holdingView={task,input};
  renderCanvas();
  return true;
}
function clearHold(){
  if(!holdingView)return false;
  const {input}=holdingView,button=$('hold-result');
  holdingView=null;
  button.classList.remove('holding');
  if(typeof input==='number'&&button.hasPointerCapture(input))button.releasePointerCapture(input);
  return true;
}
function endHold(input){
  if(holdingView&&(input===undefined||holdingView.input===input)&&clearHold()&&current())renderCanvas();
}
function renderPhotoInformation() {
  const t = current(),
    item = t?.items[t.selected];
  photoInformation.render(t);
  if (!item) {
    const histogram = $('histogram');
    histogram.getContext('2d').clearRect(0, 0, histogram.width, histogram.height);
  }
}
function visibleSequence(t){return t?.items.filter(i=>sequenceMatches(i,t.sequenceFilter||'all',t.sequenceQuery||''))||[];}
async function annotateSequence(changes){
  const t=current();if(!t||t.historyBusy)return;const items=t.items.filter(i=>sequenceSelection.has(i.id));if(!items.length&&t.items[t.selected])items.push(t.items[t.selected]);if(!items.length)return;
  const keys=Object.keys(changes),snapshot=i=>({id:i.assetId,...Object.fromEntries(keys.map(k=>[k,structuredClone(i[k]??({rating:0,flag:'',tags:[]}[k]))]))});
  annotationQueue=annotationQueue.then(async()=>{
    const before=items.map(snapshot);
    try{const result=await endpoints.annotateAssets(items.map(i=>i.assetId),changes);applyAnnotations(result.items);recordChange(t,'annotations',before,result.items.map(a=>({id:a.id,...Object.fromEntries(keys.map(k=>[k,a[k]]))})),'素材标记');if(current()===t)renderFilmstrip();persist();}
    catch(e){toast(e.message);}
  });return annotationQueue;
}
function applyAnnotations(assets) { applyAssetAnnotations(workspace.tasks, assets); }
function updateHistoryControls(){const t=current(),h=t?taskHistory(t):{past:[],future:[]};for(const [id,entries,prefix] of [['undo-action',h.past,'撤销'],['redo-action',h.future,'重做']]){const b=$(id);if(!b)continue;b.disabled=!entries.length||!!t?.historyBusy;b.title=`${prefix}${entries.at(-1)?.label?' · '+entries.at(-1).label:''}（${MOD}${id==='redo-action'?' Shift':''} Z）`;}}
async function undoTask(redo=false){
  const t=current();if(!t||t.historyBusy)return;await annotationQueue;if(current()!==t||t.historyBusy)return;const entry=pendingChange(t,redo);if(!entry)return;
  t.historyBusy=true;updateHistoryControls();const value=structuredClone(redo?entry.after:entry.before);
  try{
    if(entry.kind==='annotations'){
      // Group equal changes: a 600-photo rating undo usually needs one write.
      const groups=new Map(),applied=[];
      for(const asset of value){const {id,...changes}=asset,key=JSON.stringify(changes);if(!groups.has(key))groups.set(key,{ids:[],changes});groups.get(key).ids.push(id);}
      try{for(const group of groups.values()){await endpoints.annotateAssets(group.ids,group.changes);applied.push(...group.ids);}}
      catch(error){const previous=redo?entry.before:entry.after;for(const id of applied){const {id:assetId,...changes}=previous.find(a=>a.id===id);await endpoints.annotateAssets([assetId],changes);}throw error;}
      applyAnnotations(value);
    }else if(entry.kind==='sequence'){
      const annotations=new Map(workspace.tasks.flatMap(task=>task.items.map(i=>[i.assetId,{rating:i.rating,flag:i.flag,tags:i.tags}])));
      t.items=value.items.map(i=>({...i,...annotations.get(i.assetId)}));t.selected=Math.max(0,t.items.findIndex(i=>i.id===value.selected));
      if(current()===t)sequenceSelection=new Set([...sequenceSelection].filter(id=>t.items.some(i=>i.id===id)));await syncTask(t);
    }else if(entry.kind==='recipe'){if(!redo)entry.after=editSnapshot(t);editState(t).recipe=value;editState(t).revision++;}
    else if(entry.kind==='parameters'){t.drafts[value.methodId]=value.settings;}
    finishHistory(t,entry,redo);
    if(current()===t){renderTask();if(t.methodId==='develop')scheduleEditPreview(t,false);}
    persist();await flushWorkspace(workspace);
  }catch(e){toast(e.message);}finally{t.historyBusy=false;updateHistoryControls();}
}
async function saveTask(t){const previous={savedCheckpoint:t.savedCheckpoint,savedAt:t.savedAt,explicitSaved:t.explicitSaved};saveCheckpoint(t);try{await flushWorkspace(workspace);$('save-status').textContent='已保存';renderTabs();toast('任务已保存');return true;}catch(e){Object.assign(t,previous);toast('任务保存失败，请检查浏览器存储');return false;}}
async function closeTask(id){
  const t=workspace.tasks.find(t=>t.id===id);if(!t)return;
  let discard=false;
  if(hasDraftChanges(t)){
    const dialog=$('close-task-dialog');if(dialog.open)return;
    $('close-task-copy').textContent=t.name;
    const choice=await new Promise(resolve=>{dialog.onclose=()=>resolve(dialog.returnValue);$('close-task-cancel').onclick=()=>dialog.close('cancel');$('close-task-discard').onclick=()=>dialog.close('discard');$('close-task-save').onclick=()=>dialog.close('save');dialog.showModal();$('close-task-save').focus();});
    if(choice==='cancel'||!choice)return;
    if(choice==='save'){if(!await saveTask(t))return;}
    else discard=true;
  }
  const tasks=[...workspace.tasks],previous=structuredClone(t),active=workspace.active;
  closeDocument(workspace,t,discard);
  try{await flushWorkspace(workspace);if(mountedActive===id)activate(workspace.active);else renderTabs();}
  catch{workspace.tasks=tasks;workspace.active=active;Object.assign(t,previous);toast('关闭状态保存失败，任务仍然保留');renderTabs();}
}
function renderSavedTasks() {
  taskRuns.renderSavedTasks();
}
function renderFilmstrip() {
  const t = current();
  if (!t) return;
  t.selected = Math.max(0, Math.min(t.selected, t.items.length - 1));
  $('asset-count').textContent = t.items.length;
  const included = t.items.filter(item => item.included !== false).length;
  $('batch-state').textContent = `${included} 张参与`;
  if(!importing)$('bottom-summary').textContent=`${t.name} · ${translate(`${included} 张参与`)}`;
  $('photo-position').textContent = t.items.length
    ? `${t.selected + 1} / ${t.items.length}`
    : '— / —';
  $('sequence-filter').value=t.sequenceFilter||'all';
  if(document.activeElement!==$('sequence-search'))$('sequence-search').value=t.sequenceQuery||'';
  const entries = sequenceEntries(t), visible = entries.map(entry => entry.item);
  $('sequence-visible').textContent = `${visible.length} / ${t.items.length}`;
  renderSequenceStrip($('filmstrip'), entries, t.selected, sequenceSelection, t.items.length);
  $('previous-photo').disabled = t.selected <= 0;
  $('next-photo').disabled = t.selected >= t.items.length - 1;
  for (const id of ['include-sequence', 'remove-sequence', 'sequence-left', 'sequence-right'])
    $(id).disabled = !t.items.length;
  $('select-sequence').checked = !!visible.length && visible.every(i=>sequenceSelection.has(i.id));
  $('select-sequence').indeterminate = visible.some(i=>sequenceSelection.has(i.id))&&!$('select-sequence').checked;
  const selected=t.items.filter(i=>sequenceSelection.has(i.id)),targets=selected.length?selected:[t.items[t.selected]].filter(Boolean);
  const ratings=new Set(targets.map(i=>i.rating||0)),flags=new Set(targets.map(i=>i.flag||'')),rating=ratings.size===1?[...ratings][0]:-1;
  $('sequence-rating').querySelectorAll('button').forEach(b=>{b.disabled=!targets.length;b.classList.toggle('filled',Number(b.dataset.rating)<=rating&&rating>0);b.setAttribute('aria-pressed',String(Number(b.dataset.rating)===rating));});
  $('sequence-rating').classList.toggle('mixed',ratings.size>1);
  $('sequence-flag').querySelectorAll('button').forEach(b=>{b.disabled=!targets.length;b.setAttribute('aria-pressed',String(flags.size===1&&flags.has(b.dataset.flag)));});
  $('sequence-tags').disabled=!targets.length;
  updateHistoryControls();
}
function selectPhoto(index, event) {
  const t = current();
  if (!t || index < 0 || index >= t.items.length) return;
  if(!event){const direction=index<t.selected?-1:1;while(index>=0&&index<t.items.length&&!sequenceMatches(t.items[index],t.sequenceFilter||'all',t.sequenceQuery||''))index+=direction;if(index<0||index>=t.items.length)return;}
  const item = t.items[index];
  if (event?.shiftKey) {
    for (const it of t.items.slice(
      Math.min(sequenceAnchor, index),
      Math.max(sequenceAnchor, index) + 1,
    ))
      sequenceSelection.add(it.id);
  } else if (event?.metaKey || event?.ctrlKey) {
    sequenceSelection.has(item.id)
      ? sequenceSelection.delete(item.id)
      : sequenceSelection.add(item.id);
  } else {
    sequenceSelection.clear();
    sequenceSelection.add(item.id);
    sequenceAnchor = index;
  }
  if(t.selected!==index)clearHold();
  t.selected = index;
  t.zoom = 'fit';
  t.pan = { x: 0, y: 0 };
  t.view = 'original';
  renderFilmstrip();
  renderCanvas();
  $('filmstrip')
    .querySelector(`[data-index="${index}"]`)
    ?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
  persist();
}
async function editSequence(action, direction) {
  const t = current();
  if (!t) return;
  const before = sequenceSnapshot(t),
    selected = t.items.filter((i) => sequenceSelection.has(i.id));
  if (!selected.length&&t.items[t.selected])selected.push(t.items[t.selected]);
  if (!selected.length) return;
  const selectedIds=new Set(selected.map(i=>i.id));
  const currentId=t.items[t.selected]?.id;
  if (action === 'remove') t.items = t.items.filter((i) => !selectedIds.has(i.id));
  t.selected=Math.max(0,t.items.findIndex(i=>i.id===currentId));
  if (action === 'include') {
    const include = selected.some((i) => i.included === false);
    for (const i of selected) i.included = include;
  }
  if (action === 'move') {
    const indexes = t.items
      .map((i, n) => (selectedIds.has(i.id) ? n : -1))
      .filter((n) => n >= 0);
    if (direction > 0) indexes.reverse();
    for (const i of indexes) {
      const next = i + direction;
      if (next >= 0 && next < t.items.length && !selectedIds.has(t.items[next].id))
        [t.items[i], t.items[next]] = [t.items[next], t.items[i]];
    }
  }
  t.selected=Math.max(0,t.items.findIndex(i=>i.id===currentId));
  log(
    t,
    action === 'remove'
      ? '已移出所选素材'
      : action === 'include'
        ? '已更新素材参与状态'
        : '已调整素材顺序',
  );
  renderFilmstrip();
  renderCanvas();
  recordChange(t,'sequence',before,sequenceSnapshot(t),action==='remove'?'移出任务':action==='include'?'参与状态':'素材顺序');
  const entry=pendingChange(t);
  await syncTask(t);
  toast(action==='remove'?'已移出任务，图库中仍可使用':'素材序列已更新',()=>{if(current()===t&&pendingChange(t)===entry)undoTask();else toast('请使用撤销逐步恢复');},'撤销');
  persist();
}
const prefersDark = matchMedia('(prefers-color-scheme: dark)');
function applyTheme(value) {
  const chosen = ['dark', 'light', 'system'].includes(value) ? value : 'dark';
  $('theme-select').value = chosen;
  document.documentElement.dataset.theme =
    chosen === 'system' ? (prefersDark.matches ? 'dark' : 'light') : chosen;
  localSet('photostudio.theme', chosen);
  scheduleHistogram();
}
function refreshPerformanceHint() {
  if (!devicePerformance) return;
  const mode = $('performance-mode').value;
  $('performance-hint').textContent =
    devicePerformance.thread_control_supported === false
      ? 'OpenCV CPU · 计算线程由系统调度。降低输出尺寸可减少内存用量。'
      : `OpenCV CPU · ${devicePerformance.profiles?.[mode]?.threads || 1} 个目标线程。任务按提交顺序执行。`;
}
async function refreshCacheStatus() {
  try {
    const d = await endpoints.cacheStatus();
    $('cache-information').textContent =
      `解码 ${d.decoded8?.frames || 0} 帧 · ${(Number(d.decoded8?.bytes || 0) / 1024 ** 2).toFixed(1)} MiB；高位深 ${d.linear16?.frames || 0} 帧。`;
  } catch (e) {
    $('cache-information').textContent = e.message;
  }
}
function taskMenu(id, anchor) {
  const task = workspace.tasks.find(t => t.id === id);
  if (!task) return;
  openTaskMenu(anchor, [
    [
      '重命名',
      async () => {
        const name = await askName('重命名任务', task.name);
        if (name) {
          task.name = name;
          task.autoNamed = false;
          renderTabs();
        }
      },
    ],
    ['保存任务',()=>saveTask(task)],
    ['复制任务', () => createTask([], task)],
    [
      '向左移动',
      () => {
        const list = workspace.tasks.filter((t) => !t.closed),
          i = list.indexOf(task);
        if (i > 0) workspace.reorder(id, list[i - 1].id);
        renderTabs();
      },
    ],
    [
      '向右移动',
      () => {
        const list = workspace.tasks.filter((t) => !t.closed),
          i = list.indexOf(task);
        if (i < list.length - 1) workspace.reorder(list[i + 1].id, id);
        renderTabs();
      },
    ],
    [
      '关闭任务',
      () => {
        closeTask(id);
      },
    ],
  ]);
}
function keyboard(e) {
  if(e.defaultPrevented||document.querySelector('.modal-panel:not(.hidden),dialog[open]')||e.target.closest('[role="combobox"],[role="listbox"]'))return;
  const key = e.key.toLowerCase();
  if((e.metaKey||e.ctrlKey)&&['s','w'].includes(key)&&current()&&!e.target.closest('dialog')){e.preventDefault();key==='s'?saveTask(current()):closeTask(current().id);return;}
  if((e.metaKey||e.ctrlKey)&&(key==='z'||key==='y')&&!e.target.closest('input,textarea,[contenteditable]')&&(current()||workspace.active==='library')){e.preventDefault();const redo=key==='y'||e.shiftKey;current()?undoTask(redo):library.undo(redo);return;}
  if ((e.metaKey || e.ctrlKey) && ['o', 't', 'enter'].includes(key)) {
    e.preventDefault();
    if (key === 'o') $('file-input').click();
    else if (key === 't') workflow.open({previous:workspace.active});
    else if (current()&&!workflow.context) performPrimary(e);
    return;
  }
  if (key === 'escape') {
    $('panels-menu').classList.add('hidden');
    $('panels-button').setAttribute('aria-expanded', 'false');
    return;
  }
  if(workflow?.context)return;
  if (e.altKey && ['arrowleft', 'arrowright'].includes(key)) {
    e.preventDefault();
    const ids = ['library','jobs', ...workspace.tasks.filter((t) => !t.closed).map((t) => t.id)],
      index = ids.indexOf(workspace.active);
    activate(ids[(index + (key === 'arrowright' ? 1 : -1) + ids.length) % ids.length]);
    return;
  }
  if (
    e.target.closest('input,select,textarea,dialog,[contenteditable="true"]') ||
    e.metaKey ||
    e.ctrlKey ||
    e.altKey ||
    !current()
  )
    return;
  if(/^[0-5]$/.test(key)){e.preventDefault();annotateSequence({rating:Number(key)});return;}
  if(['p','x','u'].includes(key)){e.preventDefault();annotateSequence({flag:{p:'pick',x:'reject',u:''}[key]});return;}
  if(key==='delete'||key==='backspace'){e.preventDefault();editSequence('remove');return;}
  if(key==='\\'){e.preventDefault();if(!e.repeat)startHold(key);return;}
  if (key === '/') {
    e.preventDefault();
    workflow.open({source:current(),previous:workspace.active});
  }
  if(key==='l'){e.preventDefault();workflow.open({source:current(),previous:workspace.active});}
  if (key === 'arrowleft') {
    e.preventDefault();
    selectPhoto(current().selected - 1);
  }
  if (key === 'arrowright') {
    e.preventDefault();
    selectPhoto(current().selected + 1);
  }
  if (key === 'f') zoom('fit');

  if (key === '+' || key === '=') stepZoom(1);
  if (key === '-') stepZoom(-1);
}
function setup() {
  $('library-tab').onclick = () => activate('library');
  $('jobs-tab').onclick=()=>activate('jobs');
  $('jobs-back').onclick=()=>activate(lastTaskId||'library');
  $('import-summary').onclick=()=>panels.open('import-review');
  $('module-reference').onclick=()=>panels.open('capture-reference');
  const jobsTabs=document.querySelector('.jobs-views');
  jobsTabs.removeAttribute('role');jobsTabs.removeAttribute('aria-label');
  const jobsSegments=mountJobsSegments(jobsTabs,view=>{
    jobsView=view;jobsSegments.render(view);
    $('recent-jobs').classList.toggle('hidden',view!=='runs');$('saved-tasks').classList.toggle('hidden',view!=='drafts');
    $('jobs-page').dataset.view=view;renderSavedTasks();
  });
  jobsSegments.render(jobsView);
  new MutationObserver(()=>jobsSegments.render(jobsView)).observe(document.documentElement,{attributes:true,attributeFilter:['data-theme']});
  $('job-search').oninput=()=>renderHistory();
  $('saved-tasks').onclick=e=>{const b=e.target.closest('[data-open-saved]');if(b){workspace.reopen(b.dataset.openSaved);mountedActive=null;activate(b.dataset.openSaved);}};
  $('brand').onclick = () => activate('library');
  $('new-task').onclick = () => workflow.open({previous:workspace.active});
  $('task-tabs').onclick = (e) => {
    const target = e.target.closest('[data-activate],[data-close],[data-task-menu]');
    if (!target) return;
    if (target.dataset.activate) activate(target.dataset.activate);
    if (target.dataset.close) {
      closeTask(target.dataset.close);
    }
    if (target.dataset.taskMenu) taskMenu(target.dataset.taskMenu, target);
  };
  $('task-tabs').ondblclick = (e) => {
    const tab = e.target.closest('[data-task]');
    if (tab) taskMenu(tab.dataset.task, tab.querySelector('.tab-options'));
  };
  $('task-tabs').onkeydown = (e) => {
    if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(e.key)) return;
    const tabs = [...$('task-tabs').querySelectorAll('[role="tab"]')],
      i = tabs.indexOf(e.target);
    if (i < 0) return;
    e.preventDefault();
    e.stopPropagation();
    const b =
      tabs[
        e.key === 'Home'
          ? 0
          : e.key === 'End'
            ? tabs.length - 1
            : (i + (e.key === 'ArrowRight' ? 1 : -1) + tabs.length) % tabs.length
      ];
    activate(b.dataset.activate);
    $('task-tabs').querySelector(`[data-activate="${b.dataset.activate}"]`)?.focus();
  };
  let draggedTab;
  $('task-tabs').ondragstart = (e) => {
    draggedTab = e.target.closest('[data-task]')?.dataset.task;
    e.dataTransfer.setData('text/plain', draggedTab || '');
  };
  $('task-tabs').ondragover = (e) => e.preventDefault();
  $('task-tabs').ondrop = (e) => {
    e.preventDefault();
    const target = e.target.closest('[data-task]')?.dataset.task;
    if (draggedTab && target) {
      workspace.reorder(draggedTab, target);
      renderTabs();
    }
    draggedTab = null;
  };
  $('file-input').onchange = (e) => importFiles([...e.target.files]);
  for (const id of ['import-button', 'empty-import']) $(id).onclick = () => $('file-input').click();
  const drop = $('drop-target');
  drop.ondragover = (e) => {
    if (e.dataTransfer.types.includes('Files')) {
      e.preventDefault();
      drop.classList.add('dragging');
    }
  };
  drop.ondragleave = () => drop.classList.remove('dragging');
  drop.ondrop = (e) => {
    e.preventDefault();
    drop.classList.remove('dragging');
    importFiles([...e.dataTransfer.files]);
  };
  $('module-search').oninput = (e) => {
    query = e.target.value.trim().toLowerCase();
    renderModules();
  };
  $('sidebar-collapse').onclick=()=>setSidebar(true,true);
  $('sidebar-expand').onclick=()=>setSidebar(false,true);
  addEventListener('resize',()=>finishSpring($('task-page')));
  document.querySelector('.sidebar-rail').onclick=e=>{const b=e.target.closest('[data-quick-method]');if(b)selectModule(b.dataset.quickMethod,b);};
  $('modules').addEventListener('toggle',e=>{if(!e.target.matches('.module-group'))return;workspace.navigation.groups??={};workspace.navigation.groups[e.target.dataset.group]=e.target.open;persist();},true);
  $('modules').onclick = (e) => {
    const b = e.target.closest('[data-method]');
    if (b) selectModule(b.dataset.method,b);
  };
  $('inspector-tabs').onclick = (e) => {
    const b = e.target.closest('[data-tab]');
    if (b) chooseTab(b.dataset.tab);
  };
  $('view-switch').onclick = (e) => {
    const b = e.target.closest('[data-view]');
    if (b && !b.disabled) setView(b.dataset.view);
  };
  for (const [id, key] of [
    ['resolution', 'max_edge'],
    ['fps', 'fps'],
  ])
    $(id).onchange = (e) => {
      const t = current();
      if (t) {
        const before={methodId:t.methodId,settings:structuredClone(settings(t))};
        settings(t)[key] = Number(e.target.value);
        preparation?.render();renderRunBar();
        recordChange(t,'parameters',before,{methodId:t.methodId,settings:structuredClone(settings(t))},'处理参数');
        persist();
      }
    };
  for (const [id, key] of [
    ['auto-align', 'auto_align'],
    ['auto-crop', 'auto_crop'],
    ['size-match', 'size_match'],
  ])
    $(id).onchange = (e) => {
      const t = current();
      if (t) {
        const before={methodId:t.methodId,settings:structuredClone(settings(t))};
        settings(t)[key] = e.target.checked;
        preparation?.render();renderRunBar();
        recordChange(t,'parameters',before,{methodId:t.methodId,settings:structuredClone(settings(t))},'处理参数');
        $('auto-crop').disabled =
          !settings(t).auto_align || method(t).supports_registration === false;
        persist();
      }
    };
  $('reset-parameters').onclick = () => {
    const t = current();
    if (!t) return;
    const before={methodId:t.methodId,settings:structuredClone(settings(t))};
    settings(t).parameters = Object.fromEntries(
      (schema[t.methodId] || []).map((s) => [s.key, s.default]),
    );
    recordChange(t,'parameters',before,{methodId:t.methodId,settings:structuredClone(settings(t))},'处理参数');
    renderTask();
    toast('已恢复推荐参数');
    persist();
  };
  $('compare-direction').onclick=()=>{
    const task=current();if(!task)return;
    task.compareDirection=task.compareDirection==='horizontal'?'vertical':'horizontal';
    renderCanvas();persist();
  };
  $('compare-swap').onclick=()=>{const task=current();if(!task)return;task.compareSwapped=!task.compareSwapped;applyCompare();persist();};
  const holdButton=$('hold-result');
  holdButton.onpointerdown=e=>{
    if(e.button!==0||!e.isPrimary||!startHold(e.pointerId))return;
    e.preventDefault();holdButton.setPointerCapture(e.pointerId);
  };
  for(const event of ['pointerup','pointercancel','lostpointercapture'])holdButton.addEventListener(event,e=>endHold(e.pointerId));
  holdButton.onkeydown=e=>{
    if(![' ','Enter'].includes(e.key)||e.metaKey||e.ctrlKey||e.altKey)return;
    e.preventDefault();if(!e.repeat)startHold(e.key);
  };
  holdButton.onblur=()=>{if([' ','Enter'].includes(holdingView?.input))endHold();};
  addEventListener('blur',()=>endHold());
  document.addEventListener('studio-overlay',()=>endHold());
  document.addEventListener('keydown',e=>{if(e.key==='Escape'&&holdingView){e.preventDefault();endHold();}},true);
  document.addEventListener('keyup',e=>endHold(e.key));
  $('previous-photo').onclick = () => selectPhoto(current()?.selected - 1);
  $('next-photo').onclick = () => selectPhoto(current()?.selected + 1);
  $('filmstrip').onclick = (e) => {
    const item = e.target.closest('[data-index]');
    if (!item) return;
    const t = current(),
      index = Number(item.dataset.index);
    if(e.target.closest('[data-thumb-flag]')){sequenceSelection=new Set([t.items[index].id]);annotateSequence({flag:t.items[index].flag==='pick'?'':'pick'});return;}
    if (e.target.matches('input')) {
      const id = t.items[index].id;
      e.target.checked ? sequenceSelection.add(id) : sequenceSelection.delete(id);
      renderFilmstrip();
    } else selectPhoto(index, e);
  };
  $('select-sequence').onchange = (e) => {
    sequenceSelection = new Set(e.target.checked ? visibleSequence(current()).map((i) => i.id) : []);
    renderFilmstrip();
  };
  $('include-sequence').onclick = () => editSequence('include');
  $('remove-sequence').onclick = () => editSequence('remove');
  $('sequence-left').onclick = () => editSequence('move', -1);
  $('sequence-right').onclick = () => editSequence('move', 1);
  for(let rating=1;rating<=5;rating++){const b=document.createElement('button');b.dataset.rating=rating;b.innerHTML=icon('star');b.title=`${rating} 星（${rating}），再次点击清除`;b.setAttribute('aria-label',`${rating} 星`);b.onclick=()=>annotateSequence({rating:b.getAttribute('aria-pressed')==='true'?0:rating});$('sequence-rating').append(b);}
  $('sequence-flag').onclick=e=>{const b=e.target.closest('[data-flag]');if(b)annotateSequence({flag:b.dataset.flag});};
  setupAnchoredPopover($('sequence-tools'),$('sequence-more'));
  document.addEventListener('keydown',e=>{if(e.key==='Escape'&&$('sequence-tools').matches(':popover-open')&&!document.querySelector('.select-listbox')){e.preventDefault();e.stopPropagation();$('sequence-tools').hidePopover();$('sequence-more').focus();}},true);
  $('sequence-tags').onclick=async()=>{const t=current(),first=t?.items.find(i=>sequenceSelection.has(i.id))||t?.items[t.selected];const tags=await askName('素材标签 · 逗号分隔',(first?.tags||[]).join(', '));if(tags!==null)annotateSequence({tags:[...new Set(tags.split(/[,，]/).map(s=>s.trim()).filter(Boolean))]});};
  $('sequence-filter').onchange=e=>{current().sequenceFilter=e.target.value;renderFilmstrip();persist();};
  $('sequence-search').oninput=e=>{current().sequenceQuery=e.target.value;renderFilmstrip();persist();};
  $('sequence-sort').onchange=e=>{const t=current();if(e.target.value==='manual')return;const before=sequenceSnapshot(t),selected=t.items[t.selected]?.id;t.items.sort(e.target.value==='rating'?(a,b)=>(b.rating||0)-(a.rating||0)||a.name.localeCompare(b.name,undefined,{numeric:true}):(a,b)=>a.name.localeCompare(b.name,undefined,{numeric:true}));t.selected=Math.max(0,t.items.findIndex(i=>i.id===selected));recordChange(t,'sequence',before,sequenceSnapshot(t),'素材顺序');renderFilmstrip();syncTask(t);persist();e.target.value='manual';};
  $('append-assets').onclick = () => {
    const t = current();
    activate('library');
    toast(`选择照片后，通过“添加到任务”加入「${t.name}」`);
  };
  setupSequenceDrag($('filmstrip'),{current,selection:()=>sequenceSelection,commit:(t,items)=>{
    if(items.every((item,index)=>item.id===t.items[index].id))return;
    const before=sequenceSnapshot(t),selected=t.items[t.selected]?.id;t.items=items;t.selected=Math.max(0,t.items.findIndex(i=>i.id===selected));
    recordChange(t,'sequence',before,sequenceSnapshot(t),'素材顺序');
    renderFilmstrip();syncTask(t);persist();
  }});
  $('zoom-fit').onclick = () => zoom('fit');
  $('undo-action').onclick=()=>undoTask();$('redo-action').onclick=()=>undoTask(true);
  $('histogram-channels').onclick=e=>{const b=e.target.closest('[data-channel]');if(b&&current()){current().histogramChannel=b.dataset.channel;scheduleHistogram();persist();}};
  $('zoom-actual').onclick = () => zoom(1);
  $('zoom-in').onclick = () => stepZoom(1);
  $('zoom-out').onclick = () => stepZoom(-1);
  canvasView.setup();
  setupCanvasInteraction({stage:$('image-stage'),line:$('compare-line'),current,compare:applyCompare,pan:updateViewport,commit:persist,toggleZoom:()=>zoom(current()?.zoom==='fit'?1:'fit')});
  new ResizeObserver(updateViewport).observe($('viewer'));
  $('result-list').onchange = (e) => {
    if (e.target.id === 'result-run') restoreJob(e.target.value);
    if (e.target.id === 'result-viewer'&&current()) {
      current().resultViewer=e.target.value;
      current().view='result';renderCanvas();persist();
    }
  };
  $('process-button').onclick = e => performPrimary(e);
  $('cancel-button').onclick = () => cancelRun(current()&&latestRun(current()));
  $('history-button').onclick = () => activate('jobs');
  $('refresh-history').onclick = refreshHistory;
  $('job-filter').onchange = () => renderHistory();
  $('recent-jobs').onclick = (e) => {
    const b = e.target.closest('[data-job-id],[data-cancel-job],[data-retry-job]');
    if (!b) return;
    if (b.dataset.jobId) restoreJob(b.dataset.jobId);
    if (b.dataset.retryJob) retryJob(b.dataset.retryJob);
    if (b.dataset.cancelJob) {
      const watcher = watchers.get(b.dataset.cancelJob);
      if (watcher) cancelRun(watcher.run);
      else
        endpoints
          .cancel(b.dataset.cancelJob)
          .then(refreshHistory)
          .catch((e) => toast(e.message));
    }
  };
  $('log-toggle').onclick = () => panels.open('logs');
  $('settings-button').onclick = () => {
    panels.open('settings', 'float');
    refreshCacheStatus();
  };
  $('inspector-toggle').onclick = () => {
    panels.open('parameters');
    chooseTab(current()?.panelTab || 'settings');
  };
  $('panels-button').onclick = () => {
    const menu = $('panels-menu');
    menu.classList.toggle('hidden');
    $('panels-button').setAttribute('aria-expanded', String(!menu.classList.contains('hidden')));
    if (!menu.classList.contains('hidden')) menu.querySelector('button').focus();
  };
  $('panels-menu').onclick = (e) => {
    const b = e.target.closest('[data-open-panel]');
    if (b) {
      panels.open(b.dataset.openPanel);
      $('panels-menu').classList.add('hidden');
      $('panels-button').setAttribute('aria-expanded', 'false');
    }
  };
  $('panels-menu').onkeydown = (e) => {
    const buttons = [...$('panels-menu').querySelectorAll('button')],
      i = buttons.indexOf(e.target);
    if (['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(e.key)) {
      e.preventDefault();
      e.stopPropagation();
      buttons[
        e.key === 'Home'
          ? 0
          : e.key === 'End'
            ? buttons.length - 1
            : (i + (e.key === 'ArrowDown' ? 1 : -1) + buttons.length) % buttons.length
      ].focus();
    }
  };
  document.addEventListener('pointerdown', (e) => {
    if (!e.target.closest('.menu-anchor')) {
      $('panels-menu').classList.add('hidden');
      $('panels-button').setAttribute('aria-expanded', 'false');
    }
  });
  for (const id of ['reset-layout', 'settings-reset-layout'])
    $(id).onclick = () => {
      panels.reset();
      panels.taskVisible(!!current());
      toast('已恢复默认布局');
    };
  $('save-button').onclick = () => {
    const t=current();
    if(!t||candidateSpec(t)||candidateStale(t,settings(t)))return;
    const out=exportOutput(t.result?.data,t.methodId);
    if (out) {
      const a = document.createElement('a');
      a.href = out.url;
      a.download = out.name;
      a.target = '_blank';
      a.rel = 'noopener';
      a.click();
    }
  };
  $('theme-select').onchange = (e) => applyTheme(e.target.value);
  prefersDark.addEventListener('change', () => {
    if ($('theme-select').value === 'system') applyTheme('system');
  });
  $('performance-mode').onchange = (e) => {
    localSet('photostudio.performance', e.target.value);
    refreshPerformanceHint();
  };
  $('cache-clear').onclick = async () => {
    $('cache-clear').disabled = true;
    try {
      await endpoints.clearCache();
      await refreshCacheStatus();
      toast('已清理解码缓存');
    } catch (e) {
      toast(e.message);
    } finally {
      $('cache-clear').disabled = false;
    }
  };
  document.addEventListener('keydown', keyboard);
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden) pollJobs();
    else {endHold();flushWorkspace(workspace).catch(()=>{});}
  });
  addEventListener('pagehide',()=>{flushWorkspace(workspace).catch(()=>{});});
}
async function boot() {
  try {
    const [modules, parameters, performance, system, sceneCatalog] = await Promise.all([
      endpoints.catalog(),
      endpoints.parameters(),
      endpoints.performance(),
      endpoints.system(),
      fetch('/api/scenes').then(r=>r.json()),
    ]);
    hasColmap=!!system.colmap;
    workspace = await loadWorkspace(system.workspace_id, async saved => {
      const checks = new Map();
      for (const task of saved.tasks || []) {
        for (const item of task.items || []) {
          if (item.assetId) checks.set(`asset:${item.assetId}`, () => endpoints.asset(item.assetId));
          else if (item.batchId) checks.set(`batch:${item.batchId}`, () => endpoints.batch(item.batchId));
        }
        for (const id of [task.batch?.batch_id,task.preparedBatch]) if(id) checks.set(`batch:${id}`,()=>endpoints.batch(id));
        for (const run of task.runs || []) checks.set(`job:${run.id}`, () => endpoints.job(run.id));
      }
      try {
        // Bound migration I/O even for large historical workspaces.
        const requests = [...checks.values()];
        for (let i=0;i<requests.length;i+=6) await Promise.all(requests.slice(i,i+6).map(check=>check()));
        return true;
      } catch { return false; }
    }).catch(() => new Workspace({serverId:system.workspace_id}));
    catalog = modules;
    schema = parameters.methods;
    taskRuns = new TaskRunController({ workspace, catalog, schema, api: endpoints, watchers,
      save: () => flushWorkspace(workspace), storage: { read: localGet, write: localSet },
      view: { activate, mounted: () => mountedActive, releaseCanvas, renderTask, renderTabs, renderRunBar,
        hydrateRunLog, persist, log, toast, pollJobs, clearStagePreview: () => showStagePreview(null),
        selectSettings: () => chooseTab('settings'), taskRemoved: id => { if(lastTaskId===id)lastTaskId=null; } },
    });
    jobsPanel = new JobsPanel(workspace, catalog, taskRuns.actions);
    taskRuns.panel = jobsPanel;
    $('mobile-module').replaceChildren(...MODULE_GROUPS.map(g=>{const group=document.createElement('optgroup');group.label=g.name;g.ids.forEach(id=>{const m=catalog.find(m=>m.id===id);if(m)group.append(new Option(m.title,m.id));});return group;}));$('mobile-module').onchange=e=>selectModule(e.target.value,e.target);
    devicePerformance = performance;
    for (const t of workspace.tasks) {
      t.log ??= [];
      t.runs ??= [];
      t.drafts ??= {};
      t.items ??= [];
      t.pan ??= { x: 0, y: 0 };
      if (!method(t)) t.methodId = 'hdr_fusion';
      if(!t.savedCheckpoint){settings(t);saveCheckpoint(t,false);}
      for (const run of t.runs) if (ACTIVE.has(run.status)) watchers.set(run.id, { t, run });
    }
    panels = new Panels(workspace.layout, ()=>{persist();workflow?.render(workspace.active);},activate);
    reviewCanvas=new ReviewCanvas();
    $('review-close').onclick=()=>showStagePreview(null);
    selectionResult=new SelectionResult($('selection-result'),showStagePreview);
    candidateReview=new CandidateReview({current,settings,persist,toast,preview:showStagePreview});
    workflow=new WorkflowShell({current,settings,method,catalog:()=>catalog,hasColmap:()=>hasColmap,persist,navigate:activate,chooseMode:chooseProcessing,stageChanged,restoreRun:restoreJob,revealResults:()=>{panels.infoTab('results');panels.revealInformation(true);}});
    panels.onFocusExit=()=>{if(current())current().focusViewing=false;workflow.render(workspace.active);persist();};
    preparation=setupPreparation({root:$('preparation-flow'),current,settings,method,persist,toast,updated:renderRunBar,preview:showStagePreview});
    setupModuleIcons();tabStrip=new TabStrip(activate);
    setSidebar(workspace.navigation.collapsed,false,false);
    for(const t of workspace.tasks)if(!t.savedCheckpoint)saveCheckpoint(t,false);
    scenes=sceneCatalog.items;
    const sceneChoice=$('scene-select');
    if(sceneChoice){sceneChoice.innerHTML=scenes.map(s=>`<option value="${s.id}">${escapeHTML(s.title)}</option>`).join('');sceneChoice.onchange=()=>{const scene=scenes.find(s=>s.id===sceneChoice.value);if(scene)selectModule(scene.methods[0],sceneChoice);};}
    editor = new PhotoEditor({current,changed:persist,preview:scheduleEditPreview,active:()=>current()?.methodId==='develop'});
    editPreview = new EditPreview({
      current,
      allowed: t => t.methodId==='develop'&&t.view!=='result'&&(t.view!=='compare'||t.workflowStage!=='result'),
      snapshot: editSnapshot,
      display: (_task, url) => {
        const image=$('edit-image');
        setSrc(image,url);
        image.classList.toggle('hidden',!$('overlay').classList.contains('edit-overlay'));
      },
      message: value => editor.message(value),
    });
    await editor.boot();
    feedback = new RunFeedback(() => {
      panels.open('jobs', 'float');
      refreshHistory();
    });
    library = new Library(workspace, {
      changed: persist,
      createTask: (ids) => workflow.open({ids,previous:workspace.active}),
      appendTask,
      importFiles,
    });
    const openExamples = setupExamples({
      library,navigate:activate,
      methods:catalog,
      openTask: async (result) => {
        const t = workspace.create(uniqueTaskName(`${result.example.title} · 示例`,workspace.tasks));
        t.exampleId=result.example.id;
        t.methodId = result.example.method;
        activate(t.id);
        await appendTask(t.id,(result.items||[result.item]).map(i=>i.id));
        if(result.items)for(const item of t.items)item.calibrationRole=result.items.find(i=>i.id===item.assetId)?.role||'auto';
        if(result.recipe?.settings){
          const preset=result.recipe.settings;
          if(preset.max_edge!==undefined)settings(t).max_edge=preset.max_edge;
          if(preset.edit_recipe)Object.assign(editState(t).recipe,structuredClone(preset.edit_recipe));
          if(preset.astro_options?.roles)t.items.forEach((item,i)=>item.calibrationRole=preset.astro_options.roles[i]||'auto');
        }
        if(result.example.parameters){Object.assign(settings(t).parameters,result.example.parameters);await syncTask(t);}
        if(!t.preflight?.ready)throw new Error(t.preflight?.errors?.[0]||'示例检查未通过，请查看素材检查');
        t.workflowStage=t.methodId==='develop'?'settings':'inputs';
        if(current()===t)renderTask();saveCheckpoint(t,false);renderTabs();
      },
    });
    resultPanel = new ResultPanel($('result-list'), refineResult,()=>workflow.open({source:current(),continuation:true,previous:workspace.active}));
    setup();
    setupHelp();
    setupDialogMotion();
    setupDisclosureMotion();
    const modelSettings=setupModelSettings();
    setupSelectMenus();
    componentFeedback=setupComponentMotion();
    setupMethodIconMotion();
    document.addEventListener('studio-language',()=>{if(current())renderFilmstrip();else $('bottom-summary').textContent=translate(workspace.active==='jobs'?'任务中心':'素材库');scheduleHistogram();});
    applyTheme(localGet('photostudio.theme') || 'dark');
    const profile = localGet('photostudio.performance');
    $('performance-mode').value = ['auto', 'eco', 'balanced', 'performance'].includes(profile)
      ? profile
      : 'auto';
    if (performance.thread_control_supported === false) $('performance-mode').disabled = true;
    $('system').textContent = system.mac_m_series ? 'Apple Silicon' : '引擎已连接';
    $('performance-label').textContent =
      `${performance.logical_cpu_count} 核 · ${performance.memory_gb || '—'} GB`;
    refreshPerformanceHint();
    refreshCacheStatus();
    activate(workspace.active);
    if (current()) chooseTab(current().panelTab || 'settings');
    await refreshHistory();
    if (!workspace.tasks.length) {
      const last = localGet(`photostudio.lastJob.${workspace.serverId || 'legacy'}`) || localGet('photostudio.lastJob');
      if (last && taskRuns.hasRecord(last)) await restoreJob(last);
    }
    let tourPractice=null;
    async function practice(){
      if(!tourPractice){
        const result=await endpoints.importExample('landscape');
        tourPractice=workspace.create('照片调整练习');tourPractice.methodId='develop';tourPractice.tourPractice=true;activate(tourPractice.id);await appendTask(tourPractice.id,[result.item.id]);
      }else activate(tourPractice.id);
      panels.open('parameters');chooseTab('settings');editor.refresh();return tourPractice;
    }
    const tourTask = () => {
      if (!current()) createTask();
    };
    setupTour({
      examples: openExamples,
      models:()=>{modelSettings.invite($('tour-models'));return null;},
      exposure:async()=>{await practice();const target=$('photo-editor').querySelector('[data-field=exposure]');target?.scrollIntoView({block:'center'});return target;},
      curves:async()=>{await practice();const target=$('photo-editor').querySelector('.edit-curve');if(target)target.closest('details').open=true;target?.scrollIntoView({block:'center'});return target;},
      masks:async()=>{await practice();editor.tool='linear';editor.refresh();const details=$('photo-editor').querySelector('.mask-section');if(details)details.open=true;return $('image-stage');},
      onStart: () => {tourPractice=null;return ({
        layout: structuredClone(workspace.layout),
        active: workspace.active,
        sequence: workspace.sequence,
        ids: workspace.tasks.map((t) => t.id),
        narrow: [...panels.narrowOpen],
      });},
      onFinish: (saved) => {
        if (!saved) return;
        workspace.tasks = workspace.tasks.filter(
          (t) => !t.tourPractice&&(saved.ids.includes(t.id) || t.items.length || t.runs.length),
        );
        if (workspace.tasks.length === saved.ids.length) workspace.sequence = saved.sequence;
        panels.booting = true;
        for (const id of Object.keys(saved.layout)) {
          Object.assign(workspace.layout[id], saved.layout[id]);
          panels.apply(id, false);
        }
        panels.narrowOpen = new Set(saved.narrow);
        for (const id of Object.keys(workspace.layout)) panels.apply(id, false);
        panels.restoreOrder();
        panels.booting = false;
        activate(saved.active);
      },
      library: () => {
        activate('library');
        return document.querySelector('.library-toolbar');
      },
      newTask: () => $('new-task'),
      parameters: () => {
        tourTask();
        panels.open('parameters');
        chooseTab('settings');
        return $('inspector');
      },
      process: () => {
        tourTask();
        if (innerWidth <= 860) panels.close('parameters');
        return document.querySelector('.run-bar');
      },
      output: () => {
        tourTask();
        panels.open('output');
        return document.querySelector('[data-panel="information"]');
      },
    });
    await pollJobs();
    const streamLive = subscribeJobs(pollJobs);
    setInterval(() => {
      if (!streamLive() || Date.now() - jobSync.lastFullPoll > 4000) {
        pollJobs();
      }
    }, 900);
    setInterval(() => {
      if (document.querySelector('[data-panel="jobs"]:not(.hidden)')) refreshHistory();
    }, 5000);
    document.documentElement.dataset.ready = 'true';
    persist();
  } catch (e) {
    toast(`启动失败：${e.message}`);
    $('bottom-summary').textContent = e.message;
    console.error(e);
  }
}
setupLanguage();
boot();
