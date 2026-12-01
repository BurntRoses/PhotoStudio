import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import {Workspace} from '../apps/studio-web/src/workspace.js';
import {editState,editSnapshot,commitEdit,undoEdit} from '../apps/studio-web/src/edit-state.js';
import {recordChange,pendingChange,finishHistory,taskHistory,sequenceSnapshot} from '../apps/studio-web/src/history.js';
import {histogramData} from '../apps/studio-web/src/histogram.js';
import {translate} from '../apps/studio-web/src/i18n.js';
import {EN} from '../apps/studio-web/src/locales/en.js';
import {show,hide,stagger} from '../apps/studio-web/src/motion.js';

test('mixed recipe and sequence history stays chronological across refresh and tasks',()=>{
  const w=new Workspace(),a=w.create('A'),b=w.create('B');
  a.items=[{id:'1',assetId:'photo',name:'one',included:true,rating:2}];
  const before=editSnapshot(a);editState(a).recipe.adjustments.exposure=1;commitEdit(a,before);
  const sequence=sequenceSnapshot(a);a.items[0].included=false;
  recordChange(a,'sequence',sequence,sequenceSnapshot(a),'Inclusion');
  assert.equal(undoEdit(a),false,'recipe undo cannot jump over a sequence command');
  const restored=new Workspace(w.serialize()),task=restored.tasks[0],entry=pendingChange(task);
  assert.equal(entry.kind,'sequence');task.items=entry.before.items;finishHistory(task,entry);
  assert.equal(task.items[0].included,true);assert.ok(undoEdit(task));
  assert.equal(editState(task).recipe.adjustments.exposure,undefined);
  assert.equal(taskHistory(b).past.length,0);assert.ok(undoEdit(task,true));
  assert.equal(editState(task).recipe.adjustments.exposure,1);
  const copy=w.create('copy',task);copy.history.past[0].after.adjustments.exposure=4;
  assert.equal(task.history.past[0].after.adjustments.exposure,1);
});
test('failed history writes remain retryable; new edits invalidate redo and memory is bounded',()=>{
  const task={};recordChange(task,'annotations',[{id:'a',rating:0}],[{id:'a',rating:4}],'Rating');
  const entry=pendingChange(task);assert.equal(pendingChange(task),entry);
  // No finishHistory on a rejected write; the same entry is offered again.
  assert.equal(taskHistory(task).future.length,0);finishHistory(task,entry);
  recordChange(task,'annotations',[{id:'a',flag:''}],[{id:'a',flag:'pick'}],'Flag');
  assert.equal(taskHistory(task).future.length,0);
  assert.deepEqual(pendingChange(task).before,[{id:'a',flag:''}],'flag command never rewrites rating or tags');
  for(let i=0;i<80;i++)recordChange(task,'parameters',i,i+1,'Parameter');
  assert.equal(taskHistory(task).past.length,50);
});
test('history trimming keeps the exact JSON budget, persisted entries and oversized newest edit', () => {
  const entry = (length, n) => ({ kind: 'recipe', before: n, after: '中"\\'.repeat(length), label: '范围' });
  for (const entries of [
    [entry(200_000, 1), entry(200_000, 2), entry(200_000, 3), entry(200_000, 4)],
    [entry(1_000_000, 1), entry(1_000_000, 2)],
    Array.from({ length: 55 }, (_, i) => entry(0, i)),
  ]) {
    const last = entries.at(-1), task = { history: { past: structuredClone(entries.slice(0, -1)), future: [{ kind: 'old' }] } };
    const expected = structuredClone(entries).slice(-50);
    while (expected.length > 1 && JSON.stringify(expected).length > 4_000_000) expected.shift();
    assert(recordChange(task, last.kind, last.before, last.after, last.label));
    assert.deepEqual(task.history.past, expected);
    assert.deepEqual(task.history.future, []);
    assert(task.history.past.length === 1 || JSON.stringify(task.history.past).length <= 4_000_000);
    const newest = pendingChange(task);
    assert(finishHistory(task, newest)); assert.equal(pendingChange(task, true), newest);
    assert(finishHistory(task, newest, true)); assert.equal(pendingChange(task), newest);
  }
});
test('older recipe stacks migrate into unified history without losing redo order',()=>{
  const recipe=n=>({adjustments:{exposure:n},curves:{},masks:[],version:1});
  const task={id:'old',name:'Old',methodId:'develop',items:[],runs:[],edit:{recipe:recipe(1),past:[recipe(0)],future:[recipe(3),recipe(2)],revision:2}};
  const workspace=new Workspace({tasks:[task]}),current=workspace.tasks[0];
  assert.ok(undoEdit(current,true));assert.equal(current.edit.recipe.adjustments.exposure,2);
  assert.ok(undoEdit(current,true));assert.equal(current.edit.recipe.adjustments.exposure,3);
  assert.ok(undoEdit(current));assert.equal(current.edit.recipe.adjustments.exposure,2);
});
test('preview histogram separates RGB and luminance, counts clipped pixels once and ignores transparency',()=>{
  const d=histogramData(new Uint8ClampedArray([0,255,128,255, 255,255,255,255, 0,0,0,0]));
  assert.equal(d.count,2);assert.equal(d.shadows,1);assert.equal(d.highlights,2);
  assert.equal(d.bins[0][0],1);assert.equal(d.bins[1][255],2);
  assert.equal(d.bins[3][Math.round(255*.7152+128*.0722)],1);
  assert.equal(d.bins[3][255],1);
});
test('English catalog covers all parameter labels, choices, help and dependency reasons',()=>{
  const schema=JSON.parse(fs.readFileSync(new URL('../packages/contracts/parameters.json',import.meta.url)));
  const missing=new Set();function walk(value){if(Array.isArray(value))value.forEach(walk);else if(value&&typeof value==='object')for(const [key,text] of Object.entries(value)){if(['label','help','reason'].includes(key)&&typeof text==='string'&&/[\u3400-\u9fff]/.test(text)&&!EN[text])missing.add(text);else walk(text);}}
  walk(schema);assert.deepEqual([...missing],[]);
  assert.equal(translate('曝光','en'),'Exposure');assert.equal(translate('曝光','zh-CN'),'曝光');
  assert.equal(translate('0 个运行中 · 2 个已完成','en'),'0 active · 2 completed');
  assert.equal(translate('天空背景控制滑块','en'),'Sky background slider');
  assert.equal(translate('example.NEF','en'),'example.NEF');
});
test('motion layer exposes shared visibility and stagger primitives',()=>{
  assert.equal(typeof show,'function');
  assert.equal(typeof hide,'function');
  assert.equal(typeof stagger,'function');

});


test('large lists have bounded entrance delay and reduced motion skips animation',()=>{
  const previous=globalThis.matchMedia;
  let reduce=false;globalThis.matchMedia=()=>({matches:reduce});
  const calls=[];
  const elements=Array.from({length:600},()=>({isConnected:true,style:{opacity:'',translate:''},animate:(frames,options)=>{calls.push(options);return {finished:Promise.resolve(),cancel(){}};}}));
  try {
    stagger(elements,5,18);assert.equal(calls.length,600);
    assert.ok(calls.every(options=>options.delay<=100 && options.fill==='backwards'));
    reduce=true;stagger(elements);assert.equal(calls.length,600);
  } finally { globalThis.matchMedia=previous; }
});
