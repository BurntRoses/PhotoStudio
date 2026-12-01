import {$,escapeHTML,icon} from './controls.js';
import {enter} from './motion.js';
import {latestRun,processRun,processPlan,workflowStages} from './workflow-model.js';
import {runTool} from './tool-state.js';

// One view of a selected run. Stable disclosures and action nodes retain focus
// and scroll position when engine notifications arrive.
export class ProcessView {
  constructor({current,method,settings,stageChanged,restoreRun}) {
    Object.assign(this,{current,method,settings,stageChanged,restoreRun});
    $('workflow-process').addEventListener('click',event=>{
      const stage=event.target.closest('[data-process-stage]')?.dataset.processStage;
      const id=event.target.closest('[data-process-run]')?.dataset.processRun;
      if(id){this.restoreRun(id);return;}
      const task=current();
      if(!task||!stage||!workflowStages(task,method(task),settings(task)).some(item=>item.id===stage&&item.available))return;
      task.workflowStage=stage;stageChanged(task);$('workflow-stage-menu').focus();
    });
    $('workflow-process-version').addEventListener('change',event=>{
      if(event.target.id==='process-run')this.restoreRun(event.target.value);
    });
  }
  render(task,stage) {
    const root=$('workflow-process');root.classList.toggle('hidden',stage!=='process');
    if(stage!=='process'){this.contextKey=null;return;}
    const run=processRun(task),plan=processPlan(task.methodId,run,task);
    root.dataset.active=String(plan.running);
    root.dataset.state=plan.status;
    root.setAttribute('aria-label',plan.title);
    $('workflow-phase').textContent=plan.title;
    $('workflow-progress-message').textContent=plan.failed?run?.info?.error||plan.current:plan.running?plan.detail.message||run?.info?.progress||(run?.info?.queue_position?`队列第 ${run.info.queue_position} 项`:'等待本地引擎'):plan.current;
    const count=run?.snapshot?.items?.filter(item=>item.included!==false).length;
    const elapsed=run?.info?.result?.elapsed_seconds;
    $('workflow-process-note').textContent=[run?.number?`运行 #${run.number}`:'',count?`${count} 张素材`:'',Number.isFinite(elapsed)?`${elapsed.toFixed(1)} 秒`:''].filter(Boolean).join(' · ');
    $('workflow-process-observe').textContent=plan.running?'处理期间可调整下一次运行的参数。':plan.observe;

    const stepKey=JSON.stringify([run?.id,plan.steps]);
    if(stepKey!==this.stepKey){
      this.stepKey=stepKey;
      $('workflow-process-steps').innerHTML=plan.steps.map(step=>`<li class="process-step" data-state="${step.state}" ${step.state==='active'?'aria-current="step"':''}><span class="process-step-status" aria-hidden="true">${step.state==='done'?icon('check'):''}</span><span class="process-step-label">${escapeHTML(step.label)}</span><small class="process-step-state">${{done:'已执行',recorded:'已记录',active:'进行中',stopped:'已停止'}[step.state]}</small></li>`).join('');
      if(this.runId===run?.id)enter($('workflow-process-steps'),0);
    }
    const logKey=JSON.stringify([run?.id,plan.messages]);
    if(logKey!==this.logKey){
      this.logKey=logKey;
      if(this.runId!==run?.id)$('workflow-process-log').querySelector('details').open=false;
      const list=$('workflow-process-log-list'),scroll=list.scrollTop;
      // Repeated cancellation checkpoints are useful in the file, not as
      // hundreds of identical rows in the human-readable record.
      const lines=[];
      for(const message of plan.messages){if(lines.at(-1)?.message===message)lines.at(-1).count++;else lines.push({message,count:1});}
      list.innerHTML=lines.map(line=>`<li>${escapeHTML(line.message)}${line.count>1?` <span class="soft">×${line.count}</span>`:''}</li>`).join('');
      list.scrollTop=this.runId===run?.id?scroll:0;
    }
    $('workflow-process-log').classList.toggle('hidden',!plan.messages.length);
    $('workflow-process-log-count').textContent=plan.messages.length?`· ${plan.messages.length}`:'';
    const busy=['queued','running'].includes(latestRun(task)?.status);
    const runs=task.runs.filter(item=>runTool(item,task.methodId)===task.methodId);
    const versionKey=JSON.stringify([task.id,run?.id,busy,runs.map(item=>[item.id,item.number,item.status,item.info?.name])]);
    if(versionKey!==this.versionKey){
      this.versionKey=versionKey;
      $('workflow-process-version').classList.toggle('hidden',runs.length<2);
      $('process-run').disabled=busy;
      $('process-run').innerHTML=runs.map(item=>`<option value="${escapeHTML(item.id)}" ${item===run?'selected':''}>#${item.number} · ${escapeHTML(item.info?.name||'本地处理')}</option>`).join('');
    }
    const sourceId=run?.snapshot?.sourceRunId||run?.info?.settings?.source_job;
    const source=runs.find(item=>item.id===sourceId&&item.info?.result);
    const actions=workflowStages(task,this.method(task),this.settings(task)).filter(item=>item.available&&['align','crop'].includes(item.id)).map(item=>[item.id,`回看${item.label}`]);
    const actionKey=JSON.stringify([task.id,run?.id,actions,!!source,busy]);
    if(actionKey!==this.actionKey){
      this.actionKey=actionKey;
      $('workflow-process-actions').innerHTML=[...actions,['settings','调整参数']].map(([id,label])=>`<button type="button" class="quiet-button" data-process-stage="${id}">${label}</button>`).join('')+(source&&!busy?`<button type="button" class="quiet-button" data-process-run="${escapeHTML(source.id)}">回看已确认候选</button>`:'');
    }
    const contextKey=JSON.stringify([task.id,task.methodId,run?.id]);
    if(this.contextKey!==contextKey){
      this.contextKey=contextKey;
      $('inspector').querySelector('.panel-body').scrollTop=0;
    }
    this.runId=run?.id;
  }
}
