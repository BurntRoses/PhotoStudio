'use strict';
/* PhotoRecipeLab Studio | full local image processing workstation. */
const $ = id => document.getElementById(id);
const esc = s => String(s ?? '').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const CATEGORY = ['全部','曝光','堆栈','时间','几何','天文','三维','增强','分析'];
const PARAMS={
  moon:[{key:'moon_fraction',label:'保留清晰帧比例',values:[['0.25','25%'],['0.5','50%'],['0.75','75%'],['1','100%']],value:'0.5'}],
  focus:[{key:'focus_smooth',label:'清晰度平滑尺度',values:[['1','1 · 精细'],['3','3 · 标准'],['5','5 · 平滑']],value:'3'}],
  panorama:[{key:'pano_confidence',label:'匹配置信阈值',values:[['0.5','0.5 · 宽松'],['1','1.0 · 标准'],['1.5','1.5 · 严格']],value:'1'}],
  colmap3d:[{key:'matcher',label:'特征匹配策略',values:[['exhaustive','全图匹配'],['sequential','连续匹配']],value:'exhaustive'}],
  denoise:[{key:'trim_fraction',label:'异常值剔除比例',values:[['0','0% · 平均'],['0.15','15% · 标准'],['0.25','25% · 严格']],value:'0.15'}],
  frame_select:[{key:'retain',label:'保留帧比例',values:[['0.25','25%'],['0.5','50%'],['0.75','75%'],['1','100%']],value:'0.5'}],
  motion_trail:[{key:'threshold',label:'运动分离阈值',values:[['12','12 · 灵敏'],['24','24 · 标准'],['45','45 · 严格']],value:'24'}],
  deflicker:[{key:'strength',label:'亮度平滑强度',values:[['0.4','40%'],['0.85','85%'],['1','100%']],value:'0.85'}],
  clahe:[{key:'clip',label:'局部对比度强度',values:[['1','1 · 柔和'],['2','2 · 标准'],['4','4 · 增强']],value:'2'}],
  astro_stretch:[{key:'strength',label:'非线性拉伸系数',values:[['3','3 · 柔和'],['8','8 · 标准'],['14','14 · 强']],value:'8'}],
  photo_cull:[{key:'retain',label:'保留比例',values:[['0.25','25%'],['0.5','50%'],['0.75','75%'],['1','100%']],value:'0.5'}],
  deblur:[{key:'mode',label:'修复方式',values:[['conservative','保守细节增强'],['motion','运动反卷积 · 实验性']],value:'conservative'},
          {key:'length',label:'拖影长度 / 像素',values:[['3','3'],['7','7 · 标准'],['11','11'],['17','17']],value:'7'},
          {key:'angle',label:'拖影方向 / 度',values:[['0','0°'],['45','45°'],['90','90°'],['135','135°']],value:'0'},
          {key:'strength',label:'增强强度',values:[['0.35','低'],['0.65','标准'],['1','高']],value:'0.65'}],
};
const OUTPUT_HINT={colmap3d:'PLY 点云 / HTML 预览',spin360:'HTML 交互序列',deflicker:'MP4 视频',timelapse:'MP4 视频',frame_select:'质量表 / ZIP',photo_cull:'CSV / 选片 ZIP',deblur:'PNG / 前后对比',focus:'PNG / 清晰度图'};
let registrationResult=null,preparedBatchId=null,registrationRunning=false,alignmentView='after';
let catalog=[],current=null,batch=null,shots=[],jobId=null,category='全部',search='',previewMode='input',dockMode='log',activeTab='capture',timer=null,zoom=1,stageSource='',stageResult=null,stageRawType='',frameUrls=[],logText='',isProcessing=false,animating=true,lastReport=null,dockOpen=false;
async function request(url,opts){const r=await fetch(url,opts);let j;try{j=await r.json()}catch{throw Error('服务响应无效');}if(!r.ok)throw Error(typeof j.detail==='string'?j.detail:`请求失败 ${r.status}`);return j;}
let toastTimer=null;function inform(msg){$('status-msg').textContent=msg;if(/失败|错误|无法|中断|不符合要求/.test(msg)){const t=$('toast');t.textContent=msg;t.classList.remove('hidden');clearTimeout(toastTimer);toastTimer=setTimeout(()=>t.classList.add('hidden'),7000);}}
function updateWorkflow(){
 const imported=!!batch, aligned=!!registrationResult, processed=!!stageResult, needsAlignment=imported&&batch.count>1;
 const comparable=processed&&stageResult.outputs?.some(f=>/\.(png|jpe?g|webp)$/i.test(f.name)&&!f.name.includes('focus_map')); 
 $('work-progress').querySelector('[data-step="alignment"]').textContent=needsAlignment?'2 配准':'2 预处理';
 document.querySelectorAll('#work-progress [data-step]').forEach(el=>{
   const key=el.dataset.step; const done=key==='import'?imported:key==='alignment'?(aligned||imported&&!needsAlignment):processed;
   const active=key==='import'?!imported:key==='alignment'?imported&&needsAlignment&&!aligned&&!processed:key==='process'?imported&&(!needsAlignment||aligned)&&!processed:false;
   el.classList.toggle('done',done);el.classList.toggle('active',active&&!done);
 });
 $('panel-import-count').textContent=imported?`${batch.count} 张照片`:'尚未导入';
 ['output','compare','alignment'].forEach(k=>{
   const ok=k==='alignment'?aligned:k==='compare'?comparable:processed;
   $('mode-'+k).disabled=!ok;
   $('mode-'+k).title=ok?'':k==='alignment'?'运行序列配准后可查看':'生成处理结果后可查看';
 });
 $('tab-output').disabled=!processed;
}
function setDockOpen(open){dockOpen=!!open;$('console-dock').classList.toggle('collapsed',!dockOpen);$('dock-toggle').setAttribute('aria-expanded',String(dockOpen));$('dock-chevron').textContent=dockOpen?'⌄':'⌃';$('dock-toggle').firstChild.textContent=dockOpen?'收起 ':'展开 ';['steps','log','files'].forEach(t=>$('dock-'+t).setAttribute('aria-expanded',String(dockOpen&&dockMode===t)));}
function setFocusMode(value){document.body.classList.toggle('focus-mode',!!value);$('focus-toggle').setAttribute('aria-pressed',String(!!value));$('focus-toggle').textContent=value?'退出专注':'专注模式'; try{localStorage.setItem('prl-focus',value?'1':'0')}catch{}}
function setResponsivePanels(){if(innerWidth<=930){document.body.classList.add('inspector-hidden');$('inspector-toggle').setAttribute('aria-expanded','false');}else{document.body.classList.remove('inspector-hidden');document.body.classList.remove('tools-visible');}}
function configureResizers(){
  let drag=null;
  for(const [id,setting,min,max] of [['left-resize','sidebar',184,360],['right-resize','inspector',278,460]]){
    const el=$(id);if(!el)continue;
    el.addEventListener('pointerdown',e=>{if(innerWidth<=930)return;drag={setting,start:e.clientX,value:parseFloat(getComputedStyle(document.documentElement).getPropertyValue(setting==='sidebar'?'--sidebar-width':'--inspector-width'))};el.setPointerCapture(e.pointerId);el.classList.add('dragging');e.preventDefault();});
    el.addEventListener('pointermove',e=>{if(!drag||drag.setting!==setting)return;let offset=e.clientX-drag.start;if(setting==='inspector')offset=-offset;const available=Math.min(max,Math.max(min,drag.value+offset));document.documentElement.style.setProperty(setting==='sidebar'?'--sidebar-width':'--inspector-width',available+'px');});
    function finish(){if(!drag||drag.setting!==setting)return;drag=null;el.classList.remove('dragging');try{localStorage.setItem('prl-'+setting,getComputedStyle(document.documentElement).getPropertyValue(setting==='sidebar'?'--sidebar-width':'--inspector-width').trim())}catch{}}
    el.addEventListener('pointerup',finish);el.addEventListener('lostpointercapture',finish);
    el.addEventListener('keydown',e=>{if(!['ArrowLeft','ArrowRight'].includes(e.key))return;e.preventDefault();const css=setting==='sidebar'?'--sidebar-width':'--inspector-width',cur=parseFloat(getComputedStyle(document.documentElement).getPropertyValue(css));let delta=e.key==='ArrowRight'?12:-12;if(setting==='inspector')delta=-delta;document.documentElement.style.setProperty(css,Math.max(min,Math.min(max,cur+delta))+'px');});
  }
  try{for(const setting of ['sidebar','inspector']){const n=parseFloat(localStorage.getItem('prl-'+setting));if(Number.isFinite(n)&&n>150)document.documentElement.style.setProperty(setting==='sidebar'?'--sidebar-width':'--inspector-width',n+'px');}}catch{}
}
function iconSVG(method){
 const keys=['hdr_fusion','focus','moon','median','average','max','panorama','timeslice','timelapse','spin360','colmap3d','denoise','frame_select','min','motion_trail','gradient_blend','deflicker','clahe','astro_stretch','channel_align','photo_cull','deblur'];
 const k=keys.indexOf(method),n=k<0?0:k;
 const patterns=[
  '<path d="M3 15h18M5 9h14M8 5h8"/>','<circle cx="12" cy="12" r="7"/><path d="M5 12h14M12 5v14"/>',
  '<circle cx="12" cy="12" r="8"/><circle cx="9" cy="9" r="2"/><circle cx="15" cy="14" r="2"/>',
  '<path d="M4 18h16M6 14l3-5 4 4 4-7"/>','<path d="M3 12q4-9 9 0t9 0"/>',
  '<path d="M3 18C8 1 16 22 21 7"/>','<rect x="3" y="5" width="13" height="14" rx="1"/><rect x="8" y="3" width="13" height="14" rx="1"/>',
  '<path d="M5 4v16m6-16v16m6-16v16"/>','<circle cx="12" cy="12" r="8"/><path d="M12 7v6l4 3"/>',
  '<circle cx="12" cy="12" r="7"/><path d="m4 13 3 3M17 7l3 3"/>','<path d="m12 2 9 5v10l-9 5-9-5V7zM3 7l9 5 9-5M12 12v10"/>',
  '<path d="M4 17 8 9l4 5 5-10 3 12"/>','<path d="M3 17h18M4 6v8m5-5v5m5-9v9m5-12v12"/>',
  '<path d="M4 6h16v12H4zM7 9h10v6H7z"/>','<path d="M4 15q4-6 8 0t8-6"/>',
  '<path d="M4 18 9 9l5 5 6-11"/>','<path d="M3 12h4l3-5 4 10 3-5h4"/>','<circle cx="12" cy="12" r="7"/><path d="M7 12h10M12 7v10"/>',
  '<path d="M4 16q8-17 16 0M4 12q8-13 16 0"/>','<circle cx="7" cy="11" r="4"/><circle cx="12" cy="12" r="4"/><circle cx="17" cy="13" r="4"/>'
 ]; return `<svg viewBox="0 0 24 24">${patterns[n]}</svg>`;
}
function selectCategory(cat){category=cat;renderCategories();renderModules();}
function renderCategories(){
 $('category-strip').innerHTML=CATEGORY.map(c=>`<button class="cat ${category===c?'active':''}" data-category="${esc(c)}">${c}</button>`).join('');
 $('category-strip').querySelectorAll('button').forEach(b=>b.onclick=()=>selectCategory(b.dataset.category));
}
function renderModules(){
 const valid=catalog.filter(x=>(category==='全部'||x.category===category) && (!search || [x.title,x.subtitle,x.tag,x.category].join(' ').toLowerCase().includes(search)));
 $('module-count').textContent=`${valid.length} / ${catalog.length}`;
 const groups=[];for(const it of valid){let grp=groups.find(g=>g.key===it.category);if(!grp){grp={key:it.category,items:[]};groups.push(grp);}grp.items.push(it);}
 $('module-list').innerHTML=groups.length?groups.map(g=>`<div class="group-label">${esc(g.key.toUpperCase())}</div>${g.items.map(it=>`<button class="module-entry ${current?.id===it.id?'active':''}" data-id="${esc(it.id)}"><span class="module-glyph">${iconSVG(it.id)}</span><span class="module-label"><strong>${esc(it.title)}</strong><small>${esc(it.tag)}</small></span></button>`).join('')}`).join(''):'<div class="film-empty">没有匹配的模块</div>';
 $('module-list').querySelectorAll('[data-id]').forEach(b=>b.onclick=()=>choose(b.dataset.id));
}
function showTab(name){activeTab=name;
 ['capture','preprocess','params','output'].forEach(v=>{$('panel-'+v).classList.toggle('hidden',v!==name);$('tab-'+v).classList.toggle('active',v===name);$('tab-'+v).setAttribute('aria-selected',String(v===name));});}
function switchDock(tab){dockMode=tab;['steps','log','files'].forEach(x=>$('dock-'+x).classList.toggle('active',x===tab));setDockOpen(true);
 const el=$('dock-content');el.replaceChildren();if(tab==='steps'){const item=current;const h=document.createElement('p');h.textContent=item?.subtitle||'';el.append(h);const ol=document.createElement('ol');(item?.tips||[]).forEach(s=>{const li=document.createElement('li');li.textContent=s;ol.append(li)});el.append(ol);}
 else if(tab==='log'){const pre=document.createElement('pre');pre.textContent=logText||'任务启动后显示日志。';el.append(pre);}
 else {if(!stageResult){el.textContent='尚未生成输出。';return;}for(const f of stageResult.outputs){const a=document.createElement('a');a.href=f.url;a.target='_blank';a.rel='noopener';a.textContent=f.name;a.style.cssText='display:inline-block;color:#add8ff;margin:5px 18px 5px 0';el.append(a);}}}
function renderParams(){const container=$('special-controls');container.replaceChildren();const rows=PARAMS[current.id]||[];
 for(const row of rows){const label=document.createElement('label');label.className='select-field';label.textContent=row.label;const select=document.createElement('select');select.dataset.key=row.key;row.values.forEach(([value,name])=>{const opt=document.createElement('option');opt.value=value;opt.textContent=name;if(value===row.value)opt.selected=true;select.append(opt);});label.append(select);container.append(label);}
 if(!rows.length){const small=document.createElement('p');small.textContent='本模块使用默认算法参数。';container.append(small);}
}
function clearData(){registrationResult=null;preparedBatchId=null;registrationRunning=false;alignmentView='after';$('registration-use')?.classList.add('hidden');$('registration-status')?.replaceChildren();if(timer)clearTimeout(timer);timer=null;batch=null;shots=[];jobId=null;stageResult=null;stageSource='';isProcessing=false;frameUrls.forEach(URL.revokeObjectURL);frameUrls=[];logText='';lastReport=null;
 $('input-status').textContent='尚未导入素材。';$('output-status').textContent='尚未生成结果。';$('output-links').replaceChildren();$('run-btn').disabled=true;$('task-status').textContent='等待素材';$('task-state').textContent='就绪';$('strip-count').textContent='0 张';$('filmstrip-items').innerHTML='<div class="film-empty">导入照片后在此查看帧序列</div>';
 $('file-title').textContent='未命名项目';$('doc-status').textContent='无已导入素材';$('registration-run').disabled=true;$('status-frames').textContent='0 帧';updateWorkflow();}
function choose(id){if(isProcessing||registrationRunning){inform('当前任务执行中，请完成后再切换模块');return;}const item=catalog.find(x=>x.id===id);if(!item)return;const preserve=Boolean(batch);current=item;if(!preserve)clearData();else {stageResult=null;lastReport=null;$('output-links').replaceChildren();$('run-btn').disabled=true;}
 $('toolbar-module').textContent=item.title;$('document-title').textContent=item.title;$('guide-name').textContent=item.title;$('guide-subtitle').textContent=item.subtitle;$('guide-shots').textContent=item.shots;$('panel-method-id').textContent=item.category.toUpperCase();$('processing-warning').textContent=(id==='colmap3d'?'COLMAP 依赖本机安装，仅提供稀疏点云。':id==='moon'?'基础全局配准，不等同专业多点幸运成像。':id==='astro_stretch'?'仅显示拉伸，不包含天文科学校准。':'算法输出需检查配准与遮挡伪影。');
 $('guide-list').replaceChildren(...item.tips.map(t=>{const li=document.createElement('li');li.textContent=t;return li;}));
 $('setting-fps-wrap').classList.toggle('hidden',!['timelapse','deflicker'].includes(id));
 $('panel-preprocess').querySelector('.quiet-note p').textContent=['panorama','colmap3d','spin360'].includes(id)?'此类工作流依赖真实视角差异，不应对整组照片执行统一画面配准。':'检查配准前后透明叠加与差异热图。大视差、动态主体可能仍需人工处理。';
 const smart=['hdr_fusion','focus','moon','median','average','timeslice','timelapse','deflicker','denoise','motion_trail','gradient_blend'].includes(id);
 $('setting-align').checked=smart;$('setting-align').disabled=!smart;$('setting-crop').checked=smart;$('setting-crop').disabled=!smart;$('setting-match').checked=!['panorama','colmap3d','spin360'].includes(id);$('setting-match').disabled=['panorama','colmap3d','spin360'].includes(id);
 $('output-format-note').textContent=OUTPUT_HINT[id]||'PNG 图像；保留所有输入照片。';
 $('demo-btn').disabled=id==='colmap3d';$('demo-btn').title=id==='colmap3d'?'三维重建需要具有真实视差的照片序列。':'';
 renderModules();renderParams();dockMode='steps';setDockOpen(false);showTab(preserve?'params':'capture');showStage('input');PhotoMotion.setScene($('main-animation'),id);if(preserve)preflight();inform(`${item.title} · 已载入`);updateWorkflow();}
function showStage(mode){if((mode==='compare'||mode==='output')&&!stageResult)mode=batch?'input':'input';if(mode==='alignment'&&!registrationResult)mode='input';previewMode=mode;['guide','input','output','compare','alignment'].forEach(x=>{$('mode-'+x).classList.toggle('active',x===mode);$('mode-'+x).setAttribute('aria-pressed',String(x===mode));});
 const hasInput=Boolean(batch),hasOutput=Boolean(stageResult);let target=mode;if((mode==='output'||mode==='compare')&&!hasOutput)target=hasInput?'input':'empty';if(mode==='input'&&!hasInput)target='empty';if(mode==='alignment'&&!registrationResult)target=hasInput?'input':'empty';
 ['main-animation','stage-image','stage-video','stage-html','compare-board','alignment-board','empty-canvas'].forEach(id=>$(id).classList.add('hidden'));
 $('animation-controls').classList.toggle('hidden',true);
 $('stage-label').classList.toggle('hidden',target==='empty');$('canvas-dimensions').textContent=target==='empty'?'—':target==='input'?'照片预览':target==='alignment'?'对齐检查':target==='compare'?'前后对比':target==='guide'?'原理图':'结果预览';
 $('stage-label').textContent=target==='guide'?'SVG · ALGORITHM PREVIEW':target==='input'?'INPUT · FRAME PREVIEW':target==='compare'?'BEFORE / AFTER':target==='alignment'?'REGISTERED / OVERLAY':target==='empty'?'PHOTO WORKSPACE':'OUTPUT · RENDERED RESULT';
 $('document-extension').textContent=target==='guide'?'说明':target==='input'&&hasInput?'照片':target==='input'?'工作区':target==='alignment'?'配准':target==='compare'?'比较':'成品';
 if(target==='empty'){$('empty-canvas').classList.remove('hidden');$('canvas-description').textContent='导入照片后显示原始图像';return;}
 if(target==='alignment'){renderAlignmentView();$('alignment-board').classList.remove('hidden');$('canvas-description').textContent='配准检查 · 调整透明度检查边缘重影';return;}
 if(target==='guide'){$('main-animation').classList.remove('hidden');$('canvas-description').textContent=`${current?.title||'摄影处理'} · 原理演示（非实际处理结果）`;return;}
 if(target==='input'){$('stage-image').src=stageSource||`/api/import/${batch.batch_id}/preview/0`;$('stage-image').classList.remove('hidden');$('canvas-description').textContent='原始照片 · 本地预览';return;}
 const primary=stageResult.outputs.find(f=>/\.(png|jpe?g|webp)$/i.test(f.name) && !f.name.includes('focus_map'));
 if(target==='compare'){if(primary&&batch){$('compare-before').src=stageSource||`/api/import/${batch.batch_id}/preview/0`;$('compare-after').src=primary.url;$('compare-board').classList.remove('hidden');$('canvas-description').textContent='前后对比 · 拖动分界线';return;}target='output';}
 const vid=stageResult.outputs.find(f=>/\.mp4$/i.test(f.name));
 const html=stageResult.outputs.find(f=>/\.html$/i.test(f.name));
 if(primary){$('stage-image').src=primary.url;$('stage-image').classList.remove('hidden');}
 else if(vid){$('stage-video').src=vid.url;$('stage-video').classList.remove('hidden');}
 else if(html){$('stage-html').src=html.url;$('stage-html').classList.remove('hidden');}
 $('canvas-description').textContent=stageResult.detail||'处理完成';
}
function renderFrames(files,synthetic=false){$('filmstrip-items').replaceChildren();$('strip-count').textContent=`${batch.count} 张`;
 const n=Math.min(batch.count,32);for(let i=0;i<n;i++){const b=document.createElement('button');b.className='film-thumb'+(i===0?' selected':'');b.title=`第 ${i+1} 帧`;
 const src=`/api/import/${batch.batch_id}/preview/${i}`;const img=document.createElement('img');img.loading='lazy';img.src=src;img.alt=`序列第 ${i+1} 帧`;img.onerror=()=>{img.remove();b.textContent=(files[i]?.name||'RAW').split('.').at(-1).toUpperCase()};b.append(img);b.onclick=()=>{stageSource=src;showStage('input');$('filmstrip-items').querySelectorAll('.film-thumb').forEach(x=>x.classList.remove('selected'));b.classList.add('selected')};$('filmstrip-items').append(b);}
 if(batch.count>n){const tail=document.createElement('span');tail.className='film-empty';tail.textContent=`另有 ${batch.count-n} 张`; $('filmstrip-items').append(tail);}stageSource=`/api/import/${batch.batch_id}/preview/0`;showStage('input');
}
async function importFiles(files){if(!files.length)return;clearData();showTab('capture');
 $('input-status').textContent='正在导入…';shots=[...files].sort((a,b)=>a.name.localeCompare(b.name,undefined,{numeric:true}));let fd=new FormData();shots.forEach(f=>fd.append('files',f,f.name));
 try{batch=await request('/api/import',{method:'POST',body:fd});$('file-title').textContent=shots[0]?.name||'序列';$('doc-status').textContent=`${batch.count} 张素材`; $('status-frames').textContent=`${batch.count} 帧`;renderFrames(shots);updateWorkflow();await preflight();showTab('preprocess');}
 catch(e){$('input-status').textContent='导入失败：'+e.message;inform('导入失败');}}
async function loadDemo(){if(!current||current.id==='colmap3d')return;clearData();$('input-status').textContent='正在生成演示序列…';
 try{batch=await request('/api/demo/'+current.id,{method:'POST'});$('file-title').textContent=current.title+' · 演示数据';$('doc-status').textContent=`${batch.count} 张教学素材`; $('status-frames').textContent=`${batch.count} 帧`;renderFrames([],true);updateWorkflow();await preflight();showTab('preprocess');}
 catch(e){$('input-status').textContent='演示数据不可用：'+e.message;}}
async function preflight(){if(!batch)return;const container=$('input-status');container.textContent='正在检查…';$('run-btn').disabled=true;
 try{lastReport=await request(`/api/import/${batch.batch_id}/check?method=${encodeURIComponent(current.id)}`);container.replaceChildren();
 const line=document.createElement('div');line.className=lastReport.ready?'ok':'err';line.textContent=lastReport.ready?`✓ 基础检查通过 · ${batch.count} 张`:'素材不符合要求';container.append(line);
 [...lastReport.errors.map(x=>({v:x,type:'err'})),...lastReport.warnings.slice(0,2).map(x=>({v:x,type:'warn'}))].forEach(x=>{const d=document.createElement('div');d.className=x.type;d.textContent=x.v;container.append(d)});
 $('run-btn').disabled=!lastReport.ready;$('registration-run').disabled=batch.count<2||registrationRunning||['panorama','colmap3d','spin360'].includes(current.id);$('task-status').textContent=lastReport.ready?'素材就绪':'需要调整素材';$('task-state').textContent=lastReport.ready?'就绪':'阻止执行';inform(lastReport.ready?`${batch.count} 张素材通过基础检查`:'基础检查未通过');updateWorkflow();}
 catch(e){container.textContent='检查失败：'+e.message;}}
function readParams(){let obj={};$('special-controls').querySelectorAll('select[data-key]').forEach(el=>obj[el.dataset.key]=['matcher','mode'].includes(el.dataset.key)?el.value:Number(el.value));return obj;}
function outputOf(result,name){return result?.outputs?.find(x=>x.name===name)?.url || '';}
function renderAlignmentView(){
 if(!registrationResult)return;
 ['before','after','heat'].forEach(k=>$('alignment-'+k).classList.toggle('active',k===alignmentView));
 const r=registrationResult;
 $('alignment-reference').src=outputOf(r,'reference.png');
 $('alignment-moving').src=outputOf(r, alignmentView==='before'?'unaligned_example.png':alignmentView==='heat'?'difference_heatmap.png':'aligned_example.png');
 $('alignment-moving').style.opacity=alignmentView==='heat'?1:Number($('alignment-opacity').value)/100;
}
async function runRegistration(){
 if(!batch||registrationRunning)return;
 if(['panorama','colmap3d','spin360'].includes(current.id)){inform('多视角几何数据不应先统一到单一画面，请直接运行本模块');return;}
 registrationRunning=true;$('registration-run').disabled=true;$('registration-use').classList.add('hidden');
 $('registration-status').textContent='正在分析位移与特征匹配…';
 try{
  const r=await request('/api/preprocess',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({batch_id:batch.batch_id,max_edge:Number($('setting-edge').value)||1600,algorithm:$('registration-method').value,auto_crop:$('setting-crop').checked,size_match:$('setting-match').checked})});
  await pollRegistration(r.job_id);
 }catch(e){registrationRunning=false;$('registration-run').disabled=batch?.count<2;$('registration-status').textContent='配准失败：'+e.message;inform('配准未完成');}
}
async function pollRegistration(id){
 const state=await request('/api/jobs/'+id);
 if(state.status==='finished'){
  registrationResult=state.result;preparedBatchId=state.result.prepared_batch_id;registrationRunning=false;
  $('registration-run').disabled=false;$('registration-use').classList.remove('hidden');
  const rows=state.result.frames||[];const success=rows.filter(f=>f.method!=='reference');
  const mean=success.length?(success.reduce((a,b)=>a+b.similarity_after,0)/success.length).toFixed(3):'—';
  const status=$('registration-status');status.replaceChildren();const message=document.createElement('div');message.textContent=`配准完成 · 平均相似性 ${mean} · ${rows.length} 帧`;status.append(message);
  for(const name of ['registered_sequence.zip','registration_report.json']){const link=document.createElement('a');link.href=outputOf(registrationResult,name);link.download=name;link.textContent=name==='registered_sequence.zip'?'下载对齐序列':'下载配准报告';link.style.cssText='color:#9bcef3;display:inline-block;margin-right:12px';status.append(link);}
  showStage('alignment');showTab('preprocess');updateWorkflow();inform('配准完成，请检查叠加结果后使用对齐序列');return;
 }
 if(['failed','cancelled','interrupted'].includes(state.status))throw Error(state.error||'配准失败');
 $('registration-status').textContent=state.progress||'配准进行中…';
 await new Promise(resolve=>setTimeout(resolve,900));return pollRegistration(id);
}
async function useRegisteredSequence(){
 if(!preparedBatchId)return;
 batch={batch_id:preparedBatchId,count:registrationResult.frames.length};shots=[];
 $('setting-align').checked=false;$('setting-crop').checked=false;$('setting-match').checked=false;
 $('file-title').textContent='已配准序列';$('doc-status').textContent=`${batch.count} 张对齐照片`;renderFrames([],true);
 $('registration-use').classList.add('hidden');$('registration-status').textContent='已切换到对齐后的工作副本（原始照片保留）';
 await preflight();showStage('input');updateWorkflow();
}
async function begin(){if(!batch||!current||isProcessing||!lastReport?.ready)return;isProcessing=true;$('run-btn').disabled=true;$('task-status').textContent='正在处理';$('task-state').textContent='进行中';
 try{const payload={batch_id:batch.batch_id,method:current.id,max_edge:Number($('setting-edge').value),fps:Number($('setting-fps').value),auto_align:$('setting-align').checked,auto_crop:$('setting-crop').checked,size_match:$('setting-match').checked,parameters:readParams()};const job=await request('/api/run',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});jobId=job.job_id;inform('已加入任务队列');await poll(job.job_id);}
 catch(e){isProcessing=false;$('task-status').textContent='处理失败';$('task-state').textContent='失败';$('run-btn').disabled=false;inform(e.message);}}
async function poll(id){try{const state=await request('/api/jobs/'+id);$('task-status').textContent=state.progress||state.status;$('task-state').textContent=state.status==='running'?'运行中':state.status==='queued'?'排队':state.status==='finished'?'完成':'错误';
 if(state.status==='finished'){isProcessing=false;stageResult=state.result;$('run-btn').disabled=false;$('task-status').textContent='输出已生成';$('output-status').textContent=state.result.detail||'处理完成';const area=$('output-links');area.replaceChildren();for(const f of stageResult.outputs){const a=document.createElement('a');a.href=f.url;a.download=f.name;a.className='drawer-action';a.style.cssText='display:block;text-decoration:none;margin:7px 0';a.textContent='下载 '+f.name;area.append(a);}showTab('output');showStage('output');dockMode='files';switchDock('files');updateWorkflow();await fetchLog(id);inform('处理完成，已生成输出');return;}
 if(['failed','cancelled','interrupted'].includes(state.status)){throw Error(state.error||state.progress||'处理失败');}timer=setTimeout(()=>poll(id),1000);
 }catch(e){isProcessing=false;$('run-btn').disabled=false;$('task-status').textContent='处理失败';$('task-state').textContent='错误';inform(e.message);await fetchLog(id);}}
async function fetchLog(id){try{const data=await request(`/api/jobs/${id}/log`);logText=(data.lines||[]).join('\n');if(dockMode==='log')switchDock('log');}catch(e){logText=e.message;}}
function openDrawer(title,subtitle){$('drawer-title').textContent=title;$('drawer-kicker').textContent=subtitle;$('drawer-content').replaceChildren();$('drawer').classList.remove('hidden');}
function htmlNode(tag,text,cls){const el=document.createElement(tag);el.textContent=text;if(cls)el.className=cls;return el;}
async function history(){openDrawer('项目记录','PROJECT HISTORY');const box=$('drawer-content');box.append(htmlNode('p','正在读取…'));try{const response=await request('/api/jobs?limit=150');box.replaceChildren();if(!response.items.length){box.append(htmlNode('p','暂无项目。导入并完成一次处理后，会保存在本机。'));return;}
 for(const it of response.items){const row=document.createElement('div');row.className='drawer-row';const meta=document.createElement('div');meta.append(htmlNode('strong',it.name||it.method));meta.append(htmlNode('small',`${it.status} · ${it.count||0} 帧 · ${(it.created_at||'').replace('T',' ').slice(0,19)}`));row.append(meta);const btn=document.createElement('button');btn.textContent='查看';btn.onclick=()=>historyDetail(it.id);row.append(btn);
 if(['finished','failed','interrupted','cancelled'].includes(it.status)){const retry=document.createElement('button');retry.textContent='重试';retry.onclick=async()=>{try{await request(`/api/jobs/${it.id}/retry`,{method:'POST'});await history();inform('重新运行已排队');}catch(e){inform(e.message)}};row.append(retry);
 const del=document.createElement('button');del.textContent='删除';del.onclick=async()=>{if(!confirm('删除任务记录及输出文件？原始上传文件不会删除。'))return;try{await request(`/api/jobs/${it.id}`,{method:'DELETE'});await history();}catch(e){inform(e.message)}};row.append(del);}
 if(it.status==='queued'){const cancel=document.createElement('button');cancel.textContent='取消';cancel.onclick=async()=>{try{await request(`/api/jobs/${it.id}/cancel`,{method:'POST'});await history();}catch(e){inform(e.message)}};row.append(cancel);}
 box.append(row);}}
 catch(e){box.replaceChildren(htmlNode('p','加载失败：'+e.message));}}
async function historyDetail(id){const job=await request('/api/jobs/'+id);openDrawer(job.name||job.method,'PROJECT OUTPUT');const box=$('drawer-content');box.append(htmlNode('p',`状态：${job.status} · ${job.progress||''}`));if(job.error)box.append(htmlNode('p',job.error));
 if(job.result){box.append(htmlNode('p',job.result.detail||''));const first=job.result.outputs.find(f=>/\.(png|jpe?g|webp)$/i.test(f.name));if(first){const img=new Image();img.src=first.url;img.className='drawer-thumb';box.append(img);}const links=document.createElement('div');links.className='drawer-links';job.result.outputs.forEach(f=>{const a=document.createElement('a');a.href=f.url;a.target='_blank';a.rel='noopener';a.textContent=f.name;links.append(a);});box.append(links);}
 const logBtn=htmlNode('button','查看任务日志','drawer-action');logBtn.onclick=async()=>{const data=await request(`/api/jobs/${id}/log`);box.append(htmlNode('pre',(data.lines||[]).join('\n'),'dock-content'))};box.append(logBtn);
 const back=htmlNode('button','返回任务列表','drawer-action');back.onclick=history;box.append(back);
}
function references(){openDrawer('参考图库','WIKIMEDIA COMMONS');const box=$('drawer-content');const form=document.createElement('div');form.style.display='flex';form.style.gap='8px';const inp=document.createElement('input');inp.className='drawer-input';inp.value=current?.search||'';inp.placeholder='搜索摄影参考作品';const go=htmlNode('button','搜索','drawer-action');form.append(inp,go);box.append(form);const results=document.createElement('div');box.append(results);async function search(){results.textContent='检索中…';try{const data=await request('/api/materials/search?q='+encodeURIComponent(inp.value.trim()));results.className='reference-grid';results.replaceChildren();for(const it of data.items){const card=document.createElement('div');card.className='reference-tile';const img=new Image();img.src=it.thumb;img.loading='lazy';card.append(img);card.append(htmlNode('strong',it.title));card.append(htmlNode('small',it.license));const a=document.createElement('a');a.href=it.page;a.target='_blank';a.rel='noopener';a.textContent='原始页面 / 许可';card.append(a);const save=htmlNode('button','获取原图','drawer-action');save.onclick=async()=>{save.disabled=true;save.textContent='下载中';try{const r=await request('/api/materials/save',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({title:it.title,url:it.url,page:it.page,license:it.license,author:it.author})});save.textContent='打开原图';save.disabled=false;save.onclick=()=>window.open(r.url,'_blank','noopener');}catch(e){save.disabled=false;save.textContent=e.message;}};card.append(save);const practice=htmlNode('button','生成配准练习序列','drawer-action');practice.title='从这一张作品模拟少量手持位移；并非真实连拍';
practice.onclick=async()=>{practice.disabled=true;practice.textContent='准备中…';try{const r=await request('/api/materials/simulate',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({title:it.title,url:it.url,page:it.page,license:it.license,author:it.author})});clearData();batch={batch_id:r.batch_id,count:r.count};shots=[];renderFrames([],true);$('file-title').textContent='参考图模拟配准序列';$('doc-status').textContent=r.notice;await preflight();$('drawer').classList.add('hidden');inform('模拟素材已导入，请先检查配准');}catch(e){practice.disabled=false;practice.textContent='生成失败：'+e.message}};card.append(practice);results.append(card);}}
 catch(e){results.textContent='检索失败：'+e.message;}}go.onclick=search;inp.onkeydown=e=>{if(e.key==='Enter')search()};search();}
function help(){openDrawer('使用说明','HELP');const box=$('drawer-content');box.append(htmlNode('p','左侧选择处理模块，中间查看实际照片与处理结果，右侧设置配准、筛帧与处理参数。'));box.append(htmlNode('p','导入后先检查素材，再点击“开始处理”。完成后中央画布自动显示处理结果，右侧“导出”面板下载文件。'));box.append(htmlNode('p','⌘O 导入照片 · ⌘Enter 开始处理 · Shift+F 专注模式 · Escape 关闭窗口。'));box.append(htmlNode('p','素材、任务及处理结果保存在本机，不会覆盖原始文件。三维重建需要安装 COLMAP，输出稀疏点云。'));}
function setup(){
 configureResizers();setResponsivePanels();window.addEventListener('resize',()=>{if(innerWidth>930){document.body.classList.remove('inspector-hidden');document.body.classList.remove('tools-visible');}else if(innerWidth<=640){document.body.classList.remove('tools-visible');}});
 $('empty-import').onclick=()=>$('file-picker').click();
 $('focus-toggle').onclick=()=>setFocusMode(!document.body.classList.contains('focus-mode'));
 $('inspector-toggle').onclick=()=>{const show=document.body.classList.toggle('inspector-hidden')===false;$('inspector-toggle').setAttribute('aria-expanded',String(show));document.body.classList.remove('tools-visible');};
 $('tool-toggle').onclick=()=>{const show=document.body.classList.toggle('tools-visible');$('tool-toggle').setAttribute('aria-expanded',String(show));document.body.classList.add('inspector-hidden');};
 $('dock-toggle').onclick=()=>setDockOpen(!dockOpen);setDockOpen(false);
 $('module-search').oninput=e=>{search=e.target.value.trim().toLowerCase();renderModules()};['capture','preprocess','params','output'].forEach(t=>$('tab-'+t).onclick=()=>showTab(t));['guide','input','output','compare','alignment'].forEach(t=>$('mode-'+t).onclick=()=>showStage(t));['steps','log','files'].forEach(t=>$('dock-'+t).onclick=()=>{if(t===dockMode&&dockOpen){setDockOpen(false);return;}if(t==='log'&&jobId)fetchLog(jobId).then(()=>switchDock(t));else switchDock(t)});
 $('menu-projects').onclick=history;$('rail-history').onclick=history;$('rail-reference').onclick=references;$('menu-help').onclick=help;$('rail-info').onclick=help;
 $('drawer-close').onclick=()=>$('drawer').classList.add('hidden');$('drawer').addEventListener('click',e=>{if(e.target===$('drawer'))$('drawer').classList.add('hidden')});
 $('import-top').onclick=()=>$('file-picker').click();$('file-picker').onchange=e=>importFiles([...e.target.files]);
 const drop=$('file-drop');drop.onclick=()=>$('file-picker').click();drop.onkeydown=e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();$('file-picker').click()}};drop.addEventListener('dragover',e=>{e.preventDefault();drop.classList.add('dragging')});drop.addEventListener('dragleave',()=>drop.classList.remove('dragging'));drop.addEventListener('drop',e=>{e.preventDefault();drop.classList.remove('dragging');importFiles([...e.dataTransfer.files])});
 const canvas=$('canvas-area');canvas.addEventListener('dragover',e=>{if([...e.dataTransfer.types].includes('Files')){e.preventDefault();canvas.classList.add('dropping');}});canvas.addEventListener('dragleave',e=>{if(!canvas.contains(e.relatedTarget))canvas.classList.remove('dropping');});canvas.addEventListener('drop',e=>{e.preventDefault();canvas.classList.remove('dropping');if(e.dataTransfer.files.length)importFiles([...e.dataTransfer.files]);});
 $('demo-btn').onclick=loadDemo;$('recheck-btn').onclick=preflight;$('run-btn').onclick=begin;
 $('compare-slider').oninput=e=>$('compare-board').style.setProperty('--split',e.target.value+'%');
 $('registration-run').onclick=runRegistration;$('registration-use').onclick=useRegisteredSequence;
 $('alignment-opacity').oninput=e=>{ $('alignment-moving').style.opacity=Number(e.target.value)/100;$('alignment-opacity-text').textContent=e.target.value+'%'; };
 ['before','after','heat'].forEach(v=>$('alignment-'+v).onclick=()=>{alignmentView=v;renderAlignmentView()});
 $('setting-align').onchange=()=>{if(!$('setting-align').checked)$('setting-crop').checked=false};$('setting-crop').onchange=()=>{if($('setting-crop').checked)$('setting-align').checked=true};
 $('zoom-out').onclick=()=>setZoom(zoom-.1);$('zoom-in').onclick=()=>setZoom(zoom+.1);$('zoom-fit').onclick=()=>setZoom(1);
 $('animate-toggle').onclick=()=>{animating=!PhotoMotion.getPlaying($('main-animation'));PhotoMotion.setPlaying($('main-animation'),animating);$('animate-toggle').textContent=animating?'暂停':'播放'};
 $('animate-progress').oninput=e=>{PhotoMotion.setPlaying($('main-animation'),false);animating=false;PhotoMotion.setProgress($('main-animation'),Number(e.target.value)/1000);$('animate-toggle').textContent='播放'};
 document.addEventListener('keydown',e=>{if((e.metaKey||e.ctrlKey)&&e.key.toLowerCase()==='o'){e.preventDefault();$('file-picker').click()}if((e.metaKey||e.ctrlKey)&&e.key==='Enter'){e.preventDefault();begin()}if(e.key==='Escape'){if(document.body.classList.contains('focus-mode'))setFocusMode(false);$('drawer').classList.add('hidden');document.body.classList.remove('tools-visible');}if(e.key.toLowerCase()==='f'&&e.shiftKey&&!e.metaKey&&!e.ctrlKey&&!e.altKey&&!(e.target instanceof HTMLInputElement)){e.preventDefault();setFocusMode(!document.body.classList.contains('focus-mode'));}});
}
function setZoom(v){zoom=Math.max(.5,Math.min(2,v));$('artboard').style.setProperty('--zoom',zoom);$('zoom-level').textContent=Math.round(zoom*100)+'%'}
async function init(){setup();PhotoMotion.attach(document);PhotoMotion.setUpdate($('main-animation'),(p,running)=>{$('animate-progress').value=Math.floor(p*1000)});
 try{catalog=await request('/api/catalog');renderCategories();choose(catalog.find(it=>it.id==='hdr_fusion')?.id||catalog[0].id);try{setFocusMode(localStorage.getItem('prl-focus')==='1')}catch{}updateWorkflow();inform(`${catalog.length} 个处理模块已就绪`);}catch(e){inform('无法连接本地服务：'+e.message);}}
init();
