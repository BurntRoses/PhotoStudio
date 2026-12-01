import {$} from './controls.js';
import {MODULE_GROUPS,moduleIcon} from './navigation.js';
import {workflowStages,defaultStage,outputType,candidateSpec,candidateStale,processRun} from './workflow-model.js';
import {mountProcessingCatalog,mountStageNavigation} from './vendor/prescription-ui.js';
import {ProcessView} from './process-view.js';

export class WorkflowShell {
  constructor({current,method,settings,catalog,hasColmap,persist,navigate,chooseMode,stageChanged,revealResults,restoreRun}){
    Object.assign(this,{current,method,settings,catalog,hasColmap,persist,navigate,chooseMode,stageChanged,revealResults});
    this.processView=new ProcessView({current,method,settings,stageChanged,restoreRun});
    this.catalogComponent=mountProcessingCatalog($('processing-catalog'));
    $('dock-right').prepend($('workflow-check'));
    this.stageComponent=mountStageNavigation($('workflow-stages'),stage=>{
      const t=current();if(!t)return;t.workflowStage=stage;stageChanged(t);this.render();persist();
    });
    const compact=matchMedia('(max-width: 860px)'), navigation=$('workflow-stages'), commands=document.querySelector('.run-bar');
    const placeWorkflow=()=>{
      if(compact.matches)$('compact-workflow').append(navigation,commands);
      else{$('workflow-check').prepend(navigation);$('inspector').append(commands);}
    };
    placeWorkflow();compact.addEventListener('change',placeWorkflow);
    document.querySelector('#tab-settings .processing-options').append($('scene-process'));
    $('workflow-method').onclick=()=>this.open({source:current()});
    $('workflow-focus').onclick=()=>this.focus(!current()?.focusViewing);
    $('workflow-strip').onclick=()=>{const t=current();if(t){t.stripHidden=!t.stripHidden;this.render();persist();}};
    $('processing-back').onclick=()=>this.close();$('processing-search').oninput=()=>this.renderCatalog();
    $('processing-catalog').onclick=async e=>{const b=e.target.closest('[data-processing]');if(!b||this.choosing)return;this.choosing=true;b.disabled=true;
      try{await chooseMode(b.dataset.processing,{...this.context,inPlace:$('processing-current').checked});this.context=null;this.render();}
      catch(error){if(this.context)this.context.error=error.message;$('processing-source').textContent=error.message;}
      finally{this.choosing=false;b.disabled=false;}
    };
    document.addEventListener('keydown',e=>{if(e.key==='Escape'&&!e.defaultPrevented){if(this.context){e.preventDefault();this.close();}else if(current()?.focusViewing){e.preventDefault();this.focus(false);}}});
  }
  open(context={}){document.dispatchEvent(new Event('studio-overlay'));this.context={...context,previous:context.previous||this.active||'library'};$('processing-search').value='';$('processing-current').checked=false;this.renderCatalog();this.render();$('processing-search').focus();}
  close(){const context=this.context;if(!context)return;this.context=null;this.navigate(context.previous);this.render();if(this.current())$('workflow-method').focus();}
  focus(value){const t=this.current();if(!t)return;t.focusViewing=value;if(value)this.focusOrigin=document.activeElement;this.render();this.persist();if(!value)this.focusOrigin?.focus?.({preventScroll:true});requestAnimationFrame(()=>dispatchEvent(new Event('resize')));}
  renderCatalog(){
    const query=$('processing-search').value.trim().toLowerCase(),catalog=this.catalog();
    $('processing-source').textContent=this.context?.continuation?'使用当前成品开启下一项处理，保留原任务与来源。':this.context?.source?`使用「${this.context.source.name}」的原素材开启新任务。`:this.context?.ids?.length?`已选 ${this.context.ids.length} 张原素材。`:'选择处理后导入对应照片。';
    $('processing-advanced-label').classList.toggle('hidden',!this.context?.source||!!this.context?.continuation);
    const groups=MODULE_GROUPS.map(group=>({name:group.name,items:catalog.filter(m=>group.ids.includes(m.id)&&(!this.context?.continuation||m.min===1)&&`${m.title} ${m.subtitle} ${m.id} ${m.search||''}`.toLowerCase().includes(query)).map(m=>({
      id:m.id,icon:moduleIcon(m.id),title:m.title,description:m.id==='colmap3d'&&!this.hasColmap()?'未检测到 COLMAP，可先检查视角':m.preparation?.steps?.[0]||m.subtitle||'',min:m.min||1,output:outputType(m.id),
    }))})).filter(group=>group.items.length);
    this.catalogComponent.render(groups);
  }
  render(active=this.active){
    this.active=active;const t=this.current(),hub=!!this.context,focused=!!t?.focusViewing&&!hub;
    $('processing-page').classList.toggle('hidden',!hub);for(const id of ['library-page','jobs-page','task-page'])$(id).classList.toggle('hidden',hub||!(id==='task-page'?!!t:id==='library-page'?active==='library':active==='jobs'));
    document.body.classList.toggle('processing-open',hub);document.body.classList.toggle('focus-viewing',focused);document.body.classList.toggle('sequence-hidden',!!t?.stripHidden);document.body.classList.toggle('task-workflow',!!t&&!hub);
    $('dock-right').inert=hub||focused;document.querySelector('.workspace-tabs').classList.toggle('focus-hidden',focused);
    document.body.dataset.workflowStage=t?.workflowStage||'';
    if(!t)return;
    const tool=$('workflow-method'),toolName=this.method(t)?.title||t.methodId;
    tool.querySelector('span').textContent=toolName;tool.title=toolName;
    const focus=$('workflow-focus'),strip=$('workflow-strip');
    focus.setAttribute('aria-label',focused?'还原工作区':'最大化画布');focus.title=focus.getAttribute('aria-label');focus.setAttribute('aria-pressed',String(focused));
    focus.querySelector('use').setAttribute('href',focused?'#minimize':'#maximize');
    strip.classList.toggle('hidden',focused);
    strip.setAttribute('aria-pressed',String(!t.stripHidden));strip.setAttribute('aria-label',t.stripHidden?'显示素材条':'收起素材条');strip.title=strip.getAttribute('aria-label');
    const stages=workflowStages(t,this.method(t),this.settings(t));let stage=t.workflowStage||defaultStage(t);if(!stages.some(s=>s.id===stage&&s.available))stage=defaultStage(t);t.workflowStage=stage;
    document.body.dataset.workflowStage=stage;
    $('information-toggle').querySelector('span').textContent=stage==='result'?'成品与信息':'影像信息';
    const checkpoint=t.id+stage;
    if(this.checkpoint!==checkpoint){this.checkpoint=checkpoint;if(stage==='result')this.revealResults();}
    const stageKey=JSON.stringify([t.id,stage,stages,document.documentElement.dataset.theme]);if(this.stageKey!==stageKey){this.stageKey=stageKey;this.stageComponent.render(stages,stage);}
    const run=processRun(t),running=['queued','running'].includes(run?.status),finished=run?.status==='finished';
    const processHeading=running?'正在处理':finished?(candidateSpec(t)?'候选已就绪':'处理完成'):['failed','cancelled','interrupted'].includes(run?.status)?'处理未完成':'处理过程';
    const copy={inputs:['检查输入素材',t.preflight?.errors?.[0]||t.preflight?.warnings?.[0]||'检查参与照片、顺序与拍摄条件。'],align:['检查对齐','检查叠加效果、参考帧与保留帧。'],crop:['确认有效裁切','调整裁切框后检查预览。'],settings:[t.methodId==='develop'?'调整照片':'设置当前处理',''],process:[processHeading,''],inspect:['观察候选与诊断',''],result:['结果与导出','']}[stage];
    $('workflow-check-title').textContent=copy[0];$('workflow-check-copy').textContent=copy[1];
    const stale=candidateStale(t,this.settings(t));$('workflow-version').classList.toggle('hidden',!stale||stage!=='inspect');$('workflow-version').textContent='素材或设置已改变，当前显示上一版本。';
    $('colmap-requirement').classList.toggle('hidden',t.methodId!=='colmap3d'||this.hasColmap()||stage==='result');
    const m=this.method(t),included=t.items.filter(i=>i.included!==false).length;
    $('workflow-inputs').classList.toggle('hidden',stage!=='inputs');$('workflow-inputs').textContent=`${included} / ${t.items.length} 张参与处理 · 至少 ${m?.min||1} 张\n${m?.preparation?.steps?.[0]||''}`;
    this.processView.render(t,stage);
    $('workflow-preparation').classList.toggle('hidden',!['align','crop'].includes(stage));$('tab-settings').classList.toggle('hidden',stage!=='settings');
    $('candidate-review').classList.toggle('hidden',stage!=='inspect');$('workflow-check').dataset.stage=stage;
  }
}
