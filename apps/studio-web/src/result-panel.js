import { icon, escapeHTML } from './controls.js';
import { runTool } from './tool-state.js';
import { resultMedia, outputGroup, exportOutput } from './result-media.js';
import { candidateSpec } from './workflow-model.js';

const spatialLabels={
  'viewer_mesh_3d.html':'闭合网格 · 交互查看',
  'surface_mesh.ply':'闭合网格 · PLY',
  'viewer_dense_3d.html':'稠密点云 · 交互查看',
  'viewer_3d.html':'稀疏结构 · 交互查看',
  'dense_cloud.ply':'稠密点云 · PLY',
  'sparse_cloud.ply':'稀疏点云 · PLY',
  'dense_depth_contact_sheet.jpg':'深度核验图',
  'reconstruction_contact_sheet.jpg':'视角联系表',
  'sparse_model_text.zip':'相机与稀疏模型 · ZIP',
  'dense_reconstruction_report.json':'稠密重建记录 · JSON',
  'reconstruction_report.json':'重建记录 · JSON',
  'reconstruction_preparation.json':'视角准备记录 · JSON',
};

// Preserve focus, enhanced selects and download links while only the canvas
// view changes. The key contains rendered fields, never full photo snapshots.
export class ResultPanel {
  constructor(root, refine, continueProcessing) { this.root = root; this.refine = refine; this.continueProcessing=continueProcessing; }
  render(task, kind, stale=false) {
    const candidate=!!candidateSpec(task);
    const outputs = candidate ? [] : task.result?.data?.outputs || [];
    const runs = task.runs.filter(run => run.info?.result && runTool(run, task.methodId) === task.methodId);
    const name = task.result?.snapshot?.taskName || task.name;
    const elapsed = task.result?.data?.elapsed_seconds;
    const views=task.methodId==='colmap3d'?outputs.filter(output=>/\.html$/i.test(output.name)):[];
    const viewer=resultMedia(task.result?.data,task.methodId,task.resultViewer).primary?.name;
    const key = JSON.stringify([task.id, task.methodId, kind, task.result?.runId, name, elapsed,
      viewer, stale,
      outputs.map(output => [output.name, output.url]),
      runs.map(run => [run.id, run.number, run.info.name])]);
    if (key === this.key) return;
    this.key = key;
    const primary=exportOutput(task.result?.data,task.methodId);
    const label=output=>{
      if(task.methodId==='colmap3d'&&spatialLabels[output.name])return spatialLabels[output.name];
      if(/viewer\.html$/i.test(output.name))return '交互查看器';
      if(/^complete_result\.zip$/i.test(output.name))return '完整成品包 · ZIP';
      if(/^selected_(photos|frames)\.zip$/i.test(output.name))return '保留原片 · ZIP';
      if(output!==primary)return output.name;
      const ext=output.name.split('.').at(-1).toUpperCase();
      return /MP4/.test(ext)?'视频 · MP4':ext==='PLY'?'三维点云 · PLY':ext==='FITS'?'线性影像 · FITS':`成片 · ${ext}`;
    };
    this.root.innerHTML = outputs.length
      ? (views.length>1?`<label class="field"><span>三维显示</span><select id="result-viewer" aria-label="三维显示">${views.map(output=>`<option value="${escapeHTML(output.name)}" ${output.name===viewer?'selected':''}>${escapeHTML((spatialLabels[output.name]||output.name).split(' · ')[0])}</option>`).join('')}</select></label>`:'') +
        (runs.length>1?`<label class="field"><span>运行版本</span><select id="result-run" aria-label="查看运行版本">${runs
          .map(run => `<option value="${run.id}" ${run.id === task.result.runId ? 'selected' : ''}>#${run.number} · ${escapeHTML(run.info.name)}</option>`)
          .join('')}</select></label>`:'') +
        ['成品与数据','预览与诊断','记录与报告'].map(group=>{const files=outputs.filter(o=>outputGroup(o)===group);return files.length?`<details ${group==='成品与数据'?'open':''}><summary>${stale&&group==='成品与数据'?'上次成品':group} · ${files.length}</summary>${files.map(output => `<a class="output-item" title="${escapeHTML(output.name)}" href="${escapeHTML(output.url)}" target="_blank" rel="noopener" download="${escapeHTML(output.name)}">${icon('download')}<span>${escapeHTML(label(output))}</span></a>`).join('')}</details>`:'';}).join('')
      : candidate ? '<p class="soft">确认候选后可导出成品。</p>' : '<p class="soft">完成处理后，成品会出现在这里。</p>';
    if (kind === 'image'&&!candidate) {
      const actions=document.createElement('div');actions.className='result-actions';
      const button = document.createElement('button');
      button.textContent = '精修'; button.className = 'quiet-button';
      button.onclick = () => this.refine(task);
      if(this.continueProcessing){const next=document.createElement('button');next.textContent='继续处理';next.className='quiet-button';next.onclick=this.continueProcessing;actions.append(next);}
      actions.append(button);this.root.prepend(actions);
    }
  }
}
