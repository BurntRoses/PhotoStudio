import test from 'node:test';
import assert from 'node:assert/strict';
import {preparationKey,approvedPreparation} from '../apps/studio-web/src/preparation.js';

test('approval remains separate and invalidates when geometry inputs change',()=>{
  const t={methodId:'timeslice',items:[{assetId:'a'},{assetId:'b'}]},s={max_edge:3200,size_match:true,parameters:{sequence_order:'natural'}};
  assert.equal(approvedPreparation(t,s),null);
  t.preparationReview={key:preparationKey(t,s),state:{stage:'awaiting_crop_confirmation'}};
  assert.throws(()=>approvedPreparation(t,s),/确认/);
  t.preparationReview.state={stage:'approved',prepared_batch_id:'receipt'};
  assert.equal(approvedPreparation(t,s),'receipt');
  for(const mutate of [()=>{s.max_edge=0;},()=>{s.parameters.sequence_order='import';},()=>{t.items.reverse();},()=>{t.methodId='focus';},()=>{t.prepOptions={algorithm:'none',reference_index:0};}]){
    t.preparationReview.key=preparationKey(t,s);mutate();assert.throws(()=>approvedPreparation(t,s),/改变/);
  }
  assert.deepEqual(t.items.map(i=>i.assetId),['b','a']);
});
