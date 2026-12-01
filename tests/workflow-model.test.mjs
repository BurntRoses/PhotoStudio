import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {workflowCommand,workflowStages,workflowKey,candidateStale,previewSettings,candidateSpec,defaultStage,parseFrameOrder,parseRect,REVIEW_MODES,processPlan,recordRunProgress} from '../apps/studio-web/src/workflow-model.js';
import {resultMedia,outputGroup,exportOutput} from '../apps/studio-web/src/result-media.js';

const settings={auto_align:true,max_edge:1600,parameters:{focus_stage:'render'}};
const method={preparation:{review_supported:true}};
const task=()=>({methodId:'focus',items:[{assetId:'a'},{assetId:'b'}],runs:[],workflowStage:'settings',preflight:{ready:true}});
const review=stage=>({key:'current',state:{stage,prepared_batch_id:stage==='approved'?'prepared':null}});
const candidate=t=>{t.result={runId:'one',data:{focus_preparation:{}},snapshot:{settings:structuredClone(settings)}};t.result.snapshot.workflowKey=workflowKey(t,settings);return t;};

test('each supported preview policy uses an actual engine stage',()=>{
  const schemas=JSON.parse(readFileSync(new URL('../packages/contracts/parameters.json',import.meta.url))).methods;
  for(const [methodId,spec] of Object.entries(REVIEW_MODES)){
    if(!spec.key)continue;
    const draft={parameters:{astro_mode:'deep_sky'}};
    const s=schemas[methodId].find(s=>s.key===spec.key);
    for(const executionPolicy of [undefined,'direct','custom'])assert.equal(previewSettings({methodId,executionPolicy},draft).parameters[spec.key],'preview',methodId);
    assert.ok(s.choices.some(c=>c.value==='preview'),methodId);
    assert.deepEqual(draft,{parameters:{astro_mode:'deep_sky'}});
  }
});
test('a finished run stays at its checkpoint and candidates cannot be exported',()=>{
  const t=candidate(task());
  t.runs=[{id:t.result.runId,status:'finished',snapshot:t.result.snapshot}];
  t.workflowStage=null;
  assert.equal(defaultStage(t),'process');
  assert.equal(workflowCommand(t,method,settings).next,'inspect');
  assert.equal(workflowStages(t,method,settings).find(stage=>stage.id==='result').available,false);
  t.result.snapshot.workflowConfirmation=true;
  assert.equal(defaultStage(t),'process');
  assert.equal(workflowCommand(t,method,settings).next,'result');
});
test('reviewing previous checkpoints never confirms a later stage',()=>{
  const t=task();t.preparationReview=review('awaiting_crop_confirmation');t.workflowStage='inputs';
  assert.equal(workflowCommand(t,method,settings).next,'settings');
  t.workflowStage='align';assert.equal(workflowCommand(t,method,settings).next,'crop');
  t.workflowStage='crop';assert.equal(workflowCommand(t,method,settings).id,'prepare');
  t.preparationReview=review('approved');assert.equal(workflowCommand(t,method,settings).next,'settings');
});
test('geometry stays navigable while pending and prepared tasks can run',()=>{
  const t=task();t.preparationReview={busy:true};
  assert.ok(workflowStages(t,method,settings).find(s=>s.id==='align').available);
  assert.ok(workflowCommand(t,method,settings).id==='prepare');
  t.preparationReview=review('approved');assert.equal(workflowCommand(t,method,settings).id,'submit');
  assert.equal(workflowCommand(t,method,settings,true).id,'prepare');
});
test('changed parameters require a fresh candidate but preserve old final exports',()=>{
  const t=candidate(task());t.workflowStage='inspect';
  assert.equal(workflowCommand(t,method,settings).id,'confirm');
  const changed={...settings,max_edge:3200};assert.ok(candidateStale(t,changed));
  assert.equal(workflowCommand(t,method,changed).next,'settings');
  t.workflowStage='result';t.result.snapshot.workflowConfirmation=true;
  assert.equal(workflowCommand(t,method,changed,true).next,'settings');
  assert.equal(workflowCommand(t,method,settings).id,'export');
  assert.equal(candidateSpec(t),null);
});
test('display changes preserve a candidate while input order invalidates it',()=>{
  const t=candidate(task());t.zoom=2;t.selected=1;t.view='original';assert.equal(candidateStale(t,settings),false);
  t.items.reverse();assert.equal(candidateStale(t,settings),true);
});
test('all busy runs block a second submission and failed stages retry their snapshot',()=>{
  const t=task();t.runs=[{id:'run',snapshot:{method:'focus'},status:'running'}];
  assert.equal(workflowCommand(t,method,settings).disabled,true);
  t.runs[0].status='cancelled';t.workflowStage='process';assert.equal(workflowCommand(t,method,settings).id,'retry');
});
test('process plans distinguish preparation candidates from confirmed long runs',()=>{
  const candidateRun={id:'prepare',status:'finished',number:1,snapshot:{method:'focus',toolMethod:'focus',settings:{parameters:{focus_stage:'preview'}},items:[{included:true}]},info:{method:'focus',progress:'处理完成',progress_detail:{stage_index:4,message:'处理完成'},result:{focus_preparation:{},outputs:[]}},processLog:['[12:00] 解码素材 1/4','[12:01] 解码素材 2/4','[12:02] 检查焦点噪声 1/4']};
  const t={methodId:'focus',items:[{}],runs:[candidateRun],result:{runId:'prepare',snapshot:candidateRun.snapshot,data:candidateRun.info.result}};
  const candidate=processPlan('focus',candidateRun,t);
  assert.equal(candidate.title,'准备焦点候选');
  assert.equal(candidate.awaitingReview,true);
  assert.deepEqual(candidate.steps.map(step=>step.state),['done','done']);
  assert.equal(candidate.steps[0].label,'解码素材 2/4');
  assert.match(candidate.observe,/局部接缝/);

  const run={...candidateRun,id:'reconstruction',status:'running',snapshot:{method:'reconstruction_confirm',toolMethod:'colmap3d',workflowConfirmation:true,settings:{parameters:{}},sourceRunId:'prepare',items:Array(12).fill({included:true})},info:{method:'reconstruction_confirm',progress_detail:{stage_index:1,message:'正在匹配图像 4/12'}},processLog:['[12:00] 准备三维视角 1/12','[12:01] 准备三维视角 2/12','[12:02] 正在匹配图像 4/12']};
  const running=processPlan('colmap3d',run,t);
  assert.equal(running.title,'运行三维重建');
  assert.ok(running.steps.some(step=>step.state==='active'));
  assert.equal(running.current,'正在处理');
  recordRunProgress(run,{progress:'建立相机位姿 3/12',progress_detail:{message:'建立相机位姿 3/12'}});
  recordRunProgress(run,{progress:'建立相机位姿 3/12',progress_detail:{message:'建立相机位姿 3/12'}});
  assert.deepEqual(run.progressMessages,['建立相机位姿 3/12']);

  run.status='finished';run.info={...run.info,progress_detail:{stage_index:4,message:'处理完成'},result:{outputs:[]}};
  const finished=processPlan('colmap3d',run,t);
  assert.equal(finished.current,'本次计算已完成');
  assert.ok(finished.steps.every(step=>step.state==='done'));
  run.status='failed';run.info={...run.info,error:'COLMAP 未安装'};
  assert.match(processPlan('colmap3d',run,t).observe,/相机位姿/);
});
test('spatial tools have no common two dimensional registration steps',()=>{
  for(const methodId of ['colmap3d','spin360','panorama']){
    const t={...task(),methodId};assert.equal(workflowStages(t,{preparation:{review_supported:false}},settings).some(s=>['align','crop'].includes(s.id)),false);
  }
});
test('strict frame order and crop parsing preserve integer engine coordinates',()=>{
  assert.deepEqual(parseFrameOrder('3, 1，2',3),[2,0,1]);assert.throws(()=>parseFrameOrder('1,1',1));assert.throws(()=>parseFrameOrder('1.5',1));
  assert.deepEqual(parseRect('0, 2, 40, 30'),[0,2,40,30]);assert.throws(()=>parseRect('0,0,15,30'));assert.throws(()=>parseRect('',true));
});
test('interactive and temporal outputs use their own viewers',()=>{
  const outputs=[{name:'reference.png'},{name:'result.png'},{name:'viewer_3d.html'},{name:'movie.mp4'}];
  assert.equal(resultMedia({outputs},'colmap3d').kind,'html');assert.equal(resultMedia({outputs},'timelapse').kind,'video');
  assert.equal(resultMedia({outputs:outputs.slice(0,2)},'focus').primary.name,'result.png');
});
test('3D display defaults to the engine result and retains a valid explicit view',()=>{
  const outputs=[{name:'viewer_dense_3d.html'},{name:'viewer_3d.html'},{name:'dense_cloud.ply'}];
  assert.equal(resultMedia({outputs},'colmap3d').primary.name,'viewer_dense_3d.html');
  assert.equal(resultMedia({outputs},'colmap3d','viewer_3d.html').primary.name,'viewer_3d.html');
  assert.equal(resultMedia({outputs},'colmap3d','dense_cloud.ply').primary.name,'viewer_dense_3d.html');
  assert.equal(resultMedia({outputs:outputs.slice(1)},'colmap3d','viewer_dense_3d.html').primary.name,'viewer_3d.html');
});
test('photo export chooses the final photo instead of diagnostic high-bit-depth TIFFs',()=>{
  const outputs=[{name:'focus_manual_weight.tiff'},{name:'focus_sources.tiff'},{name:'focus_stack.png'}];
  assert.equal(outputGroup(outputs[0]),'预览与诊断');assert.equal(outputGroup(outputs[1]),'预览与诊断');
  assert.equal(outputGroup({name:'precision_accepted_count.tiff'}),'预览与诊断');
  assert.equal(outputGroup({name:'precision_available_count.tiff'}),'预览与诊断');
  assert.equal(exportOutput({outputs},'focus').name,'focus_stack.png');
  assert.equal(exportOutput({outputs:[{name:'linear_average_16bit.tiff'},{name:'display_preview.jpg'}]},'precision_average').name,'linear_average_16bit.tiff');
  assert.equal(exportOutput({outputs:[{name:'selection_contact_sheet.png'},{name:'selected_photos.zip'}]},'photo_cull').name,'selected_photos.zip');
});
test('linear output displays the browser preview, but downloads the TIFF',()=>{
  const outputs=[{name:'linear_average_16bit.tiff',role:'primary'},
    {name:'precision_rejection.png'},{name:'display_preview.jpg'}];
  assert.equal(resultMedia({outputs},'precision_average').image.name,'display_preview.jpg');
  assert.equal(resultMedia({outputs:outputs.map(({name})=>({name}))},'precision_average').image.name,'display_preview.jpg');
  assert.equal(exportOutput({outputs},'precision_average').name,'linear_average_16bit.tiff');
});
