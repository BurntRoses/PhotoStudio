import { endpoints } from './api.js';
import { escapeHTML as esc } from './controls.js';

export function preparationKey(t, s) {
  return JSON.stringify([t.methodId,t.items.filter(i=>i.included!==false).map(i=>i.assetId),
    s.max_edge,s.size_match,s.parameters?.sequence_order||'import',s.parameters?.denoise_reference_frame??-1,t.prepOptions||null]);
}
export function approvedPreparation(t, s) {
  const r=t.preparationReview;
  if(!r)return null;
  if(r.key!==preparationKey(t,s))throw new Error('素材、模块或准备设置已改变，请重新准备或清除旧确认');
  if(r.state?.stage!=='approved')throw new Error('请先完成几何检查和裁切确认，或清除准备流程');
  return r.state.prepared_batch_id;
}
export function setupPreparation({root,current,settings,method,persist,toast,updated=()=>{},preview=()=>{}}) {
  const watching=new Set();let rendered='';
  function changed(){persist();render();updated();}
  async function act(t,fn){const r=t.preparationReview;if(r?.busy)return;if(r){r.busy=true;r.error='';}render();updated();try{await fn(r);}catch(e){if(r)r.error=e.message;toast(e.message);}finally{if(r)r.busy=!!r.pending;changed();}}
  function watch(t,r){
    if(!r.jobId||watching.has(r.jobId))return;watching.add(r.jobId);
    const poll=async()=>{try{
      const job=await endpoints.job(r.jobId);if(t.preparationReview!==r)return;r.progress=job.progress;
      if(['queued','running'].includes(job.status)){if(current()===t){render();updated();}setTimeout(poll,900);return;}
      r.busy=false;r.pending=false;if(job.status!=='finished')throw new Error(job.error||'准备已取消，可重新准备');
      r.state=await endpoints.review(r.jobId);r.rect=r.state.crop_rect||r.state.geometry.proposed_crop_rect;r.cropDirty=false;
      t.workflowStage=r.state.stage==='awaiting_registration_confirmation'?'align':'crop';changed();
    }catch(e){r.busy=false;r.pending=false;r.error=e.message;changed();}finally{if(!r.busy||t.preparationReview!==r)watching.delete(r.jobId);}};poll();
  }
  async function start(t=current()){
    if(!t?.runBatch||t.checking||t.preparationReview?.busy)return;
    const s=settings(t),o=t.prepOptions||{},m=method(t),r={key:preparationKey(t,s),busy:true,pending:true,state:null};
    t.preparationReview=r;t.workflowStage='align';changed();
    try{const job=await endpoints.createReview({batch_id:t.runBatch.batch_id,method:t.methodId,max_edge:s.max_edge,
      algorithm:o.algorithm||(m.default_registration?'auto':'none'),reference_index:o.reference_index??null,size_match:s.size_match,
      parameters:s.parameters,client_task_id:t.id,task_name:t.name});r.jobId=job.job_id;watch(t,r);changed();}
    catch(e){r.busy=false;r.pending=false;r.error=e.message;changed();}
  }
  async function clear(){const t=current(),r=t?.preparationReview;if(!r)return;try{if(r.busy&&r.jobId)await endpoints.cancel(r.jobId);if(t.preparationReview===r){delete t.preparationReview;t.workflowStage='settings';preview(null);}changed();}catch(e){toast(e.message);}}
  function show(r,name){if(!r?.jobId)return;preview({url:`/outputs/${encodeURIComponent(r.jobId)}/${name}?revision=${r.state?.revision||0}`,label:name,rect:r.rect,size:r.state?.geometry?.registered_size,crop:name==='reference.png'&&current()?.workflowStage==='crop'&&r.state?.stage!=='approved',onRect:rect=>{r.rect=rect;r.cropDirty=true;rendered='';render();persist();updated();}});}
  function render(){
    const t=current();if(!t){root.replaceChildren();return;}
    const m=method(t),s=settings(t),r=t.preparationReview,options=t.prepOptions||{},included=t.items.filter(i=>i.included!==false);
    const key=JSON.stringify([t.id,t.checking,t.workflowStage,t.runBatch?.batch_id,preparationKey(t,s),r?.jobId,r?.state?.revision,r?.busy,r?.progress,r?.error,r?.rect,r?.cropDirty]);
    if(key===rendered)return;rendered=key;root.replaceChildren();
    if(!m?.preparation?.review_supported)return;
    if(r?.pending&&r.jobId)watch(t,r);
    root.innerHTML=`<label class="field"><span>准备方式</span><select data-prep-algorithm><option value="none">固定机位 · 检查有效区域</option><option value="auto">自动 · ECC / ORB</option><option value="ecc">相关配准 · ECC</option><option value="orb">特征匹配 · ORB</option></select></label>
      <label class="field"><span>参考帧</span><select data-prep-reference><option value="">默认中间帧</option>${included.map((i,n)=>`<option value="${n}">${n+1} · ${esc(i.name)}</option>`).join('')}</select></label>`;
    const algo=root.querySelector('[data-prep-algorithm]'),ref=root.querySelector('[data-prep-reference]');algo.value=options.algorithm||(m.default_registration?'auto':'none');ref.value=options.reference_index??'';
    for(const el of [algo,ref])el.disabled=!!r?.busy;
    const saveOptions=()=>{t.prepOptions={algorithm:algo.value,reference_index:ref.value===''?null:Number(ref.value)};changed();};algo.onchange=saveOptions;ref.onchange=saveOptions;
    if(!r){root.insertAdjacentHTML('beforeend','<p class="soft">先检查实际对齐，再确认有效裁切。原片保持只读。</p>');return;}
    const stale=r.key!==preparationKey(t,s);
    if(stale)root.insertAdjacentHTML('beforeend','<p class="error">素材或准备设置已改变，请重新准备。</p>');
    if(r.error)root.insertAdjacentHTML('beforeend',`<p class="error" role="alert">${esc(r.error)}</p>`);
    if(r.busy)root.insertAdjacentHTML('beforeend',`<p role="status">${esc(r.progress||'正在准备工作帧…')}</p>`);
    const state=r.state;
    if(state&&!stale&&!r.busy){
      const cropStage=['awaiting_crop','awaiting_crop_confirmation','approved'].includes(state.stage),names=state.source_order?.source_files||[];
      root.insertAdjacentHTML('beforeend',`<p class="soft">${state.geometry.registered_size.join(' × ')} px · 参考帧 ${state.geometry.reference_index+1}</p>
        <label class="field"><span>观察内容</span><select data-prep-view><option value="after_overlay.png">对齐后叠加</option><option value="before_overlay.png">对齐前叠加</option><option value="difference_heatmap.png">帧间差异</option><option value="common_valid_mask.png">公共有效区域</option><option value="reference.png">参考帧 / 裁切框</option>${state.stage==='awaiting_crop_confirmation'?'<option value="crop_preview.png">裁切预览</option>':''}${names.map((name,n)=>`<option value="aligned/${String(n).padStart(4,'0')}.png">${n+1} · ${esc(name)}</option>`).join('')}</select></label>
        <button data-prep-replay class="secondary-btn wide">回看对齐前后</button><a href="/outputs/${encodeURIComponent(r.jobId)}/registration_report.json" target="_blank" rel="noopener">查看配准报告</a>`);
      const view=root.querySelector('[data-prep-view]');r.views??={};view.value=r.views[t.workflowStage]||(t.workflowStage==='crop'?(state.stage==='awaiting_crop_confirmation'?'crop_preview.png':'reference.png'):'after_overlay.png');if(!view.value)view.value='after_overlay.png';
      view.onchange=()=>{r.views[t.workflowStage]=view.value;show(r,view.value);persist();};
      root.querySelector('[data-prep-replay]').onclick=()=>preview({url:`/outputs/${r.jobId}/after_overlay.png`,before:`/outputs/${r.jobId}/before_overlay.png`,label:'对齐前后对比'});
      if(t.workflowStage==='align'||t.workflowStage==='crop')show(r,view.value);
      if(state.stage==='awaiting_registration_confirmation'){
        root.insertAdjacentHTML('beforeend',`<details class="review-frame-options"><summary>选择参与后续处理的帧</summary><p class="soft">按当前帧序选择，保留参考帧。</p>${names.map((name,n)=>`<label class="check"><input type="checkbox" data-prep-keep="${n}" ${(state.selected_frames||names.map((_,i)=>i)).includes(n)?'checked':''}>${n+1} · ${esc(name)}</label>`).join('')}<button data-prep-frames>应用选帧</button></details>`);
        const frameOptions=root.querySelector('.review-frame-options');
        if(r.frameChoices){
          frameOptions.open=true;
          frameOptions.querySelectorAll('[data-prep-keep]').forEach(input=>{input.checked=r.frameChoices.includes(Number(input.dataset.prepKeep));});
        }
        root.querySelector('[data-prep-frames]').onclick=()=>{
          const keep_frames=[...frameOptions.querySelectorAll('[data-prep-keep]:checked')].map(input=>Number(input.dataset.prepKeep));
          const minimum=Math.max(2,m.min||2);
          if(keep_frames.length<minimum){toast(`至少保留 ${minimum} 张照片`);return;}
          if(!keep_frames.includes(state.geometry.reference_index)){toast(`请保留参考帧 ${state.geometry.reference_index+1}`);return;}
          r.frameChoices=keep_frames;
          return act(t,async()=>{
            r.state=await endpoints.selectReviewFrames(r.jobId,{revision:state.revision,keep_frames});
            r.rect=r.state.geometry.proposed_crop_rect;
            delete r.frameChoices;
          });
        };
        if(state.needs_review)root.insertAdjacentHTML('beforeend',`<label class="check"><input data-prep-warning type="checkbox" ${r.acceptWarnings?'checked':''}>已检查并接受配准报告中的警告</label>`);
        const warning=root.querySelector('[data-prep-warning]');if(warning)warning.onchange=()=>{r.acceptWarnings=warning.checked;persist();updated();};
      }
      if(cropStage&&t.workflowStage==='crop'&&state.stage!=='approved'){
        const rect=r.rect||[0,0,...state.geometry.registered_size];root.insertAdjacentHTML('beforeend','<p class="soft">在画面拖动绘制裁切框，或输入整数坐标；重新生成预览后再确认。</p><div class="crop-fields"></div>');
        rect.forEach((v,n)=>root.querySelector('.crop-fields').insertAdjacentHTML('beforeend',`<label class="field"><span>${['X','Y','宽度','高度'][n]}</span><input type="number" min="${n<2?0:16}" step="1" data-prep-crop="${n}" value="${v}"></label>`));
        root.querySelectorAll('[data-prep-crop]').forEach(input=>input.onchange=()=>{r.rect=[...root.querySelectorAll('[data-prep-crop]')].map(i=>Number(i.value));r.cropDirty=true;r.views.crop='reference.png';show(r,'reference.png');persist();updated();});
        const suggested=document.createElement('button');suggested.textContent='采用建议裁切';suggested.onclick=()=>{r.rect=[...state.geometry.proposed_crop_rect];r.cropDirty=true;r.views.crop='reference.png';rendered='';changed();};root.append(suggested);
      }
      if(state.stage==='approved'&&t.workflowStage==='crop')root.insertAdjacentHTML('beforeend',`<p class="soft">已确认 ${esc(state.crop_rect?.join(', ')||'')} px。修改对齐或裁切需重新准备素材。</p>`);
    }
    const reset=document.createElement('button');reset.className='secondary-btn wide';reset.textContent=r.busy?'取消准备':'清除准备流程';reset.disabled=!!r.busy&&!r.jobId;reset.onclick=clear;root.append(reset);
  }
  function action(){const t=current(),r=t?.preparationReview;if(!t||!method(t)?.preparation?.review_supported)return null;
    if(r?.busy)return {label:'正在准备…',disabled:true};
    if(!r||r.error||r.key!==preparationKey(t,settings(t)))return {label:r?'重新准备并对齐':'检查并对齐',disabled:!t.preflight?.ready||t.checking,run:()=>start(t)};
    const state=r.state;if(!state)return {label:'重新准备',run:()=>start(t)};
    if(state.stage==='awaiting_registration_confirmation')return {label:'确认对齐，进入裁切',disabled:state.needs_review&&!r.acceptWarnings,run:()=>act(t,async()=>{r.state=await endpoints.confirmReview(r.jobId,{revision:state.revision,stage:'registration',accept_warnings:!!r.acceptWarnings});r.previewName='reference.png';t.workflowStage='crop';})};
    if(state.stage==='awaiting_crop'||state.stage==='awaiting_crop_confirmation'&&r.cropDirty)return {label:'生成裁切预览',run:()=>act(t,async()=>{if(!r.rect?.every(Number.isInteger))throw new Error('请填写整数裁切坐标');await endpoints.cropReview(r.jobId,{revision:state.revision,rect:r.rect});r.pending=true;r.busy=true;r.views??={};r.views.crop='crop_preview.png';watch(t,r);})};
    if(state.stage==='awaiting_crop_confirmation')return {label:'确认裁切，检查参数',run:()=>act(t,async()=>{r.state=await endpoints.confirmReview(r.jobId,{revision:state.revision,stage:'crop'});t.workflowStage='settings';preview(null);})};
    return null;
  }
  return {render,action,start,clear};
}
