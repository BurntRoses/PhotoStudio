/* PhotoRecipeLab frontend with Wikimedia Commons reference search */
'use strict';
const $ = id => document.getElementById(id);
const CATEGORY = ['全部', '曝光', '堆栈', '时间', '几何', '天文', '三维'];
const METHOD_INFO = {
  hdr_fusion: { output: '融合照片 · PNG', kind: '曝光融合', principle: '合并不同曝光中的有效细节，输出适合常规显示的 SDR 结果。', warning: '动态主体可能导致局部重影。', phases: ['曝光采集', '自动对齐', '融合输出'] },
  focus: { output: '清晰合成 · PNG', kind: '焦点合成', principle: '逐张评估清晰区域并融合，以扩展可接受清晰范围。', warning: '焦点呼吸和遮挡边缘仍可能产生接缝。', phases: ['焦点移动', '清晰度评估', '区域融合'] },
  moon: { output: '月面照片 · PNG', kind: '月面堆栈', principle: '筛选清晰帧并进行平移配准、平均堆栈，降低噪声并增强稳定细节。', warning: '当前不是专业多点幸运成像或反卷积流程。', phases: ['连续采样', '筛选与配准', '平均堆栈'] },
  median: { output: '背景恢复 · PNG', kind: '中位数统计', principle: '从时间序列中保留稳定背景，弱化短暂遮挡。', warning: '被持续遮挡的区域无法凭空恢复。', phases: ['固定机位', '遮挡变化', '中位数合成'] },
  average: { output: '时间平均图像 · PNG', kind: '时间平均', principle: '通过时间平均生成平滑运动效果，适合水流、云层和车流。', warning: '效果不完全等同真实长曝光。', phases: ['连续采样', '自动对齐', '时间平均'] },
  max: { output: '轨迹图像 · PNG', kind: '亮值合成', principle: '保留每个像素位置的最大亮值，形成连续轨迹。', warning: '星轨与车轨需要连续完整的时间顺序。', phases: ['连续曝光', '亮值筛选', '轨迹叠加'] },
  panorama: { output: '全景照片 · PNG', kind: '几何拼接', principle: '匹配相邻影像的特征与重叠关系，自动完成投影与融合。', warning: '近距离视差和低纹理场景容易导致失败。', phases: ['重叠拍摄', '特征匹配', '全景融合'] },
  timeslice: { output: '时间切片 · PNG', kind: '时空合成', principle: '从多个时间点抽取切片，组合成单张多时刻图像。', warning: '导入顺序必须对应实际时间。', phases: ['定点记录', '自动对齐', '切片组合'] },
  timelapse: { output: '延时视频 · MP4', kind: '序列编码', principle: '将时间序列图像按顺序编码为视频。', warning: '当前未提供日夜去闪烁与镜头呼吸校正。', phases: ['间隔拍摄', '自动对齐', '视频输出'] },
  spin360: { output: '旋转浏览页 · HTML', kind: '角度序列', principle: '按照拍摄角度顺序切换照片，形成可交互的环绕浏览。', warning: '这不是几何三维模型。', phases: ['环绕拍摄', '角度排序', '交互浏览'] },
  colmap3d: { output: '稀疏点云 · PLY', kind: '三维重建', principle: '利用多视角特征匹配与相机位姿求解，输出稀疏点云。', warning: 'Mac M 系列当前接入的是 COLMAP CPU 稀疏重建。', phases: ['多视角采样', '位姿求解', '点云输出'] }
};
let catalog = [], method = null, batch = null, selectedFiles = [], category = '全部', poller = null, running = false, previewUrls = [], playing = !window.PhotoMotion?.reduced;
let lastPhase = -1;
let activeJob = null, projectFilter = 'all';
const escapeHTML = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const errors = e => e instanceof Error ? e.message : String(e);
async function jsonFetch(path, opt) { const res = await fetch(path, opt); let data; try { data = await res.json(); } catch { throw new Error('无法读取服务响应'); } if (!res.ok) throw new Error(typeof data.detail === 'string' ? data.detail : `请求失败 ${res.status}`); return data; }
function setStage(index) { for (let i = 1; i <= 3; i++) $('stage-' + i).classList.toggle('active', i <= index); }
function renderCategories() { $('categories').replaceChildren(...CATEGORY.map(c => { const b = document.createElement('button'); b.className = 'filter' + (c === category ? ' active' : ''); b.type = 'button'; b.textContent = c; b.setAttribute('aria-pressed', String(c === category)); b.onclick = () => { category = c; renderCategories(); renderGallery(); }; return b; })); }
function renderGallery() {
  const filtered = catalog.filter(x => category === '全部' || x.category === category);
  $('count').textContent = `${String(filtered.length).padStart(2, '0')} / 11`;
  $('recipes').innerHTML = filtered.map(x => `
    <button class="recipe-card" data-method="${escapeHTML(x.id)}" type="button" aria-label="查看${escapeHTML(x.title)}">
      <div class="recipe-art">
        <div class="motion-svg recipe-svg" data-scene="${escapeHTML(x.id)}" role="img" aria-label="${escapeHTML(x.title)} 原理示意"></div>
        <span class="card-index">${String(catalog.findIndex(k => k.id === x.id) + 1).padStart(2, '0')} / 11</span>
        <span class="card-kind">${escapeHTML(METHOD_INFO[x.id].kind)}</span>
      </div>
      <div class="recipe-meta">
        <div class="recipe-kicker"><span>${escapeHTML(x.category)} / ${escapeHTML(x.tag)}</span><span>${escapeHTML(x.shots)}</span></div>
        <div class="recipe-name">${escapeHTML(x.title)}</div>
        <div class="recipe-desc">${escapeHTML(x.subtitle)}</div>
        <div class="card-meta-row"><span>${escapeHTML(METHOD_INFO[x.id].output)}</span><b>查看模块</b></div>
      </div>
    </button>`).join('');
  $('recipes').querySelectorAll('[data-method]').forEach(b => b.addEventListener('click', () => openRecipe(b.dataset.method)));
  PhotoMotion.attach($('recipes'));
}
function clearSelection() {
  activeJob = null; $('current-log-details').classList.add('hidden'); $('current-log').textContent = '';
  batch = null; selectedFiles = [];
  previewUrls.forEach(URL.revokeObjectURL); previewUrls = [];
  $('selection').classList.add('hidden'); $('results').classList.add('hidden'); $('check-status').textContent = ''; $('job-status').textContent = '';
  $('start').disabled = true; $('start').textContent = '导入素材后开始';
  $('upload-area').classList.remove('hidden'); $('try-demo').classList.remove('hidden'); $('orline').classList.remove('hidden');
  $('photo-input').value = ''; setStage(1);
}
function openHome() { if (poller) { clearTimeout(poller); poller = null; } $('projects-page').classList.add('hidden'); $('gallery-page').classList.remove('hidden'); $('recipe-page').classList.add('hidden'); window.scrollTo({ top: 0, behavior: 'smooth' }); history.replaceState(null, '', location.pathname); PhotoMotion.attach($('gallery-page')); }
function onMotionUpdate(t, runningNow) {
  const p = Math.min(2, Math.floor(t * 3));
  $('motion-seek').value = Math.round(t * 1000); $('motion-frame').textContent = `0${p + 1} / 03`;
  if (p !== lastPhase) { lastPhase = p; $('motion-step').textContent = (METHOD_INFO[method?.id]?.phases || [])[p] || '处理流程'; $('motion-phases').querySelectorAll('.phase').forEach((el, i) => el.classList.toggle('active', i === p)); }
  $('motion-toggle').textContent = runningNow ? '暂停' : '播放';
}
function openRecipe(id) {
  const recipe = catalog.find(x => x.id === id); if (!recipe) return; method = recipe; clearSelection();
  $('gallery-page').classList.add('hidden'); $('projects-page').classList.add('hidden'); $('recipe-page').classList.remove('hidden');
  $('breadcrumb-current').textContent = recipe.title; $('detail-tag').textContent = `${recipe.category} / ${METHOD_INFO[id].kind}`; $('detail-title').textContent = recipe.title; $('detail-subtitle').textContent = recipe.subtitle;
  $('detail-shots').textContent = recipe.shots; $('detail-output').textContent = METHOD_INFO[id].output; $('detail-principle').textContent = METHOD_INFO[id].principle; $('detail-alert').textContent = METHOD_INFO[id].warning;
  $('guide-steps').innerHTML = recipe.tips.map((v, i) => `<div class="guide-step"><span class="step-num">${String(i + 1).padStart(2, '0')}</span><div class="step-copy">${escapeHTML(v)}</div></div>`).join('');
  $('guide-checks').innerHTML = recipe.check.map(v => `<span class="requirement">${escapeHTML(v)}</span>`).join('');
  $('reference-search').classList.add('hidden'); $('reference-results').replaceChildren(); $('reference-status').textContent = ''; $('search-query').value = recipe.search;
  $('thirdparty-dataset').classList.toggle('hidden', id !== 'colmap3d'); $('try-demo').classList.toggle('hidden', id === 'colmap3d'); $('orline').classList.toggle('hidden', id === 'colmap3d'); $('fps-setting').classList.toggle('hidden', id !== 'timelapse');
  $('motion-phases').innerHTML = METHOD_INFO[id].phases.map((text, i) => `<button type="button" class="phase ${i === 0 ? 'active' : ''}" data-phase="${i}">${escapeHTML(text)}</button>`).join('');
  $('motion-phases').querySelectorAll('button').forEach(b => b.onclick = () => { playing = false; PhotoMotion.setPlaying($('detail-motion'), false); const v = (Number(b.dataset.phase) + .08) / 3; PhotoMotion.setProgress($('detail-motion'), v); onMotionUpdate(v, false); });
  const enableSmart = ['hdr_fusion', 'focus', 'moon', 'median', 'average', 'timeslice', 'timelapse'].includes(id);
  $('align-auto').checked = enableSmart; $('crop-auto').checked = enableSmart; $('align-auto').disabled = !enableSmart; $('crop-auto').disabled = !enableSmart; $('size-match').checked = !['panorama','colmap3d','spin360'].includes(id); $('size-match').disabled = ['panorama','colmap3d','spin360'].includes(id);
  renderAlgorithmParameters(id);
  lastPhase = -1; PhotoMotion.setScene($('detail-motion'), id); playing = !PhotoMotion.reduced; PhotoMotion.setPlaying($('detail-motion'), playing); onMotionUpdate(0, playing);
  window.scrollTo(0, 0); history.replaceState(null, '', '#' + id);
}
function showPreview(files, synthetic = false) {
  previewUrls.forEach(URL.revokeObjectURL); previewUrls = [];
  $('selection').classList.remove('hidden'); $('upload-area').classList.add('hidden'); $('try-demo').classList.add('hidden'); $('orline').classList.add('hidden');
  $('file-count').textContent = `${batch.count} 张照片${synthetic ? ' · 示例数据' : ''}`; $('preview-strip').replaceChildren();
  const strip = $('preview-strip');
  for (let i = 0; i < Math.min(7, batch.count); i++) {
    const node = document.createElement('div'); node.className = 'preview-thumb'; const f = files[i];
    if (f && f.type.startsWith('image/') && !f.name.toLowerCase().endsWith('.tiff')) { const src = URL.createObjectURL(f); previewUrls.push(src); const im = new Image(); im.src = src; im.alt = f.name; node.append(im); }
    else if (synthetic) { const img = new Image(); img.src = `/api/import/${batch.batch_id}/preview/${i}`; img.alt = '示例素材'; node.append(img); }
    else { const img = new Image(); img.alt = f?.name || '预览'; img.loading='lazy'; img.src = `/api/import/${batch.batch_id}/preview/${i}`; img.onerror=()=>{node.textContent=f?.name?.split('.').pop().toUpperCase()||'RAW'}; node.append(img); }
    strip.append(node);
  }
  setStage(2);
}
async function importFiles(files) {
  if (!files.length) return; clearSelection(); $('job-status').textContent = '正在导入照片…';
  selectedFiles = [...files].sort((a, b) => a.name.localeCompare(b.name, undefined, { numeric: true }));
  const form = new FormData(); selectedFiles.forEach(f => form.append('files', f, f.name));
  try { batch = await jsonFetch('/api/import', { method: 'POST', body: form }); showPreview(selectedFiles); await checkBatch(); }
  catch (e) { $('job-status').textContent = '导入失败：' + errors(e); }
}
async function useDemo() {
  if (!method) return; $('try-demo').disabled = true; $('job-status').textContent = '正在准备示例数据…';
  try { clearSelection(); batch = await jsonFetch('/api/demo/' + method.id, { method: 'POST' }); showPreview([], true); await checkBatch(); }
  catch (e) { $('job-status').textContent = '无法生成：' + errors(e); }
  finally { $('try-demo').disabled = false; }
}
async function checkBatch() {
  if (!batch || !method) return; $('start').disabled = true; $('check-status').textContent = '正在检查素材…';
  try {
    const result = await jsonFetch(`/api/import/${batch.batch_id}/check?method=${encodeURIComponent(method.id)}`);
    const box = $('check-status'); box.replaceChildren();
    const head = document.createElement('div'); head.textContent = result.ready ? '基础检查通过，可以处理。' : '素材暂不符合当前处理要求。'; head.className = result.ready ? '' : 'error'; box.append(head);
    for (const issue of result.errors) { const d = document.createElement('span'); d.className = 'error'; d.textContent = '× ' + issue; box.append(d); }
    for (const info of result.warnings.slice(0, 3)) { const d = document.createElement('span'); d.className = 'warn'; d.textContent = '· ' + info; box.append(d); }
    if (result.defaults) { $('align-auto').checked = !!result.defaults.auto_align && !$('align-auto').disabled; $('crop-auto').checked = !!result.defaults.auto_crop && !$('crop-auto').disabled; $('size-match').checked = !!result.defaults.size_match && !$('size-match').disabled; }
    $('start').disabled = !result.ready; $('start').textContent = result.ready ? '开始处理' : '素材暂不可用'; $('job-status').textContent = '';
  } catch (e) { $('check-status').textContent = '检查失败：' + errors(e); }
}
async function run() {
  if (!batch || !method || running) return; running = true; $('start').disabled = true; $('start').textContent = '正在处理…'; $('results').classList.add('hidden'); $('job-status').textContent = '正在创建任务…';
  try {
    const out = await jsonFetch('/api/run', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ batch_id: batch.batch_id, method: method.id, max_edge: Number($('resolution').value), fps: Number($('fps').value), auto_align: $('align-auto').checked, auto_crop: $('crop-auto').checked, size_match: $('size-match').checked, parameters: readAlgorithmParameters() }) });
    activeJob=out.job_id; $('current-log-details').classList.remove('hidden'); await poll(out.job_id);
  } catch (e) { $('job-status').textContent = '处理失败：' + errors(e); running = false; $('start').disabled = false; $('start').textContent = '重新处理'; }
}
async function poll(job) {
  try {
    const info = await jsonFetch('/api/jobs/' + job); $('job-status').textContent = info.progress || '正在处理…'; if ($('current-log-details').open || info.status==='finished' || info.status==='failed') refreshLog(job, 'current-log');
    if (info.status === 'finished') { running = false; $('start').disabled = false; $('start').textContent = '重新处理'; setStage(3); showResults(info.result, info.batch_id); return; }
    if (info.status === 'failed') throw new Error(info.error || '未能完成'); poller = setTimeout(() => poll(job), 1100);
  } catch (e) { $('job-status').textContent = '处理未完成：' + errors(e); running = false; $('start').disabled = false; $('start').textContent = '重试处理'; }
}
function showResults(result, sourceBatch=null) {
  const area = $('results'); area.classList.remove('hidden'); area.replaceChildren();
  const title = document.createElement('h3'); title.textContent = '处理完成'; area.append(title);
  const description = document.createElement('p'); description.textContent = result.detail; area.append(description);
  const primary = result.outputs.find(f => /\.(png|jpg|jpeg|webp)$/i.test(f.name) && !f.name.includes('focus_map'));
  if (primary && sourceBatch) makeComparison(area, `/api/import/${sourceBatch}/preview/0`, primary.url);
  for (const f of result.outputs) {
    const ext = f.name.toLowerCase().split('.').pop();
    if (['png', 'jpg', 'jpeg', 'webp'].includes(ext) && !f.name.toLowerCase().includes('focus_map')) { const im = new Image(); im.alt = '处理成品'; im.src = f.url; area.append(im); }
    else if (ext === 'mp4') { const video = document.createElement('video'); video.src = f.url; video.controls = true; area.append(video); }
    else if (ext === 'html') { const frame = document.createElement('iframe'); frame.src = f.url; frame.title = f.name; area.append(frame); }
    const link = document.createElement('a'); link.href = f.url; link.className = 'output-link'; link.download = f.name; link.textContent = '下载 ' + f.name; area.append(link);
  }
  area.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
}
async function searchReference() {
  const q = $('search-query').value.trim(); if (!q) return; $('reference-status').textContent = '正在检索参考图…'; $('reference-results').replaceChildren();
  try {
    const data = await jsonFetch('/api/materials/search?q=' + encodeURIComponent(q)); $('reference-status').textContent = `${data.items.length} 张结果`;
    for (const item of data.items) {
      const card = document.createElement('div'); card.className = 'reference-item';
      const img = document.createElement('img'); img.loading = 'lazy'; img.src = item.thumb; img.alt = item.title; card.append(img);
      const content = document.createElement('div'); content.className = 'reference-item-content';
      const name = document.createElement('strong'); name.textContent = item.title; name.title = item.title; content.append(name);
      const license = document.createElement('small'); license.textContent = item.license; content.append(license);
      const actions = document.createElement('div'); actions.className = 'reference-actions';
      const link = document.createElement('a'); link.href = item.page; link.target = '_blank'; link.rel = 'noopener noreferrer'; link.textContent = '查看许可'; actions.append(link);
      const save = document.createElement('button'); save.type = 'button'; save.textContent = '获取原图';
      save.onclick = async () => {
        save.disabled = true; save.textContent = '获取中…';
        try { const r = await jsonFetch('/api/materials/save', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ title: item.title, url: item.url, page: item.page, author: item.author, license: item.license }) }); save.textContent = '打开原图'; save.disabled = false; save.onclick = () => window.open(r.url, '_blank', 'noopener'); }
        catch (e) { save.textContent = '获取失败'; save.title = errors(e); save.disabled = false; }
      };
      actions.append(save); content.append(actions); card.append(content); $('reference-results').append(card);
    }
  } catch (e) {
    $('reference-status').textContent = '暂时无法检索：' + errors(e);
    const a = document.createElement('a'); a.href = 'https://commons.wikimedia.org/w/index.php?search=' + encodeURIComponent(q) + '&title=Special:MediaSearch&type=image'; a.target = '_blank'; a.rel = 'noopener noreferrer'; a.textContent = '直接打开 Commons'; $('reference-results').replaceChildren(a);
  }
}
const PARAMS = {
  moon: { note: '选取清晰度排名靠前的帧', fields: [{ key:'moon_fraction', title:'保留帧比例', type:'select', values:[['0.25','25%'],['0.5','50%'],['0.75','75%'],['1','100%']], value:'0.5' }] },
  focus: { note: '局部清晰度响应平滑', fields: [{ key:'focus_smooth', title:'局部平滑尺度', type:'select', values:[['1','1.0（精细）'],['3','3.0（标准）'],['5','5.0（平滑）']], value:'3' }] },
  panorama: { note: '自动匹配置信阈值，过高可能导致拼接失败', fields: [{ key:'pano_confidence', title:'匹配置信阈值', type:'select', values:[['0.5','0.5（宽松）'],['1','1.0（标准）'],['1.5','1.5（严格）']], value:'1' }] },
  colmap3d: { note: '相邻序列可尝试连续匹配，其余使用全匹配', fields: [{ key:'matcher', title:'照片匹配模式', type:'select', values:[['exhaustive','全图匹配'],['sequential','连续匹配']], value:'exhaustive' }] }
};
function renderAlgorithmParameters(id) {
  const cfg = PARAMS[id]; $('special-params').classList.toggle('hidden', !cfg); $('special-fields').replaceChildren(); if (!cfg) return;
  $('special-note').textContent = cfg.note;
  for (const field of cfg.fields) {
    const label = document.createElement('label'); label.className = 'param-field'; label.textContent = field.title;
    const select = document.createElement('select'); select.dataset.parameter = field.key;
    for (const [value, name] of field.values) { const option = document.createElement('option'); option.value = value; option.textContent = name; if (value === field.value) option.selected=true; select.append(option); }
    label.append(select); $('special-fields').append(label);
  }
}
function readAlgorithmParameters() {
  const result = {}; for (const field of $('special-fields').querySelectorAll('[data-parameter]')) result[field.dataset.parameter] = field.dataset.parameter === 'matcher' ? field.value : Number(field.value);
  return result;
}
async function refreshLog(job, target) {
  try { const data = await jsonFetch(`/api/jobs/${job}/log`); $(target).textContent = data.lines.join('\n') || '暂无日志'; }
  catch { $(target).textContent = '暂无法读取日志'; }
}
function makeComparison(target, before, after) {
  const box = document.createElement('div'); box.className = 'comparison'; box.style.setProperty('--split', '50%');
  const a = document.createElement('img'); a.src = before; a.alt='原始照片'; a.className='compare-source';
  const b = document.createElement('img'); b.src = after; b.alt='处理结果'; b.className='compare-after';
  const handle = document.createElement('div'); handle.className='compare-handle'; handle.setAttribute('aria-hidden', 'true');
  const labelA = document.createElement('span'); labelA.className='compare-label before-label'; labelA.textContent='原图';
  const labelB = document.createElement('span'); labelB.className='compare-label after-label'; labelB.textContent='成品';
  const range = document.createElement('input'); range.type='range'; range.min='0'; range.max='100'; range.value='50'; range.className='compare-range'; range.setAttribute('aria-label','拖动对比原图与成品');
  range.oninput=()=>box.style.setProperty('--split',`${range.value}%`);
  box.append(a,b,handle,labelA,labelB,range); target.append(box);
}
async function openProjects() {
  if (poller) { clearTimeout(poller); poller=null; }
  $('gallery-page').classList.add('hidden'); $('recipe-page').classList.add('hidden'); $('projects-page').classList.remove('hidden');
  window.scrollTo(0,0); history.replaceState(null,'',location.pathname+'#projects');
  renderProjectFilters(); await loadProjects();
}
function renderProjectFilters() {
  const categories=[['all','全部'],['running','运行中'],['queued','排队中'],['finished','已完成'],['failed','失败'],['interrupted','已中断']];
  $('project-filters').replaceChildren(...categories.map(([val,name])=>{ const b=document.createElement('button'); b.type='button'; b.className='filter'+(val===projectFilter?' active':''); b.textContent=name; b.onclick=()=>{projectFilter=val;renderProjectFilters();loadProjects()};return b; }));
}
async function loadProjects() {
  $('project-notice').textContent='正在读取…';
  try {
    const response = await jsonFetch('/api/jobs?limit=200'); const all = response.items; const items=projectFilter==='all'?all:all.filter(x=>x.status===projectFilter);
    $('project-total').textContent=String(response.total); $('project-active').textContent=String(response.active);
    $('project-finished').textContent=String(all.filter(x=>x.status==='finished').length);
    $('project-notice').textContent = `${items.length} 个项目`;
    $('project-list').replaceChildren();
    if (!items.length) { const empty=document.createElement('div');empty.className='empty-project';empty.textContent='暂无项目。完成一次处理后会自动保存在这里。';$('project-list').append(empty);return; }
    for (const item of items) {
      const card=document.createElement('div'); card.className='project-item';
      const info=document.createElement('div'); info.className='project-item-info';
      const top=document.createElement('div');top.className='project-item-top';
      const title=document.createElement('strong');title.textContent=item.name || item.method;top.append(title);
      const status=document.createElement('span'); status.className='status-pill status-'+item.status; status.textContent=({queued:'排队中',running:'运行中',finished:'已完成',failed:'失败',interrupted:'已中断',cancelled:'已取消'})[item.status]||item.status;top.append(status);
      const meta=document.createElement('small'); const timestamp=item.created_at?new Date(item.created_at).toLocaleString('zh-CN',{hour12:false}):'未知时间';meta.textContent=`${timestamp} · ${item.count||0} 张素材 · ${item.progress||''}`;
      info.append(top,meta);card.append(info);
      const controls=document.createElement('div');controls.className='project-item-actions';
      function action(label, handler) { const b=document.createElement('button');b.className='ghost-btn small';b.textContent=label;b.onclick=handler;controls.append(b); }
      action('查看',()=>inspectProject(item.id));
      if (item.status==='queued') action('取消',()=>operateProject(item.id,'cancel'));
      if (['failed','interrupted','finished','cancelled'].includes(item.status)) action('重新运行',()=>operateProject(item.id,'retry'));
      if (!['queued','running'].includes(item.status)) action('删除',()=>deleteProject(item.id));
      card.append(controls);$('project-list').append(card);
    }
  } catch (e) { $('project-notice').textContent='无法读取项目：'+errors(e); }
}
async function inspectProject(id) {
  try {
    const job=await jsonFetch('/api/jobs/'+id); $('project-inspector').classList.remove('hidden');
    $('project-detail-title').textContent=(job.name||job.method)+' · '+id.slice(0,8);
    const content=$('project-detail-content'); content.replaceChildren();
    if (job.status==='finished' && job.result) showResultsIn(content,job.result,job.batch_id);
    else { const msg=document.createElement('p');msg.textContent=job.error||job.progress||'尚无结果';content.append(msg); }
    await refreshLog(id,'project-log'); $('project-inspector').scrollIntoView({behavior:'smooth',block:'start'});
  } catch(e){$('project-notice').textContent='查看失败：'+errors(e)}
}
function showResultsIn(content,result,sourceBatch) {
  const detail=document.createElement('p');detail.className='project-detail-desc';detail.textContent=result.detail;content.append(detail);
  const primary=result.outputs.find(f=>/\.(png|jpg|jpeg|webp)$/i.test(f.name)&&!f.name.includes('focus_map'));
  if (primary && sourceBatch) makeComparison(content,`/api/import/${sourceBatch}/preview/0`,primary.url);
  for (const file of result.outputs) {
    if (/\.html$/i.test(file.name)){const frame=document.createElement('iframe');frame.src=file.url;frame.className='project-preview-iframe';frame.title=file.name;content.append(frame);}
    else if (/\.mp4$/i.test(file.name)){const v=document.createElement('video');v.src=file.url;v.controls=true;content.append(v);}
    const link=document.createElement('a');link.className='output-link';link.href=file.url;link.download=file.name;link.textContent='下载 '+file.name;content.append(link);
  }
}
async function operateProject(id,operation) {
  try { await jsonFetch(`/api/jobs/${id}/${operation}`,{method:'POST'}); await loadProjects(); }
  catch(e) { $('project-notice').textContent='操作失败：'+errors(e); }
}
async function deleteProject(id) {
  if(!confirm('删除这个项目的处理记录和输出文件？原始上传文件仍会保留。'))return;
  try {await jsonFetch(`/api/jobs/${id}`,{method:'DELETE'});$('project-inspector').classList.add('hidden');await loadProjects();}
  catch(e){$('project-notice').textContent='删除失败：'+errors(e)}
}
function setup() {
  const area = $('upload-area');
  area.onclick = () => $('photo-input').click(); area.onkeydown = e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); $('photo-input').click(); } };
  area.addEventListener('dragover', e => { e.preventDefault(); area.classList.add('drag'); }); area.addEventListener('dragleave', () => area.classList.remove('drag')); area.addEventListener('drop', e => { e.preventDefault(); area.classList.remove('drag'); importFiles([...e.dataTransfer.files]); });
  $('photo-input').onchange = e => importFiles([...e.target.files]); $('try-demo').onclick = useDemo; $('change-files').onclick = () => { clearSelection(); $('photo-input').click(); };
  $('start').onclick = run; $('nav-projects').onclick = openProjects; $('project-refresh').onclick = loadProjects; $('close-inspector').onclick=()=>$('project-inspector').classList.add('hidden'); $('back').onclick = openHome; $('home').onclick = openHome; $('nav-explore').onclick = openHome; $('detail-next').onclick = openHome; $('hero-cta').onclick = () => openRecipe('moon'); $('toggle-search').onclick = () => $('reference-search').classList.toggle('hidden'); $('search-btn').onclick = searchReference; $('search-query').onkeydown = e => { if (e.key === 'Enter') searchReference(); };
  $('how').onclick = () => $('help-dialog').showModal(); $('how-inline').onclick = () => $('help-dialog').showModal(); $('close-help').onclick = () => $('help-dialog').close(); $('help-done').onclick = () => $('help-dialog').close();
  $('motion-toggle').onclick = () => { playing = !PhotoMotion.getPlaying($('detail-motion')); PhotoMotion.setPlaying($('detail-motion'), playing); onMotionUpdate(Number($('motion-seek').value) / 1000, playing); };
  $('motion-seek').addEventListener('input', e => { PhotoMotion.setPlaying($('detail-motion'), false); playing = false; const p = Number(e.target.value) / 1000; PhotoMotion.setProgress($('detail-motion'), p); onMotionUpdate(p, false); });
  $('align-auto').addEventListener('change', () => { if (!$('align-auto').checked) $('crop-auto').checked = false; }); $('crop-auto').addEventListener('change', () => { if ($('crop-auto').checked) $('align-auto').checked = true; });
}
async function init() {
  setup(); PhotoMotion.attach($('gallery-page')); PhotoMotion.attach($('recipe-page')); PhotoMotion.setUpdate($('detail-motion'), onMotionUpdate);
  try {
    catalog = await jsonFetch('/api/catalog'); renderCategories(); renderGallery(); const id = decodeURIComponent(location.hash.replace('#', '')); if (id==='projects') await openProjects(); else if (catalog.some(x => x.id === id)) openRecipe(id);
    try { const system = await jsonFetch('/api/system'); $('system-label').textContent = system.mac_m_series ? 'Apple Silicon · 本地运行' : '本地运行'; } catch {}
  } catch (e) { $('recipes').innerHTML = '<p class="error-block">无法连接本地服务。请重新运行启动器。</p>'; }
}
init();
