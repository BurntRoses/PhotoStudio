import { runTool } from './tool-state.js';
import { freshRecipe } from './edit-state.js';

// One catalog binds the existing engine checkpoints to navigation and commands.
const spec = (key, endpoint, receipt, title, options={}) => ({key, endpoint, receipt, title, ...options});
export const REVIEW_MODES = {
  hdr_fusion: spec('hdr_stage','hdr-fusion','hdr_preparation','确认运动保护，开始融合'),
  focus: spec('focus_stage','focus-export','focus_preparation','确认候选，生成成品',{patches:true}),
  denoise: spec('denoise_stage','denoise-export','denoise_preparation','确认降噪候选'),
  precision_average: spec('precision_stage','precision-export','precision_preparation','确认线性候选',{crop:true}),
  average: spec('average_stage','average-export','average_preparation','确认时间平均候选'),
  median: spec('background_stage','background-export','background_preparation','确认背景候选'),
  min: spec('dark_stage','dark-export','dark_preparation','确认暗值候选'),
  max: spec('trail_stage','startrail-export','startrail_preparation','确认星轨候选',{crop:true}),
  timeslice: spec('temporal_stage','temporal-export','temporal_preparation','确认时间切片'),
  gradient_blend: spec('temporal_stage','temporal-export','temporal_preparation','确认渐变候选'),
  motion_trail: spec('motion_stage','motion-composite','motion_preparation','确认主体，生成合成',{frames:1}),
  timelapse: spec('timelapse_stage','video-export','video_preparation','确认工作帧，编码视频',{frames:2,crop:true,fps:true}),
  deflicker: spec('deflicker_stage','video-export','video_preparation','确认补偿，编码视频',{frames:2,crop:true,fps:true}),
  spin360: spec('spin_stage','turntable-export','turntable_preparation','确认帧序，生成旋转序列',{frames:4,crop:true}),
  colmap3d: spec('colmap_stage','reconstruction-start','reconstruction_preparation','确认视角，开始三维重建',{frames:12}),
  photo_cull: spec('selection_stage','selection-export','selection_preparation','确认选片，导出原文件',{frames:1}),
  frame_select: spec('selection_stage','selection-export','selection_preparation','确认保留帧，导出原文件',{frames:1}),
  moon: spec('moon_stage','moon-export','moon_preparation','确认月面候选'),
  astro_stretch: spec('stretch_stage','astro-stretch-export','astro_stretch_preparation','确认拉伸候选'),
  astro_stack: spec('deep_sky_stage','deep-sky-stack','deep_sky_preparation','确认亮场，开始堆叠',{frames:3,crop:true}),
  clahe: spec('contrast_stage','contrast-export','contrast_preparation','确认对比度候选'),
  deblur: spec('restoration_stage','restoration-export','restoration_preparation','确认恢复候选'),
  super_resolution: spec('sr_stage','resolution-export','resolution_preparation','确认超分候选',{crop:true}),
  panorama: spec(null,'panorama-crop','panorama_preparation','采用裁切，生成全景',{crop:true,requiredCrop:true}),
  channel_align: spec(null,'channel-crop','channel_preparation','确认有效裁切',{crop:true,requiredCrop:true}),
};
export function reviewSpec(task, settings={}) {
  if(task.methodId==='astro_stack'&&settings.parameters?.astro_mode!=='deep_sky')return null;
  return REVIEW_MODES[task.methodId]||null;
}
export function previewSettings(task, settings) {
  const draft=structuredClone(settings),s=reviewSpec(task,draft);
  if(s?.key)draft.parameters[s.key]='preview';
  return draft;
}
export function candidateSpec(task) {
  if(task.methodId==='super_resolution'&&task.result?.data?.resolution_input_preparation)return spec(null,'resolution-infer','resolution_input_preparation','确认输入，生成超分候选',{crop:true,inference:true});
  const s=reviewSpec(task,task.result?.snapshot?.settings);
  return s&&task.result?.data?.[s.receipt]&&!task.result.snapshot?.workflowConfirmation?s:null;
}
export function latestRun(task) {return task.runs.findLast(r=>runTool(r,task.methodId)===task.methodId);}
export function workflowKey(task, settings) {
  const copy=previewSettings(task,settings);
  delete copy.edit_recipe;
  return JSON.stringify([task.methodId,task.items.filter(i=>i.included!==false).map(i=>[i.assetId,i.calibrationRole||'auto']),copy,task.preparationReview?.state?.prepared_batch_id||null,task.skyMask||null]);
}
export function candidateStale(task, settings) {
  const snapshot=task.result?.snapshot;
  return !!(snapshot?.workflowKey&&snapshot.workflowKey!==workflowKey(task,settings))||
    (task.methodId==='develop'&&!!snapshot?.settings?.edit_recipe&&
      JSON.stringify(snapshot.settings.edit_recipe)!==JSON.stringify(task.edit?.recipe||freshRecipe()));
}
export function outputType(methodId) {
  return methodId==='colmap3d'?'三维点云':methodId==='spin360'?'旋转序列':['timelapse','deflicker'].includes(methodId)?'视频':['frame_select','photo_cull'].includes(methodId)?'保留照片':'照片';
}
// Describe the current computation, including preparation-only runs. The timeline
// contains observed messages, never a checklist of presumed algorithm stages.
const PROCESS_REVIEW = {
  focus:['准备焦点候选','检查清晰区域、来源图与局部接缝；需要时指定局部来源。'],
  hdr_fusion:['准备曝光融合候选','核对参考帧与运动保护，再确认融合。'],
  denoise:['准备降噪候选','放大检查主体、细节和运动残影，再确认成品。'],
  precision_average:['准备线性平均候选','检查贡献与有效范围，按需调整整数裁切。'],
  average:['准备时间平均候选','检查移动区域与平均效果，再确认成品。'],
  median:['准备背景候选','检查遮挡残留与来源诊断，再确认背景。'],
  min:['准备暗值候选','检查暗部来源与异常像素，再确认成品。'],
  max:['准备轨迹候选','检查轨迹连续性、亮部与裁切，再确认成品。'],
  timeslice:['准备时间切片候选','检查时刻、区域与来源的对应关系。'],
  gradient_blend:['准备时间渐变候选','检查时间过渡、接缝与来源分布。'],
  motion_trail:['准备运动图层','检查主体图层，选择保留帧后合成。'],
  timelapse:['准备视频工作帧','逐帧检查顺序、帧率与裁切，确认后开始编码。'],
  deflicker:['准备去闪烁工作帧','检查亮度补偿与帧序，确认后开始编码。'],
  spin360:['准备转台工作帧','检查相邻视角、首尾衔接和裁切，确认后生成查看器。'],
  colmap3d:['准备三维视角','检查视角覆盖与保留照片，确认后才启动三维重建。'],
  photo_cull:['生成选片建议','结合排名与分组逐张观察，手动决定保留照片。'],
  frame_select:['生成保留帧建议','检查清晰度与建议帧，手动决定保留范围。'],
  moon:['准备月面候选','核对筛帧、月面细节与有效区域。'],
  astro_stack:['准备深空工作帧','检查实际接受的亮场与有效区域，确认后堆叠。'],
  astro_stretch:['准备拉伸候选','检查背景、星点和高光，再确认显示成品。'],
  clahe:['准备对比度候选','检查局部反差、噪点与高光过渡。'],
  deblur:['准备恢复候选','按原尺寸检查边缘与振铃，再确认成品。'],
  super_resolution:['准备超分候选','检查原尺寸局部与插值对照，按需调整有效裁切。'],
  panorama:['准备全景候选','检查接缝与空边，绘制有效裁切后再输出。'],
  channel_align:['准备通道配准候选','检查通道边缘重合与公共有效裁切。'],
};
export function processRun(task) {
  return task.runs.find(r=>r.id===task.processRunId&&runTool(r,task.methodId)===task.methodId)||latestRun(task);
}
export function recordRunProgress(run, info) {
  const message=info.progress_detail?.message||info.progress;
  if(!message)return;
  run.progressMessages??=[];
  if(run.progressMessages.at(-1)!==message)run.progressMessages.push(message);
  run.progressMessages=run.progressMessages.slice(-80);
}
export function processPlan(methodId, run, task) {
  const detail=run?.info?.progress_detail||{},status=run?.status||'queued';
  const complete=status==='finished',running=['queued','running'].includes(status),failed=['failed','cancelled','interrupted'].includes(status);
  const snapshot=run?.snapshot||{},data=run?.info?.result||(task?.result&&task.result.runId===run?.id?task.result.data:{});
  const viewed={methodId,result:{data,snapshot}},candidate=candidateSpec(viewed);
  const spec=reviewSpec(viewed,snapshot.settings||run?.info?.settings||{});
  const confirmed=!!snapshot.workflowConfirmation||!!run?.info?.settings?.source_job&&run.info.method!=='resolution_infer';
  const preview=!confirmed&&(!!candidate||!!spec?.key&&(snapshot.settings||run?.info?.settings)?.parameters?.[spec.key]==='preview');
  const input=!!data?.resolution_input_preparation||methodId==='super_resolution'&&run?.info?.method==='resolution_prepare';
  const runMethod=run?.info?.method||snapshot.method;
  const outputCopy={
    colmap3d:['重建已确认视角','重建结束后查看点云、相机位姿与源视角。'],
    timelapse:['编码已确认工作帧','使用已确认的顺序、帧率和裁切输出视频。'],
    deflicker:['编码已确认工作帧','使用已确认的补偿帧、顺序和帧率输出视频。'],
    spin360:['生成旋转序列','使用已确认视角与裁切生成交互查看器。'],
    photo_cull:['导出已选照片','核对保留数量与导出文件。'],
    frame_select:['导出已选帧','核对保留数量与导出文件。'],
    astro_stack:['堆叠已确认亮场','使用已确认亮场和裁切生成线性成品。'],
  };
  const output=outputCopy[methodId]||['导出已确认候选','按已确认设置生成成品。'];
  const copy=input?['准备超分输入','先检查输入降噪与裁切，确认后运行超分模型。']:preview?(PROCESS_REVIEW[methodId]||['准备处理候选','检查候选与诊断，再确认成品。']):confirmed?output:['生成'+outputType(methodId),'完成后检查结果。'];
  if(runMethod==='reconstruction_confirm')copy[0]='运行三维重建';
  const source=run?.processLog?.length?run.processLog:run?.progressMessages||[];
  const messages=source.map(String).map(line=>line.replace(/^\[[^\]]+\]\s*/,'').trim()).filter(Boolean);
  const currentMessage=detail.message||run?.info?.progress;
  if(currentMessage&&messages.at(-1)!==currentMessage)messages.push(currentMessage);
  // Collapse checkpoint chatter and per-frame counters for the readable outline.
  // Full available engine records remain in the disclosure below it.
  const milestones=new Map();
  const currentId=currentMessage?.replace(/^(读取素材|写入输出)\s*·.*$/,'$1').replace(/\d+\s*\/\s*\d+/g,'{count}');
  for(const message of messages){
    if(/^(开始处理|执行图像处理|处理完成|生成输出与清单)$/.test(message))continue;
    const label=message.replace(/^(读取素材|写入输出)\s*·.*$/,'$1');
    const id=label.replace(/\d+\s*\/\s*\d+/g,'{count}');
    milestones.set(id,{id,label});
  }
  const steps=[...milestones.values()].slice(-6).map(step=>({...step,state:running&&step.id===currentId?'active':failed&&step.id===currentId?'stopped':complete?'done':'recorded'}));
  const awaitingReview=complete&&!!candidate;
  const current=awaitingReview?'等待人工检查':complete?'本次计算已完成':({queued:'等待计算',failed:'处理失败',cancelled:'已取消',interrupted:'运行已中断'}[status]||detail.label||'正在处理');
  return {title:copy[0],observe:copy[1],steps,messages,detail,status,current,running,failed,awaitingReview,preview};
}
export function workflowStages(task, method, settings) {
  const stages=[{id:'inputs',label:task.methodId==='colmap3d'?'视角':'素材',available:true}];
  const review=task.preparationReview;
  if(method?.preparation?.review_supported&&(settings.auto_align||review)){
    stages.push({id:'align',label:'对齐',available:!!review},
      {id:'crop',label:'裁切',available:!!review?.state&&review.state.stage!=='awaiting_registration_confirmation'});
  }
  stages.push({id:'settings',label:task.methodId==='develop'?'调整':'参数',available:true},
    {id:'process',label:['queued','running'].includes(processRun(task)?.status)?'处理进度':'过程回看',available:!!latestRun(task)});
  if(reviewSpec(task,settings))stages.push({id:'inspect',label:'检查',available:!!task.result});
  stages.push({id:'result',label:'结果',available:!!task.result&&!candidateSpec(task)});
  return stages;
}
// Commands describe the viewed checkpoint. Looking back never submits a later one.
export function workflowCommand(task, method, settings, preparationStale=false) {
  if(!task)return {id:'import',label:'导入照片',disabled:true};
  const stage=task.workflowStage||defaultStage(task),latest=latestRun(task),run=stage==='process'?processRun(task):latest,r=task.preparationReview;
  const ready=!task.checking&&!!task.preflight?.ready;
  if(task.submitting)return {id:'wait',label:'正在提交…',disabled:true};
  if(['queued','running'].includes(latest?.status))return {id:'wait',label:latest.status==='queued'?'已加入队列':'正在处理…',disabled:true};
  if(!task.items.length)return {id:'import',label:task.methodId==='colmap3d'?'导入视角':'导入照片'};
  const go=(next,label)=>({id:'stage',next,label});
  if(stage==='inputs')return {...go('settings','检查处理参数'),disabled:!ready};
  if(['align','crop'].includes(stage)){
    if(r?.busy)return {id:'prepare',label:'正在准备…',disabled:true};
    if(preparationStale||!r?.state||r.error)return {id:'prepare'};
    if(stage==='align'&&r.state.stage!=='awaiting_registration_confirmation')return go('crop','继续查看裁切');
    if(stage==='crop'&&r.state.stage==='approved')return go('settings','继续检查参数');
    return {id:'prepare'};
  }
  if(stage==='result'&&task.result&&!candidateSpec(task))return candidateStale(task,settings)||preparationStale
    ? go('settings','重新检查当前设置') : {id:'export',label:`导出${outputType(task.methodId)}`};
  if(stage==='inspect'&&task.result){
    const s=candidateSpec(task);
    if(!s)return go('result','查看成品与导出');
    if(candidateStale(task,settings)||preparationStale)return go('settings','设置已改变，重新检查参数');
    return {id:'confirm',label:s.title};
  }
  if(stage==='process'){
    if(['failed','cancelled','interrupted'].includes(run?.status))return {id:'retry',runId:run.id,label:'按原设置重试本阶段'};
    if(task.result)return go(candidateSpec(task)?'inspect':'result',candidateSpec(task)?'打开候选检查':'查看结果与导出');
  }
  if(needsPreparation(task,method,settings,preparationStale))return {id:'prepare'};
  return {id:'submit',label:task.methodId==='develop'?'生成调整成品':reviewSpec(task,settings)?'生成候选':'生成成品',disabled:!ready};
}
export function needsPreparation(task,method,settings,stale=false) {
  const review=task.preparationReview;
  return review ? review.state?.stage!=='approved'||stale : !!(method?.preparation?.review_supported&&settings.auto_align);
}
export function defaultStage(task) {
  const r=task.preparationReview;
  if(r?.busy)return 'align';
  if(r?.state?.stage==='awaiting_registration_confirmation')return 'align';
  if(['awaiting_crop','awaiting_crop_confirmation'].includes(r?.state?.stage))return 'crop';
  const run=latestRun(task);
  if(run)return 'process';
  if(task.result)return candidateSpec(task)?'inspect':'result';
  return task.items.length?'settings':'inputs';
}
// Validate local syntax only. Engine remains the authority for indices and bounds.
export function parseFrameOrder(value, minimum) {
  if(!value.trim())return undefined;
  const frames=value.trim().split(/[\s,，]+/).map(v=>Number(v)-1);
  if(frames.some(v=>!Number.isInteger(v)||v<0)||new Set(frames).size!==frames.length||frames.length<minimum)
    throw new Error(`请填写至少 ${minimum} 个不重复的帧序号（从 1 开始）`);
  return frames;
}
export function parseRect(value, required=false) {
  if(!value.trim()){if(required)throw new Error('请先填写或采用建议裁切');return undefined;}
  const rect=value.trim().split(/[\s,，×x]+/).map(Number);
  if(rect.length!==4||rect.some(v=>!Number.isInteger(v))||rect[0]<0||rect[1]<0||rect[2]<16||rect[3]<16)
    throw new Error('裁切格式为 X, Y, 宽度, 高度，使用整数像素，宽高至少 16');
  return rect;
}
