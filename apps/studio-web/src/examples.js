import { $, icon, escapeHTML, toast } from './controls.js';
import { endpoints, request } from './api.js';
import { enter } from './motion.js';
import { normalizeExamples, exampleStats, exampleMatches } from './example-state.js';
import { translate } from './i18n.js';
import { mountSampleInfo } from './vendor/prescription-ui.js';
import { updateText, updateAttribute } from './library-view.js';

const bytes = n => n >= 1024**3 ? `${(n/1024**3).toFixed(2)} GiB` : `${(n/1024**2).toFixed(1)} MiB`;
const ACTIVE = new Set(['queued','downloading','extracting','verifying','pausing']);
export function setupExamples({ library, navigate, openTask, methods }) {
  if(!methods.some(m=>m.id==='develop'))methods=[{id:'develop',title:'照片调整'},...methods];
  let items=[], filter='', pending=null, loading, timer, polling=false;
  const chosen=new Map();
  const cardsByKey=new Map(),itemsByKey=new Map(),sequencesById=new Map();
  const cards=$('example-cards'), preference=$('show-examples');
  preference.checked=localStorage.getItem('photostudio.showExamples')!=='false';
  const visibility=()=>{document.documentElement.dataset.examples=preference.checked?'visible':'hidden';$('examples-button').classList.toggle('hidden',!preference.checked);if(!preference.checked&&library.workspace.library.section==='examples')library.scope('all');};
  preference.onchange=()=>{localStorage.setItem('photostudio.showExamples',String(preference.checked));visibility();};visibility();
  const matches=item=>exampleMatches(item,{query:library.sampleSearch||'',method:filter,translate});
  const selectedMethod=item=>item.methodOptions.find(m=>m.id===(chosen.get(item.id)||filter))||item.methodOptions.find(m=>m.id===item.method)||item.methodOptions[0];
  function sampleMetadata(item) {
    return {title:item.title,author:item.author,license:item.license,licenseUrl:item.license_url,source:item.source,
      files:item.kind==='sequence',required:bytes(item.transfer?.required_disk_bytes||item.bytes)};
  }

  function shell(item) {
    const card=document.createElement('article');
    card.className='example-card';card.dataset.example=`${item.kind}:${item.id}`;
    const sequence=item.kind==='sequence';
    card.innerHTML=`
      <div class="example-image">
        <img draggable="false" src="${escapeHTML(item.poster_url)}" alt="${escapeHTML(item.title)}" loading="lazy" decoding="async">
        <span class="example-format">${sequence?`${item.count} 张序列`:'单张照片'}</span>
      </div>
      <div class="example-content">
        <h3>${escapeHTML(item.title)}</h3>
        <div class="sample-methods"><select class="sample-method-choice" aria-label="${escapeHTML(item.title)}的处理方式">${item.methodOptions.map(m=>`<option value="${m.id}">${escapeHTML(m.title)}</option>`).join('')}</select></div>
        <div class="sample-requirements"></div>
        ${sequence?`<div class="sample-progress hidden"><progress max="100" aria-label="样片下载进度"></progress><span class="sample-progress-copy"></span></div><p class="sample-error" role="alert"></p>`:''}
        <div class="example-actions">
          <div class="example-secondary-actions"><span class="sample-info-host"></span><span class="sample-state" aria-live="polite"></span>
            ${!sequence?`<a class="example-download" href="${escapeHTML(item.download_url)}" download="${escapeHTML(item.file)}" title="下载照片" aria-label="下载照片">${icon('download')}</a>`:''}
          </div>
          <button data-example-action data-id="${escapeHTML(item.id)}" data-kind="${item.kind}" class="accent-btn"></button>
        </div>
      </div>`;
    card.sampleInfo=mountSampleInfo(card.querySelector('.sample-info-host'),sampleMetadata(item));
    card.sampleMetadata=JSON.stringify([sampleMetadata(item),document.documentElement.dataset.theme]);
    card.parts={action:card.querySelector('[data-example-action]'),method:card.querySelector('.sample-method-choice'),
      runtime:card.querySelector('.sample-requirements'),state:card.querySelector('.sample-state'),
      progress:card.querySelector('.sample-progress'),copy:card.querySelector('.sample-progress-copy'),error:card.querySelector('.sample-error')};
    card.parts.bar=card.parts.progress?.querySelector('progress');
    return card;
  }
  function patch(card,item){
    const state=item.installation||{},status=state.status,active=ACTIVE.has(status),sequence=item.kind==='sequence';
    const parts=card.parts,action=parts.action;
    const visible=matches(item);
    if(!visible&&card.querySelector('.sample-info-trigger[aria-expanded=true]'))document.dispatchEvent(new Event('studio-overlay'));
    card.classList.toggle('installing',active);card.classList.toggle('hidden',!visible);
    updateAttribute(action,'aria-busy',pending===card.dataset.example);
    const method=selectedMethod(item),blocked=method.requirements.some(r=>!r.available);
    if(parts.method.value!==method.id)parts.method.value=method.id;
    const runtime=parts.runtime;
    const requirements=method.requirements.filter(r=>!r.available);
    const markup=requirements.map(r=>`<a href="${escapeHTML(r.url)}" target="_blank" rel="noopener">${icon('download')}获取 ${escapeHTML(r.name)}</a>`).join('');
    if(runtime.dataset.markup!==markup){runtime.innerHTML=markup;runtime.dataset.markup=markup;}
    const disabled=!!((pending&&!active&&item.downloaded)||(item.downloaded&&blocked)||status==='pausing');
    if(action.disabled!==disabled)action.disabled=disabled;
    const nextAction=item.downloaded?'use':active?'pause':'install';
    if(action.dataset.action!==nextAction)action.dataset.action=nextAction;
    const labels={queued:'取消排队',downloading:'暂停下载',extracting:'暂停安装',verifying:'暂停校验',pausing:'正在暂停…',paused:'继续下载',failed:'重试下载'};
    const label=pending===card.dataset.example?'正在准备…':item.downloaded?(blocked?'需要组件':'使用样片'):labels[status]||'下载样片';
    if(action.dataset.label!==label){action.textContent=translate(label);action.dataset.label=label;}
    const states={queued:'等待下载',downloading:'正在下载',extracting:'正在解压',verifying:'正在校验',pausing:'正在暂停…',paused:'下载已暂停',failed:'下载未完成'};
    updateText(parts.state,translate(item.downloaded?'已就绪':states[status]||'待下载'));
    updateAttribute(parts.state,'data-ready',item.downloaded);
    if(!sequence)return visible;
    const progress=parts.progress;progress.classList.toggle('hidden',!active&&status!=='paused');
    const bar=parts.bar;
    let description='';
    if(['downloading','paused','pausing'].includes(status)){
      const received=state.received||0,total=item.transfer.download_bytes;
      const value=Math.min(100,received/total*100);if(bar.value!==value||!bar.hasAttribute('value'))bar.value=value;
      description=`${bytes(received)} / ${item.transfer.download_is_upper_bound?'≤ ':''}${bytes(total)}`;
    }else if(['extracting','verifying'].includes(status)){
      const value=(state.completed_files||0)/item.count*100;if(bar.value!==value||!bar.hasAttribute('value'))bar.value=value;
      description=`${status==='extracting'?'展开照片':'校验照片'} ${state.completed_files||0} / ${item.count}`;
    }else {bar.removeAttribute('value');description=status==='queued'?'等待前一组样片下载完成':'';}
    updateText(parts.copy,description);
    updateText(parts.error,state.error||'');
    return visible;
  }
  function render(){
    const stats=exampleStats(items);
    updateText($('sample-count'),stats.available);updateAttribute($('examples-button'),'title',`${stats.available} / ${stats.total} 组可体验`);
    const select=$('sample-method-filter');
    if(select.options.length<2){
      const ids=new Set(items.flatMap(i=>i.methodOptions.map(m=>m.id)));
      select.innerHTML='<option value="">全部处理类型</option>'+methods.filter(m=>ids.has(m.id)).map(m=>`<option value="${m.id}">${escapeHTML(m.title)}</option>`).join('');
    }
    let visible=0;
    for(const item of items){
      const key=`${item.kind}:${item.id}`;
      let card=cardsByKey.get(key);
      if(!card){card=shell(item);cardsByKey.set(key,card);cards.append(card);enter(card,5);}
      if(patch(card,item))visible++;
    }
    if(library.workspace.library.section==='examples')updateText($('asset-summary'),`${visible} 组`);
    $('example-empty').classList.toggle('hidden',visible>0);
  }
  async function load(){
    if(loading)return loading;
    loading=Promise.all([endpoints.examples(),request('/api/sample-packs'),request('/api/algorithm-examples')]).then(([photos,packs,recipes])=>{
      items=normalizeExamples(photos.items,packs.items,methods,recipes.items);
      items.sort((a,b)=>Number(b.available)-Number(a.available));
      itemsByKey.clear();sequencesById.clear();
      for(const item of items){itemsByKey.set(`${item.kind}:${item.id}`,item);if(item.kind==='sequence')sequencesById.set(item.id,item);}
      const focused=document.activeElement?.closest('[data-example]'),focusKey=focused?.dataset.example,focusAction=document.activeElement?.matches('[data-example-action]');
      // Update the original roots so an open information panel retains focus,
      // scroll and its Popover state while installation metadata refreshes.
      for(const [key,card] of cardsByKey){
        const item=itemsByKey.get(key);
        if(item){
          const metadata=sampleMetadata(item),signature=JSON.stringify([metadata,document.documentElement.dataset.theme]);
          if(card.sampleMetadata!==signature){card.sampleInfo.render(metadata);card.sampleMetadata=signature;}
        }else{card.sampleInfo.destroy();card.remove();cardsByKey.delete(key);}
      }
      render();if(focusAction&&focusKey)cardsByKey.get(focusKey)?.parts.action.focus({preventScroll:true});schedule();
    }).catch(error=>{$('example-progress').textContent=error.message;throw error;}).finally(()=>loading=null);
    return loading;
  }
  function schedule(){
    clearTimeout(timer);
    if(items.some(i=>ACTIVE.has(i.installation?.status)))timer=setTimeout(poll,document.hidden?4000:650);
  }
  async function poll(){
    if(polling)return;polling=true;
    try{
      const data=await request('/api/sample-packs/installations');
      for(const state of data.items){const item=sequencesById.get(state.id);if(!item)continue;const done=!item.downloaded&&state.status==='installed';item.installation=state;if(done){item.downloaded=true;item.available=(item.requirements||[]).every(r=>r.available);toast(`${item.title} 已完成`,()=>open(),'打开示例');}}
      render();
    }catch(error){$('example-progress').textContent=error.message;}
    finally{polling=false;schedule();}
  }
  const open=async()=>{if(!preference.checked)return;navigate('library');library.scope('examples');$('example-progress').textContent='';try{await load();}catch{/* Retry from refresh. */}};
  $('examples-button').onclick=open;
  $('sample-method-filter').onchange=event=>{filter=event.target.value;chosen.clear();render();$('example-scroll').scrollTop=0;};
  $('refresh-examples').onclick=()=>load().catch(()=>{});
  cards.onchange=event=>{if(!event.target.matches('.sample-method-choice'))return;const card=event.target.closest('[data-example]'),item=itemsByKey.get(card.dataset.example);chosen.set(item.id,event.target.value);patch(card,item);};
  document.addEventListener('studio-sample-search',()=>{render();$('example-scroll').scrollTop=0;});
  document.addEventListener('studio-library-section',()=>{if(items.length)render();});
  cards.onclick=async event=>{
    const button=event.target.closest('[data-example-action]');if(!button||button.disabled)return;
    const item=itemsByKey.get(`${button.dataset.kind}:${button.dataset.id}`);if(!item)return;
    if(button.dataset.action!=='use'){
      button.disabled=true;
      try{item.installation=await request(`/api/sample-packs/${encodeURIComponent(item.id)}/${button.dataset.action==='pause'?'pause':'install'}`,{method:'POST'});render();schedule();}
      catch(error){item.installation={...item.installation,status:'failed',error:error.message};render();}
      return;
    }
    if(pending)return;pending=button.closest('[data-example]').dataset.example;render();$('example-progress').textContent=`正在准备「${item.title}」`;
    try{
      const method=selectedMethod(item),useRecipe=method.recipe&&method.id!==item.method;
      const result=useRecipe?await request(`/api/algorithm-examples/${method.id}/import`,{method:'POST'}):item.kind==='sequence'?await request(`/api/sample-packs/${encodeURIComponent(item.id)}/import`,{method:'POST'}):await endpoints.importExample(item.id);
      result.example={...result.example,method:method.id,parameters:method.id===item.method?result.example.parameters:method.recipe?.settings?.parameters};
      await openTask(result);
    }catch(error){$('example-progress').textContent=error.message;toast(error.message);}
    finally{pending=null;render();}
  };
  document.addEventListener('studio-language',()=>{for(const card of cards.children)card.querySelector('[data-example-action]').dataset.label='';render();});
  document.addEventListener('visibilitychange',()=>{if(!document.hidden&&items.some(i=>ACTIVE.has(i.installation?.status)))poll();});
  load().catch(()=>{});
  return open;
}
