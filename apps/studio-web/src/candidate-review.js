import {$,escapeHTML as esc} from './controls.js';
import {candidateSpec,candidateStale,parseFrameOrder,parseRect} from './workflow-model.js';

export class CandidateReview {
  constructor({current,settings,preview,persist,toast}){Object.assign(this,{current,settings,preview,persist,toast});this.root=$('candidate-review');}
  render(){
    const t=this.current(),spec=t&&candidateSpec(t);this.root.classList.toggle('hidden',!spec||t.workflowStage!=='inspect');
    if(!spec)return;const id=t.result.runId;const key=JSON.stringify([t.id,id,t.workflowStage,candidateStale(t,this.settings(t))]);if(this.key===key)return;this.key=key;
    const options=t.candidateOptions?.runId===id?t.candidateOptions:(t.candidateOptions={runId:id});
    const outputs=t.result.data.outputs||[],images=outputs.filter(o=>/\.(png|jpe?g|webp)$/i.test(o.name));
    const receipt=t.result.data[spec.receipt];
    const frozen=Object.keys(receipt?.hashes||{}).filter(name=>/^(focus_frames|video_frames|frames|colmap\/images)\//.test(name)&&/\.(png|jpe?g)$/i.test(name)).sort((a,b)=>a.localeCompare(b,undefined,{numeric:true}));
    const base=`/outputs/${encodeURIComponent(id)}/`,fileURL=name=>base+name.split('/').map(encodeURIComponent).join('/');
    const selectable=spec.frames&&(frozen.length||['photo_cull','frame_select'].includes(t.methodId));
    const sources=selectable?(frozen.length?frozen.map((name,index)=>({index,url:fileURL(name),name:name.split('/').at(-1)})):t.result.snapshot.items.map((item,index)=>({index,url:`/api/assets/${encodeURIComponent(item.assetId)}/preview?edge=240`,name:item.name}))):[];
    this.root.innerHTML=`${candidateStale(t,this.settings(t))?'<p class="error">素材或设置已修改，请重新生成候选。</p>':''}
      <label class="field"><span>诊断产物</span><select data-artifact><option value="">主要预览</option>${images.map(o=>`<option value="${esc(o.url)}">${esc(o.name)}</option>`).join('')}</select></label>
      ${frozen.length?`<label class="field"><span>查看来源帧</span><select data-frozen><option value="">选择工作帧</option>${frozen.map((name,i)=>`<option value="${esc(fileURL(name))}">${i+1} · ${esc(name.split('/').at(-1))}</option>`).join('')}</select></label>`:''}
      ${spec.frames?`<label class="field"><span>保留帧与顺序（至少 ${spec.frames} 帧）</span><input data-order type="text" placeholder="留空采用建议；例：1, 3, 2" value="${esc(options.order||'')}"></label><p class="soft tiny">帧号从 1 开始；深空按亮场顺序填写。</p>`:''}
      ${sources.length?`<div class="candidate-frames" aria-label="逐帧观察与保留">${sources.map(s=>`<div class="candidate-frame"><button data-observe="${s.index}" title="观察 ${esc(s.name)}"><img loading="lazy" src="${esc(s.url)}" alt="${esc(s.name)}"><span>${s.index+1}</span></button><label><input type="checkbox" data-keep="${s.index}" checked>保留</label></div>`).join('')}</div><p data-selection-count class="soft tiny"></p><button data-reset-frames>恢复建议选择</button>`:''}
      ${spec.crop?`<label class="field"><span>整数裁切 · X, Y, 宽, 高</span><input data-rect type="text" placeholder="${spec.requiredCrop?'按报告填写建议裁切':'留空采用原候选设置'}" value="${esc(options.rect||'')}"></label><button data-draw-crop>在画面绘制裁切</button>${receipt.suggested_crop_xywh?'<button data-suggested-crop>采用建议裁切</button>':''}`:''}
      ${spec.fps?`<label class="field"><span>编码帧率</span><input data-fps type="number" min="1" max="120" step="1" value="${options.fps||t.result.snapshot.settings.fps||24}"></label>`:''}
      ${spec.patches?`<details><summary>局部来源修正</summary><p class="soft tiny">选择来源帧，在画面绘制修正区域。最多 20 个区域，互不重叠。</p><div data-patch-list></div><button data-add-patch>添加修正区域</button></details>`:''}
      <details><summary>本次检查报告</summary>${outputs.filter(o=>/\.(json|csv)$/i.test(o.name)).map(o=>`<a class="output-item" href="${esc(o.url)}" target="_blank" rel="noopener">${esc(o.name)}</a>`).join('')}</details>`;
    const updateSelection=()=>{if(!sources.length)return;const selected=options.order?.trim()?parseFrameOrder(options.order,1):options.manualSelection?[]:options.suggested||sources.map(s=>s.index);this.root.querySelectorAll('[data-keep]').forEach(el=>el.checked=selected.includes(Number(el.dataset.keep)));this.root.querySelector('[data-selection-count]').textContent=`保留 ${selected.length} / ${sources.length} 帧 · 点击画面放大观察` ;};
    for(const field of ['order','rect','fps']){const input=this.root.querySelector(`[data-${field}]`);if(input)input.oninput=()=>{options[field]=input.value;if(field==='order'){options.manualSelection=!!input.value.trim();try{updateSelection();}catch{this.root.querySelector('[data-selection-count]')?.replaceChildren('请填写有效的帧序号');}}this.persist();};}
    if(sources.length){
      try{updateSelection();}catch{}
      this.root.querySelectorAll('[data-observe]').forEach(b=>b.onclick=()=>{const source=sources[Number(b.dataset.observe)];this.preview({url:source.url.replace('edge=240','edge=2400'),label:`${source.index+1} · ${source.name}`});});
      this.root.querySelectorAll('[data-keep]').forEach(input=>input.onchange=()=>{let current;try{current=options.order?.trim()?parseFrameOrder(options.order,1):options.manualSelection?[]:options.suggested||sources.map(s=>s.index);}catch{current=[...this.root.querySelectorAll('[data-keep]:checked')].map(el=>Number(el.dataset.keep)).filter(i=>i!==Number(input.dataset.keep));}const index=Number(input.dataset.keep);options.order=(input.checked?[...current,index]:current.filter(i=>i!==index)).map(i=>i+1).join(', ');options.manualSelection=true;this.root.querySelector('[data-order]').value=options.order;updateSelection();this.persist();});
      this.root.querySelector('[data-reset-frames]').onclick=()=>{options.order='';options.manualSelection=false;this.root.querySelector('[data-order]').value='';updateSelection();this.persist();};
      if(['photo_cull','frame_select'].includes(t.methodId))fetch(fileURL('selection_review.json')).then(r=>{if(!r.ok)throw new Error('无法读取建议选片');return r.json();}).then(report=>{if(this.key!==key)return;options.suggested=report.suggested_indices;updateSelection();}).catch(e=>this.toast?.(e.message));
    }
    const artifact=this.root.querySelector('[data-artifact]');artifact.onchange=()=>{const o=images.find(o=>o.url===artifact.value);this.preview(o?{url:o.url,label:o.name}:null);};
    const freeze=this.root.querySelector('[data-frozen]');if(freeze)freeze.onchange=()=>this.preview(freeze.value?{url:freeze.value,label:freeze.selectedOptions[0].textContent}:null);
    const draw=this.root.querySelector('[data-draw-crop]');if(draw)draw.onclick=()=>{try{const image=images.find(o=>o.name===receipt.full_image)||images.find(o=>/candidate\.png$|panorama.*\.png$|rgb_aligned\.png$|aligned_full\.png$/i.test(o.name))||(frozen.length?{url:fileURL(frozen[0])}:null);if(!image){this.preview(null);draw.textContent='请按报告尺寸填写裁切';return;}this.preview({url:image.url,label:'拖动绘制整数裁切',crop:true,rect:options.rect?parseRect(options.rect):null,onRect:rect=>{options.rect=rect.join(', ');this.root.querySelector('[data-rect]').value=options.rect;this.persist();}});}catch(e){this.toast?.(e.message);}};
    const suggested=this.root.querySelector('[data-suggested-crop]');if(suggested)suggested.onclick=()=>{options.rect=receipt.suggested_crop_xywh.join(', ');this.root.querySelector('[data-rect]').value=options.rect;this.persist();draw.click();};
    if(spec.patches){
      if(!Array.isArray(options.patches))options.patches=[];
      const renderPatches=()=>{const list=this.root.querySelector('[data-patch-list]');list.replaceChildren();options.patches.forEach((patch,index)=>{
        const row=document.createElement('div');row.className='patch-region';row.innerHTML=`<label class="field"><span>区域 ${index+1} · 来源</span><select data-source>${frozen.map((name,i)=>`<option value="${i}">工作帧 ${i+1}</option>`).join('')}</select></label><label class="field"><span>X, Y, 宽, 高</span><input data-region value="${esc(patch.rect||'')}" placeholder="先在画面绘制"></label><label class="field"><span>羽化半径 / px</span><input data-feather type="number" min="0" max="64" step="1" value="${patch.feather||0}"></label><div class="patch-actions"><button data-draw>绘制区域</button><button data-remove>删除区域</button></div>`;
        const source=row.querySelector('[data-source]');source.value=patch.frame||0;source.onchange=()=>{patch.frame=Number(source.value);this.persist();};row.querySelector('[data-region]').oninput=e=>{patch.rect=e.target.value;this.persist();};row.querySelector('[data-feather]').oninput=e=>{patch.feather=Number(e.target.value);this.persist();};row.querySelector('[data-remove]').onclick=()=>{options.patches.splice(index,1);renderPatches();this.persist();};
        row.querySelector('[data-draw]').onclick=()=>{try{this.preview({url:fileURL(`focus_frames/${String(patch.frame||0).padStart(4,'0')}.png`),label:`区域 ${index+1} · 来源帧 ${Number(patch.frame||0)+1}`,crop:true,rect:patch.rect?parseRect(patch.rect):null,onRect:rect=>{patch.rect=rect.join(', ');row.querySelector('[data-region]').value=patch.rect;this.persist();}});}catch(e){this.toast?.(e.message);}};list.append(row);
      });};
      this.root.querySelector('[data-add-patch]').onclick=()=>{if(options.patches.length>=20)return;options.patches.push({frame:0,rect:'',feather:0});renderPatches();this.persist();};renderPatches();
    }
  }
  payload(){const t=this.current(),s=candidateSpec(t),o=t.candidateOptions||{};if(!s)throw new Error('当前没有待确认候选');
    const payload={};if(s.inference)payload.parameters={...this.settings(t).parameters,sr_stage:'preview'};
    if(s.frames){if(o.manualSelection&&!o.order?.trim())throw new Error(`请至少保留 ${s.frames} 帧`);const keep=parseFrameOrder(o.order||'',s.frames);if(keep)payload.keep_frames=keep;}
    if(s.crop){const rect=parseRect(o.rect||'',s.requiredCrop);if(rect)payload.rect=rect;}
    if(s.fps){const fps=Number(o.fps||t.result.snapshot.settings.fps||24);if(!Number.isInteger(fps)||fps<1||fps>120)throw new Error('帧率必须是 1–120 的整数');payload.fps=fps;}
    if(s.patches&&o.patches?.length)payload.patches=o.patches.map(p=>{if(!Number.isInteger(p.feather)||p.feather<0||p.feather>64)throw new Error('羽化半径必须是 0–64 的整数');return {frame:p.frame,rect:parseRect(p.rect,true),feather:p.feather};});
    return payload;
  }
}
