import {escapeHTML as esc} from './controls.js';

export class SelectionResult {
  constructor(root,observe){this.root=root;this.observe=observe;}
  render(task){
    const result=task.result,report=result?.data?.selection_confirmation;
    this.root.classList.toggle('hidden',!report||task.view!=='result');
    if(!report)return;
    const key=`${task.id}:${result.runId}`;if(this.key===key)return;this.key=key;
    const sources=report.kept_frames.map(index=>({index,item:result.snapshot.items[index]}));
    this.root.innerHTML=`<header><b>已保留 ${sources.length} / ${result.snapshot.items.length} 张</b><span class="soft">原文件 · 点击放大观察</span></header><div class="selection-result-grid">${sources.map(({index,item})=>`<button data-selected-frame="${index}"><img src="/api/assets/${encodeURIComponent(item.assetId)}/preview?edge=480" loading="lazy" alt="${esc(item.name)}"><span>${index+1} · ${esc(item.name)}</span></button>`).join('')}</div>`;
    this.root.querySelectorAll('[data-selected-frame]').forEach(button=>button.onclick=()=>{
      const item=result.snapshot.items[Number(button.dataset.selectedFrame)];
      this.observe({url:`/api/assets/${encodeURIComponent(item.assetId)}/preview?edge=2400`,label:item.name});
    });
  }
}
