import test from 'node:test';
import assert from 'node:assert/strict';
import { normalizeExamples, exampleStats, exampleMatches, exampleResultView } from '../apps/studio-web/src/example-state.js';
import { MODULE_PATHS } from '../apps/studio-web/src/module-icons.js';
import { MODULE_GROUPS, moduleIcon } from '../apps/studio-web/src/navigation.js';

test('example counts and availability follow actual manifests',()=>{
  const entries=normalizeExamples([{id:'one',method:'develop'}],[{id:'many',method:'focus',files:[{},{}],installed:true},{id:'missing',method:'max',files:[{}],installed:false}],[{id:'focus',title:'景深'}]);
  assert.deepEqual(exampleStats(entries),{total:3,available:2,photos:1,sequences:2});
  assert.equal(entries[0].method,'focus');assert.equal(entries[0].methodTitle,'景深');assert.equal(entries[0].count,2);
  assert.equal(entries.at(-1).available,true);
});
test('only a completed image example defaults to comparison',()=>{
  const image={outputs:[{name:'photo.png'}]};
  assert.equal(exampleResultView({experience:'example'},image),'compare');
  assert.equal(exampleResultView({},image),'result');
  assert.equal(exampleResultView({experience:'example'},{outputs:[{name:'video.mp4'}]}),'result');
});
test('a downloaded sequence missing its engine is distinct from a missing download',()=>{
  const [item]=normalizeExamples([],[{id:'fits',files:[{}],installed:true,requirements:[{name:'Siril',available:false}]}]);
  assert.equal(item.downloaded,true);assert.equal(item.available,false);
  assert.equal(exampleStats([item]).available,0);
});
test('sample search matches the visible translated method and keeps the processing filter',()=>{
  const item={title:'肖像',description:'观察肤色',methodOptions:[{id:'clahe',title:'局部对比度增强'},{id:'develop',title:'照片调整'}]};
  const translate=text=>({'肖像':'Portrait','观察肤色':'Inspect skin tone','局部对比度增强':'Local contrast enhancement','照片调整':'Photo adjustments'}[text]||text);
  assert.equal(exampleMatches(item,{query:'CONTRAST',translate}),true);
  assert.equal(exampleMatches(item,{query:'局部对比',translate}),true);
  assert.equal(exampleMatches(item,{query:'skin tone',method:'clahe',translate}),true);
  assert.equal(exampleMatches(item,{query:'contrast',method:'focus',translate}),false);
  assert.equal(exampleMatches(item,{query:'   ',method:'develop'}),true);
});
test('all modes have distinct original paths in one icon system',()=>{
  const ids=MODULE_GROUPS.flatMap(g=>g.ids);
  assert.equal(new Set(ids.map(id=>MODULE_PATHS[id])).size,ids.length);
  for(const id of ids){assert.ok(MODULE_PATHS[id]);assert.equal(moduleIcon(id),`tool-${id}`);}
});
