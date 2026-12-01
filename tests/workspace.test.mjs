import { test } from 'node:test';
import assert from 'node:assert/strict';
import { Workspace, freshSettings, bindWorkspace, workspaceKey } from '../apps/studio-web/src/workspace.js';
import { MODULE_GROUPS, orderedModules } from '../apps/studio-web/src/navigation.js';
import { readFileSync } from 'node:fs';

test('workflow navigation covers the catalog once and new tasks start in develop',()=>{
  const catalog=JSON.parse(readFileSync(new URL('../packages/contracts/algorithms.json',import.meta.url)));
  const methods=catalog.modules;
  const ids=MODULE_GROUPS.flatMap(g=>g.ids);
  assert.equal(new Set(ids).size,ids.length);
  assert.deepEqual([...ids].sort(),methods.map(m=>m.id).sort());
  assert.deepEqual(orderedModules(methods).slice(0,3).map(m=>m.id),['develop','photo_cull','frame_select']);
  assert.equal(new Workspace().create().methodId,'develop');
});

test('task drafts, snapshot order and copied views stay isolated', () => {
  const w = new Workspace(),
    a = w.create('A'),
    b = w.create('B');
  a.items = [
    { id: 'one', assetId: 'asset1', included: true },
    { id: 'two', assetId: 'asset2', included: false },
  ];
  a.drafts.average = freshSettings({ id: 'average' }, [{ key: 'exposure_match', default: 'off' }]);
  const snapshot = w.snapshot(a, a.drafts.average, 'batch1');
  a.items.reverse();
  a.items[1].included = false;
  a.drafts.average.parameters.exposure_match = 'relative';
  assert.equal(snapshot.items.length, 1);
  assert.equal(snapshot.items[0].assetId, 'asset1');
  assert.equal(snapshot.settings.parameters.exposure_match, 'off');
  assert.equal(b.items.length, 0);
  const copy = w.create('A copy', a);
  copy.items[0].included = true;
  copy.drafts.average.max_edge = 0;
  assert.equal(a.items[0].included, false);
  assert.equal(a.drafts.average.max_edge, 3200);
});
test('closing an active task retains background runs and refresh restores all documents', () => {
  const w = new Workspace(),
    a = w.create('A'),
    b = w.create('B');
  a.runs.push({ id: 'run1', status: 'running' });
  w.active = a.id;
  w.close(a.id);
  assert.equal(w.active, b.id);
  assert.equal(a.runs[0].status, 'running');
  a.submitting = true;
  a.preflight = { ready: true };
  const resumed = new Workspace(w.serialize());
  assert.equal(resumed.tasks.length, 2);
  assert.equal(resumed.tasks[0].preflight, undefined);
  resumed.reopen(a.id);
  assert.equal(resumed.current.name, 'A');
  assert.equal(resumed.current.runs[0].id, 'run1');
});
test('ordering and active fallback are deterministic', () => {
  const w = new Workspace(),
    a = w.create('A'),
    b = w.create('B'),
    c = w.create('C');
  w.reorder(c.id, a.id);
  assert.deepEqual(
    w.tasks.map((t) => t.name),
    ['C', 'A', 'B'],
  );
  w.close(b.id);
  w.close(a.id);
  w.close(c.id);
  assert.equal(w.active, 'library');
  const recovered = new Workspace({ tasks: w.tasks, active: 'missing' });
  assert.equal(recovered.active, 'library');
});

import {editState,editSnapshot,commitEdit,undoEdit} from '../apps/studio-web/src/edit-state.js';
import {snapValue} from '../apps/studio-web/src/parameter-bar.js';
import {curveValue,curvePoint} from '../apps/studio-web/src/curve.js';

test('edit undo, copy, refresh and frozen runs preserve independent recipes',()=>{
  const w=new Workspace(),a=w.create('A'),b=w.create('B');
  const before=editSnapshot(a);editState(a).recipe.adjustments.exposure=1;assert.ok(commitEdit(a,before));
  const frozen=w.snapshot(a,{edit_recipe:editSnapshot(a)},'one');
  editState(a).recipe.adjustments.exposure=2;assert.equal(frozen.settings.edit_recipe.adjustments.exposure,1);
  assert.equal(editState(b).recipe.adjustments.exposure,undefined);
  assert.ok(undoEdit(a));assert.deepEqual(editState(a).recipe.adjustments,{});assert.ok(undoEdit(a,true));
  const copy=w.create('copy',a);editState(copy).recipe.masks.push({id:'mask',components:[{type:'linear',start:[0,0],end:[1,1]}]});
  assert.equal(editState(a).recipe.masks.length,0);
  const restored=new Workspace(w.serialize());assert.equal(editState(restored.tasks[0]).recipe.adjustments.exposure,2);
  assert.equal(editState(restored.tasks[2]).recipe.masks[0].components[0].end[1],1);
});
test('parameter precision and curve interpolation respect legal ranges',()=>{
  const spec={min:-5,max:5,step:.01};assert.equal(snapValue(.1234,spec),.12);assert.equal(snapValue(9,spec),5);
  const curve=[[0,0],[.3,.1],[.7,.9],[1,1]];let previous=0;
  for(let i=0;i<=100;i++){const value=curveValue(curve,i/100);assert.ok(value>=previous-1e-8&&value>=0&&value<=1);previous=value;}
  assert.equal(curveValue(curve,.3),.1);
});

test('curve input/output boundaries clip and survive undo, copy and restore',()=>{
  const w=new Workspace(),task=w.create('Curve');
  const before=editSnapshot(task),p=[[.1,.05],[.4,.3],[.8,.9]];
  editState(task).recipe.curves.rgb=p;commitEdit(task,before);
  assert.equal(curveValue(p,0),.05);assert.equal(curveValue(p,1),.9);
  assert.equal(curveValue(p,.4),.3);
  assert.deepEqual(curvePoint(p,0,.2,.1),[.2,.1]);
  assert.deepEqual(curvePoint(p,2,.9,.8),[.9,.8]);
  assert.ok(curvePoint(p,0,.6,0)[0]<p[1][0]);
  const copy=w.create('Copy',task);editState(copy).recipe.curves.rgb[0][0]=.15;
  assert.equal(p[0][0],.1);
  w.navigation.collapsed=true;
  const restored=new Workspace(w.serialize());
  assert.equal(restored.navigation.collapsed,true);
  assert.equal(curveValue(editState(restored.tasks[0]).recipe.curves.rgb,0),.05);
  assert.ok(undoEdit(task));assert.deepEqual(editState(task).recipe.curves,{});
  assert.ok(undoEdit(task,true));assert.deepEqual(editState(task).recipe.curves.rgb,p);
});

import {saveCheckpoint,hasDraftChanges,restoreCheckpoint,sequenceMatches} from '../apps/studio-web/src/task-state.js';
import {closeDocument,retainedTask} from '../apps/studio-web/src/task-state.js';
import {updateTaskName,uniqueTaskName} from '../apps/studio-web/src/task-names.js';

test('abandoned unsaved tasks disappear; saved documents and run snapshots survive',()=>{
  const w=new Workspace(),draft=w.create();saveCheckpoint(draft,false);
  draft.items=[{assetId:'draft'}];assert.equal(retainedTask(draft),false);
  closeDocument(w,draft,true);assert.equal(w.tasks.length,0);
  const saved=w.create('Saved');saved.items=[{assetId:'saved'}];saveCheckpoint(saved);
  saved.name='Unsaved rename';closeDocument(w,saved,true);
  assert.equal(saved.name,'Saved');assert.equal(saved.closed,true);assert.equal(retainedTask(saved),true);
  const background=w.create('Processing');background.items=[{assetId:'original'}];
  const snapshot=w.snapshot(background,{parameters:{amount:1}},'batch');
  background.runs.push({id:'running',status:'running',snapshot});
  background.items.push({assetId:'new-draft'});background.name='Changed';
  closeDocument(w,background,true);
  assert.equal(background.name,'Processing');assert.deepEqual(background.items,[{assetId:'original'}]);
  assert.equal(background.runs[0].status,'running');assert.equal(background.explicitSaved,false);
  assert.equal(background.closed,true);assert.equal(retainedTask(background),true);
  const restored=new Workspace(w.serialize());assert.equal(restored.tasks.length,2);
});
test('automatic names follow source and mode, disambiguate, and respect manual names',()=>{
  const w=new Workspace(),a=w.create();a.items=[{name:'DSC_0100.NEF'},{name:'DSC_0101.NEF'}];
  updateTaskName(a,'包围曝光',w.tasks);assert.equal(a.name,'DSC · 包围曝光');
  const b=w.create();b.items=structuredClone(a.items);updateTaskName(b,'包围曝光',w.tasks);
  assert.equal(b.name,'DSC · 包围曝光 (2)');
  b.autoNamed=false;b.name='手动任务';updateTaskName(b,'照片调整',w.tasks);assert.equal(b.name,'手动任务');
  assert.equal(uniqueTaskName('手动任务',w.tasks),'手动任务 (2)');
});
import {moveSequence} from '../apps/studio-web/src/sequence-drag.js';
test('sequence group move preserves frame order and snapshots',()=>{
  const items=['a','b','c','d','e'].map(id=>({id}));
  assert.deepEqual(moveSequence(items,['b','a'],'d',true).map(i=>i.id),['c','d','a','b','e']);
  assert.deepEqual(moveSequence(items,['d','e'],'b').map(i=>i.id),['a','d','e','b','c']);
  assert.equal(moveSequence(items,['a','b'],'b'),items);
  assert.deepEqual(items.map(i=>i.id),['a','b','c','d','e']);
});
test('explicit checkpoints discard drafts without losing runs or navigation',()=>{
  const w=new Workspace(),a=w.create('Saved');saveCheckpoint(a);
  a.zoom=2;a.selected=1;assert.equal(hasDraftChanges(a),false);
  a.name='Changed';a.runs.push({id:'running',status:'running'});assert.equal(hasDraftChanges(a),true);
  restoreCheckpoint(a);assert.equal(a.name,'Saved');assert.equal(a.runs[0].status,'running');assert.equal(a.zoom,2);
  editState(a).recipe.adjustments.exposure=1;assert.equal(hasDraftChanges(a),true);
  saveCheckpoint(a);const restored=new Workspace(w.serialize());assert.equal(hasDraftChanges(restored.tasks[0]),false);
  assert.ok(sequenceMatches({name:'IMG_001.NEF',tags:['冬季'],rating:4,flag:'pick'},'rated','冬季'));
  assert.equal(sequenceMatches({name:'img',flag:'reject'},'picked'),false);
});

test('library annotations persist independently when a task draft is discarded',()=>{
  const w=new Workspace(),a=w.create('A');
  a.items=[{id:'one',assetId:'asset',name:'1.nef',rating:1,tags:[],flag:'',included:true}];
  saveCheckpoint(a);
  a.items[0].rating=5;a.items[0].tags=['精选'];a.items[0].flag='pick';
  assert.equal(hasDraftChanges(a),false);
  a.items[0].included=false;assert.equal(hasDraftChanges(a),true);
  restoreCheckpoint(a);
  assert.equal(a.items[0].included,true);assert.equal(a.items[0].rating,5);
  assert.deepEqual(a.items[0].tags,['精选']);assert.equal(a.items[0].flag,'pick');
});

import { toolHasWork, switchTaskTool, recordToolResult } from '../apps/studio-web/src/tool-state.js';
test('tool navigation warns for meaningful work, including saved edits, not untouched imports',()=>{
  const w=new Workspace(),task=w.create('Photo');
  const defaults=freshSettings({id:'develop'});
  task.items=[{id:'one',assetId:'asset',included:true}];
  task.drafts.develop=structuredClone(defaults);
  assert.equal(toolHasWork(task,defaults),false);
  editState(task).recipe.adjustments.exposure=0;
  assert.equal(toolHasWork(task,defaults,[{key:'exposure',default:0}]),false);
  editState(task).recipe.adjustments.exposure=1.5;saveCheckpoint(task);
  assert.equal(hasDraftChanges(task),false);
  assert.equal(toolHasWork(task,defaults),true);
  task.items=[];assert.equal(toolHasWork(task,defaults),false);
  task.items=[{id:'one',assetId:'asset',included:true}];
  switchTaskTool(task,'average');
  task.drafts.average=freshSettings({id:'average'});
  assert.equal(toolHasWork(task,freshSettings({id:'average'})),false);
  task.drafts.average.max_edge=1600;
  assert.equal(toolHasWork(task,freshSettings({id:'average'})),true);
});

test('switching tools restores views, recipes and results after refresh; late runs stay in their tool',()=>{
  const w=new Workspace(),task=w.create('Mixed');
  task.items=[{id:'one',assetId:'asset',included:true}];
  editState(task).recipe.adjustments.exposure=1.25;
  const snapshot=w.snapshot(task,{edit_recipe:editSnapshot(task)},'batch');
  const run={id:'develop-run',number:1,status:'running',snapshot};task.runs.push(run);
  task.view='compare';task.zoom=2;task.pan={x:12,y:-8};task.parameterScroll=150;
  saveCheckpoint(task);
  switchTaskTool(task,'average');
  assert.equal(task.result,null);assert.equal(task.view,'original');assert.equal(task.zoom,'fit');
  run.status='finished';run.info={name:'develop',result:{outputs:[{name:'develop.png'}]}};
  assert.equal(recordToolResult(task,run),false);
  assert.equal(task.result,null);assert.equal(task.methodId,'average');
  task.zoom=3;
  switchTaskTool(task,'develop');
  assert.equal(task.view,'compare');assert.equal(task.zoom,2);assert.deepEqual(task.pan,{x:12,y:-8});
  assert.equal(task.result.runId,run.id);assert.equal(task.parameterScroll,150);
  assert.equal(editState(task).recipe.adjustments.exposure,1.25);
  switchTaskTool(task,'average');
  const restored=new Workspace(w.serialize()).current;
  switchTaskTool(restored,'develop');
  assert.equal(restored.result.runId,run.id);assert.equal(restored.zoom,2);
  switchTaskTool(restored,'average');restoreCheckpoint(restored);
  assert.equal(restored.methodId,'develop');assert.equal(restored.result.runId,run.id);
});

test('new tool tasks reuse ordered assets without inheriting edits, outputs or active jobs',()=>{
  const w=new Workspace(),source=w.create('Source');
  source.items=[{id:'a',assetId:'asset-a',name:'a.nef',included:false,rating:5,tags:['夜景']},{id:'b',assetId:'asset-b',included:true}];
  source.selected=1;source.sequenceSelection=['a'];
  source.result={runId:'result'};source.runs=[{id:'running',status:'running'}];
  editState(source).recipe.adjustments.exposure=2;saveCheckpoint(source);
  const next=w.createForTool(source,'hdr_fusion','HDR');
  assert.equal(next.methodId,'hdr_fusion');assert.equal(next.sourceTaskId,source.id);
  assert.deepEqual(next.items.map(i=>i.assetId),['asset-a','asset-b']);
  assert.equal(next.items[0].included,false);assert.equal(next.items[0].rating,5);
  assert.notEqual(next.items[0].id,source.items[0].id);assert.equal(next.selected,1);
  assert.equal(next.edit,undefined);assert.equal(next.result,null);assert.deepEqual(next.runs,[]);
  next.items[0].tags.push('测试');next.items.reverse();
  assert.deepEqual(source.items[0].tags,['夜景']);assert.equal(source.items[0].assetId,'asset-a');
  assert.equal(source.result.runId,'result');assert.equal(source.runs[0].status,'running');
  assert.equal(hasDraftChanges(source),false);
  const single=w.createForTool(source,'develop','Single');
  assert.equal(single.items.length,1);assert.equal(single.items[0].assetId,'asset-b');
  assert.equal(single.items[0].included,true);assert.equal(single.selected,0);
  assert.equal(single.edit,undefined);assert.equal(single.result,null);
});

test('registration and out-of-order completions retain their originating tool and latest result',()=>{
  const w=new Workspace(),task=w.create('Registration');task.methodId='hdr_fusion';
  const run=(id,number,method,toolMethod)=>({id,number,snapshot:{method,toolMethod},info:{name:id,result:{outputs:[]}}});
  const older=run('older',1,'hdr_fusion','hdr_fusion'),newer=run('newer',2,'hdr_fusion','hdr_fusion');
  task.runs.push(older,newer);
  assert.equal(recordToolResult(task,newer),true);assert.equal(recordToolResult(task,older),false);
  switchTaskTool(task,'develop');assert.equal(task.result,null);
  assert.equal(recordToolResult(task,older),false);
  switchTaskTool(task,'hdr_fusion');assert.equal(task.result.runId,'newer');
  const registration=run('registration',3,'registration');task.runs.push(registration);
  switchTaskTool(task,'develop');
  assert.equal(registration.snapshot.toolMethod,'hdr_fusion');
  assert.equal(recordToolResult(task,registration),false);
  assert.equal(task.result,null);
  switchTaskTool(task,'hdr_fusion');assert.equal(task.result.runId,'registration');
});

test('older workspaces retain mismatched results under their actual tool during migration',()=>{
  const w=new Workspace(),task=w.create('Older');task.methodId='develop';
  task.result={runId:'hdr',snapshot:{method:'hdr_fusion'},data:{outputs:[{name:'hdr.png'}]}};
  task.view='result';
  const migrated=new Workspace(w.serialize()).current;
  assert.equal(migrated.methodId,'develop');assert.equal(migrated.result,null);assert.equal(migrated.view,'original');
  switchTaskTool(migrated,'hdr_fusion');
  assert.equal(migrated.result.runId,'hdr');assert.equal(migrated.view,'result');
});


test('server namespaces isolate drafts and preserve documents when switching back',async()=>{
  const original=new Workspace({serverId:'engine-a'}),a=original.create('Saved');
  a.items=[{assetId:'one'}];a.edit={recipe:{adjustments:{exposure:1},curves:{},masks:[]}};
  const snapshot=original.serialize();
  const other=await bindWorkspace(snapshot,'engine-b');
  assert.equal(other.tasks.length,0);assert.equal(other.active,'library');
  assert.equal(other.serverId,'engine-b');
  const restored=await bindWorkspace(snapshot,'engine-a');
  assert.equal(restored.tasks[0].name,'Saved');
  assert.equal(restored.tasks[0].edit.recipe.adjustments.exposure,1);
  assert.equal(snapshot.tasks.length,1);
  assert.notEqual(workspaceKey(original.serverId),workspaceKey(other.serverId));
});

test('legacy drafts migrate only with verified references, without modifying the source',async()=>{
  const legacy=new Workspace();legacy.create('Legacy').items=[{assetId:'old-photo'}];
  const snapshot=legacy.serialize();
  let verified=0;
  const migrated=await bindWorkspace(snapshot,'matching',async saved=>{verified++;return saved.tasks[0].items[0].assetId==='old-photo';});
  assert.equal(verified,1);assert.equal(migrated.tasks[0].name,'Legacy');
  assert.equal(migrated.serverId,'matching');assert.equal(snapshot.serverId,null);
  const missing=await bindWorkspace(snapshot,'empty',async()=>false);
  assert.equal(missing.tasks.length,0);assert.equal(missing.serverId,'empty');
  assert.equal((await bindWorkspace(snapshot,'unverified')).tasks.length,0);
});

test('dirty reads leave documents intact and detect in-place changes while excluding only item annotations', () => {
  const task = new Workspace().create('检查点');
  task.items = [{ id: 'one', assetId: 'photo', included: true, rating: 1, tags: ['初始'], metadata: { tags: ['原始'] } }];
  task.drafts.develop = freshSettings({ id: 'develop' });
  editState(task).recipe.masks.push({ id: 'mask', tags: ['范围'], components: [] });
  saveCheckpoint(task);
  const saved = JSON.stringify(task.savedCheckpoint);
  task.items[0].rating = 5; task.items[0].flag = 'pick'; task.items[0].tags.push('精选');
  // Older checkpoints also included annotations. They are not document edits.
  Object.assign(task.savedCheckpoint.items[0], { rating: 3, flag: 'reject', tags: ['旧版'] });
  assert.equal(hasDraftChanges(task), false);
  delete task.savedCheckpoint.items[0].rating; delete task.savedCheckpoint.items[0].flag; delete task.savedCheckpoint.items[0].tags;
  for (const [target, key, value] of [
    [task.items[0], 'included', false], [task.items[0], 'assetId', 'other-photo'],
    [task.items[0].metadata, 'tags', ['新元数据']],
    [task.drafts.develop.parameters, 'setting', 2],
    [task.edit.recipe.masks[0], 'tags', ['新范围']], [task, 'name', '改名'],
  ]) {
    const present = Object.hasOwn(target, key), previous = target[key];
    target[key] = value; assert.equal(hasDraftChanges(task), true, key);
    if (present) target[key] = previous; else delete target[key];
    assert.equal(hasDraftChanges(task), false, key);
  }
  assert.equal(JSON.stringify(task.savedCheckpoint), saved);
  assert.equal(task.items[0].rating, 5);
  assert.deepEqual(task.items[0].tags, ['初始', '精选']);
  const restored = new Workspace(new Workspace({ tasks: [task] }).serialize()).tasks[0];
  assert.equal(hasDraftChanges(restored), false);
  assert.equal(hasDraftChanges(new Workspace().create()), true);
});
