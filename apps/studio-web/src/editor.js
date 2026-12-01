import { createCurvePanel } from './curve-editor.js';
import { parameterControls,helpButton } from './controls.js';
import { editState,editSnapshot,commitEdit } from './edit-state.js';
import { MaskPreview } from './mask-preview.js';

export class PhotoEditor {
  constructor({current,changed,preview,active}) {
    Object.assign(this,{current,changed,preview,active});this.schema=[];this.maskId=null;this.tool=null;this.operation='add';
    this.root=document.getElementById('photo-editor');this.overlay=document.getElementById('mask-overlay');
    this.maskPreview = new MaskPreview({ current, active, message: text => this.message(text),
      display: image => { const c=this.overlay,ctx=c.getContext('2d');ctx.clearRect(0,0,c.width,c.height);ctx.drawImage(image,0,0,c.width,c.height); } });
    this.root.addEventListener('toggle',e=>{if(!e.target.matches('details.edit-section'))return;const task=this.current();if(!task)return;task.editorSections??={};task.editorSections[e.target.dataset.section]=e.target.open;this.changed();},true);
    this.overlay.addEventListener('pointerdown',(e)=>this.drawStart(e));
    this.overlay.addEventListener('pointermove',(e)=>this.drawMove(e));
    this.overlay.addEventListener('pointerup',(e)=>this.drawEnd(e));
    this.overlay.addEventListener('pointercancel',()=>this.cancel());
    document.addEventListener('keydown',(e)=>{if(e.key==='Escape'&&this.stroke){e.preventDefault();e.stopPropagation();this.cancel();}},true);
  }
  async boot(){const r=await fetch('/api/edit/schema');this.schema=(await r.json()).parameters;}
  refresh(){
    this.curveCleanup?.();this.curveCleanup=null;this.curvePaint=null;
    const t=this.current();if(!t)return;const state=editState(t),recipe=state.recipe;this.maskId=recipe.masks.some(m=>m.id===state.maskId)?state.maskId:null;state.maskId=this.maskId;this.root.replaceChildren();
    const states=t.editorSections||{};
    for(const group of ['基本','色彩']){
      const d=document.createElement('details');d.className='edit-section';d.dataset.section=group;d.open=states[group]??(group==='基本');const title=document.createElement('summary');title.textContent=group;d.append(title);
      const c=document.createElement('div');d.append(c);
      this.controls(c,this.schema.filter(s=>s.group===group),recipe.adjustments,t);this.root.append(d);
    }
    this.curvePanel(t);this.maskPanel(t);
    const out=document.createElement('details');out.className='edit-section';out.dataset.section='输出';out.open=t.editorSections?.['输出']??false;out.innerHTML='<summary>输出</summary>';
    const format=document.createElement('select');format.setAttribute('aria-label','照片输出格式');
    for(const [v,label] of [['tiff','TIFF · 16 位 sRGB'],['jpeg','JPEG · sRGB'],['png','PNG · sRGB']])format.add(new Option(label,v));
    format.value=recipe.format;format.onchange=()=>{const before=editSnapshot(t);recipe.format=format.value;this.finish(t,before,false);};out.append(format);
    const encoding=document.createElement('select');encoding.setAttribute('aria-label','TIFF 输入编码');
    encoding.add(new Option('TIFF 输入：sRGB / 嵌入 ICC','srgb'));encoding.add(new Option('TIFF 输入：确认线性 sRGB','linear'));
    encoding.value=recipe.input_encoding;encoding.onchange=()=>{const before=editSnapshot(t);recipe.input_encoding=encoding.value;this.finish(t,before);};out.append(encoding,helpButton('RAW 使用相机白平衡；嵌入 ICC 优先于输入选项。无配置文件的线性 TIFF 需要确认编码。'));
    const reset=document.createElement('button');reset.type='button';reset.className='quiet-button';reset.textContent='重置调整';
    reset.onclick=()=>{const before=editSnapshot(t);recipe.adjustments={};recipe.curves={};recipe.masks=[];this.finish(t,before);};
    const toolbar=document.createElement('div');toolbar.className='edit-actions';toolbar.append(reset);
    this.root.append(out,toolbar);this.state=document.createElement('p');this.state.className='editor-state';this.state.setAttribute('aria-live','polite');this.root.append(this.state);
    this.overlay.classList.toggle('hidden',!this.active());this.paintOverlay();
  }
  controls(root,specs,values,task,paintMask=false){
    let before;
    parameterControls(root,specs,values,event=>{
      if(event.phase==='begin')before=editSnapshot(task);
      else if(event.phase==='input')this.preview(task,true);
      else if(event.phase==='commit'||event.phase==='cancel'){
        if(event.phase==='commit'&&before)commitEdit(task,before);
        before=null;this.changed();this.preview(task,false);
        if(event.phase==='commit'&&paintMask)this.paintOverlay();
      }
    });
  }
  finish(t,before,render=true){commitEdit(t,before);this.changed();if(this.current()===t){this.refresh();if(render)this.preview(t,false);}}
  curvePanel(t){
    const panel=createCurvePanel(t,{changed:this.changed,preview:this.preview});
    this.root.append(panel.element);this.curveCleanup=panel.cleanup;this.curvePaint=panel.paint;
  }
  maskPanel(t){
    const recipe=editState(t).recipe,d=document.createElement('details');d.className='edit-section mask-section';d.dataset.section='局部调整';d.open=t.editorSections?.['局部调整']??false;d.innerHTML='<summary>局部调整</summary>';
    d.append(helpButton('选择工具后在照片上拖动创建选区。红色覆盖显示作用区域。蒙版支持添加、减去、相交和反转，独立保存局部影调。'));
    const list=document.createElement('div');list.className='mask-list';const select=document.createElement('select');select.setAttribute('aria-label','当前局部调整');
    select.add(new Option('新建局部调整',''));recipe.masks.forEach(m=>{const option=new Option(m.name,m.id);option.setAttribute('data-user-content','');select.add(option);});select.value=this.maskId||'';
    select.onchange=()=>{this.maskId=select.value;editState(t).maskId=this.maskId;this.refresh();this.changed();};
    const del=document.createElement('button');del.textContent='删除';del.disabled=!select.value;del.onclick=()=>{const b=editSnapshot(t);recipe.masks=recipe.masks.filter(m=>m.id!==this.maskId);this.maskId=null;this.finish(t,b);};list.append(select,del);d.append(list);
    const tools=document.createElement('div');tools.className='mask-tools';
    for(const [type,label] of [['brush','笔刷'],['linear','线性渐变'],['radial','径向渐变'],['luminance','亮度范围'],['color','颜色范围']]){
      const b=document.createElement('button');b.textContent=label;b.classList.toggle('active',this.tool===type);b.onclick=()=>{this.tool=this.tool===type?null:type;t.editorSections??={};t.editorSections['局部调整']=true;this.refresh();};tools.append(b);
    }d.append(tools);
    const models=document.createElement('div');models.className='mask-tools';
    for(const [target,label] of [['sky','识别天空'],['subject','识别主体']]){const b=document.createElement('button');b.textContent=label;b.onclick=()=>this.segment(t,target);models.append(b);}
    const point=document.createElement('button');point.textContent='点选修正';point.onclick=()=>{this.tool='model-point';this.refresh();};models.append(point);d.append(models,helpButton('在设置中安装选区模型。Shift 点击可排除区域。'));
    const op=document.createElement('select');op.setAttribute('aria-label','选区组合');for(const [v,l] of [['add','添加'],['subtract','减去'],['intersect','相交']])op.add(new Option(l,v));op.value=this.operation;op.onchange=()=>this.operation=op.value;d.append(op);
    const mask=recipe.masks.find(m=>m.id===this.maskId);
    if(mask){
      const name=document.createElement('input');name.type='text';name.maxLength=80;name.value=mask.name;name.setAttribute('aria-label','局部调整名称');
      name.onchange=()=>{const b=editSnapshot(t);mask.name=name.value.trim()||'局部调整';this.finish(t,b,false);};d.append(name);
      const enabled=document.createElement('label');enabled.className='checkline';const check=document.createElement('input');check.type='checkbox';check.checked=mask.enabled!==false;check.onchange=()=>{const b=editSnapshot(t);mask.enabled=check.checked;this.finish(t,b);};enabled.append(check,document.createTextNode('启用局部调整'));d.append(enabled);
      const invert=document.createElement('button');invert.textContent=mask.invert?'取消反转':'反转选区';invert.onclick=()=>{const b=editSnapshot(t);mask.invert=!mask.invert;this.finish(t,b);};d.append(invert);
      const c=document.createElement('div');
      this.controls(c,[{key:'opacity',label:'不透明度',type:'number',min:0,max:1,step:.01,default:1,neutral:1,help:'局部调整的混合比例。'},{key:'feather',label:'羽化',type:'number',min:0,max:.25,step:.005,default:0,neutral:0,help:'按画面比例柔化选区边缘。'}],mask,t,true);d.append(c);
      const local=document.createElement('div');this.controls(local,this.schema,mask.adjustments,t,true);d.append(local);
      const component=mask.components.at(-1);
      if(component&&['luminance','color','brush'].includes(component.type)){
        const specs=component.type==='luminance'?[['low','范围下限',0,1,.01,0],['high','范围上限',0,1,.01,1]]:component.type==='color'?[['tolerance','颜色容差',.01,1,.01,.2]]:[['radius','笔刷半径',.005,.2,.005,.03],['hardness','笔刷硬度',0,1,.01,.5]];
        const c=document.createElement('div');this.controls(c,specs.map(([key,label,min,max,step,defaultValue])=>({key,label,min,max,step,type:'number',default:defaultValue,help:'调整当前选区。'})),component,t,true);d.append(c);
      }
    }
    this.root.append(d);this.overlay.classList.toggle('drawing',!!this.tool&&this.active());
  }
  xy(e){const b=this.stroke?(this.stroke.bounds??=this.overlay.getBoundingClientRect()):this.overlay.getBoundingClientRect();return [Math.max(0,Math.min(1,(e.clientX-b.left)/b.width)),Math.max(0,Math.min(1,(e.clientY-b.top)/b.height))];}
  drawStart(e){
    if(!this.tool||!this.active()||e.button!==0)return;e.preventDefault();e.stopPropagation();const t=this.current(),r=editState(t).recipe,before=editSnapshot(t);
    if(this.tool==='model-point'){const xy=this.xy(e),reference=r.masks.find(m=>m.id===this.maskId)?.components.findLast(p=>p.type==='raster')?.reference,selection=editState(t).modelSelections?.[reference];this.segment(t,selection?.target||'subject',[{x:xy[0],y:xy[1],label:e.shiftKey?0:1}],!!selection);return;}
    if(r.masks.length>=24&&!r.masks.some(m=>m.id===this.maskId)){this.message('最多支持 24 个局部调整');return;}
    let mask=r.masks.find(m=>m.id===this.maskId);if(!mask){mask={id:crypto.randomUUID(),name:`局部 ${r.masks.length+1}`,enabled:true,opacity:1,feather:0,adjustments:{},components:[]};r.masks.push(mask);this.maskId=mask.id;editState(t).maskId=this.maskId;}
    const xy=this.xy(e);
    const part={type:this.tool,operation:this.operation};
    if(this.tool==='brush')Object.assign(part,{strokes:[[xy]],radius:.03,hardness:.5});
    if(this.tool==='linear')Object.assign(part,{start:xy,end:xy});
    if(this.tool==='radial')Object.assign(part,{center:xy,radius:.01,aspect:1,hardness:.5});
    if(this.tool==='luminance')Object.assign(part,{low:.2,high:.8});
    if(this.tool==='color'){
      const image=document.getElementById('base-image'),c=document.createElement('canvas');c.width=1;c.height=1;
      try{const ctx=c.getContext('2d');ctx.drawImage(image,xy[0]*image.naturalWidth,xy[1]*image.naturalHeight,1,1,0,0,1,1);part.color=[...ctx.getImageData(0,0,1,1).data].slice(0,3).map(x=>x/255);}catch{part.color=[.5,.5,.5];}part.tolerance=.2;
    }
    if(mask.components.length>=64){this.message('当前蒙版最多支持 64 个选区');return;}
    mask.components.push(part);this.stroke={t,before,part,start:xy};this.overlay.setPointerCapture(e.pointerId);this.paintOverlay();
  }
  drawMove(e){if(!this.stroke)return;e.preventDefault();const s=this.stroke,xy=this.xy(e);if(s.part.type==='brush'){const points=s.part.strokes[0],last=points.at(-1);if(points.length<10000&&Math.hypot(xy[0]-last[0],xy[1]-last[1])>.001)points.push(xy);}if(s.part.type==='linear')s.part.end=xy;if(s.part.type==='radial')s.part.radius=Math.max(.005,Math.hypot(xy[0]-s.start[0],xy[1]-s.start[1]));this.scheduleOverlay();}
  drawEnd(e){if(!this.stroke)return;e.stopPropagation();const {t,before}=this.stroke;this.stroke=null;this.finish(t,before);}
  cancel(){if(!this.stroke)return;const {t,before}=this.stroke;editState(t).recipe=before;this.stroke=null;this.refresh();this.preview(t,false);}
  scheduleOverlay(){if(this.overlayFrame==null)this.overlayFrame=requestAnimationFrame(()=>this.paintOverlay());}
  paintOverlay(){
    cancelAnimationFrame(this.overlayFrame);this.overlayFrame=null;
    // Keep all pointer samples; share geometry until the next display frame.
    if(this.stroke)this.stroke.bounds=null;
    const c=this.overlay,width=Math.max(1,c.clientWidth),height=Math.max(1,c.clientHeight);
    if(c.width!==width)c.width=width;if(c.height!==height)c.height=height;
    const ctx=c.getContext('2d');ctx.clearRect(0,0,c.width,c.height);
    const t=this.current(),m=t&&this.active()?editState(t).recipe.masks.find(x=>x.id===this.maskId):null;
    if(!m){this.maskPreview.release();return;}
    ctx.strokeStyle='#f07569';ctx.fillStyle='#ef766244';ctx.lineWidth=1.5;
    if(!this.stroke){this.maskPreview.schedule(t,m.id);return;}
    this.maskPreview.release();
    for(const p of m.components){
      if(p.type==='linear'){const [x,y]=p.start,[ex,ey]=p.end;const g=ctx.createLinearGradient(x*c.width,y*c.height,ex*c.width,ey*c.height);g.addColorStop(0,'#ed706200');g.addColorStop(1,'#ed706250');ctx.fillStyle=g;ctx.fillRect(0,0,c.width,c.height);ctx.beginPath();ctx.moveTo(x*c.width,y*c.height);ctx.lineTo(ex*c.width,ey*c.height);ctx.stroke();}
      if(p.type==='radial'){const [x,y]=p.center;ctx.beginPath();ctx.arc(x*c.width,y*c.height,p.radius*c.width,0,2*Math.PI);ctx.fill();ctx.stroke();}
      if(p.type==='brush'){ctx.strokeStyle='#ef766255';ctx.lineWidth=p.radius*Math.min(c.width,c.height)*2;ctx.lineCap='round';ctx.lineJoin='round';for(const s of p.strokes){ctx.beginPath();s.forEach(([x,y],i)=>i?ctx.lineTo(x*c.width,y*c.height):ctx.moveTo(x*c.width,y*c.height));ctx.stroke();}}
    }
  }
  async segment(t,target,points=[],refine=false){
    const item=t.items[t.selected];if(!item||this.segmenting)return;this.segmenting=true;
    const state=editState(t),before=editSnapshot(t),revision=state.revision,maskId=this.maskId,reference=state.recipe.masks.find(m=>m.id===maskId)?.components.findLast(p=>p.type==='raster')?.reference,previous=state.modelSelections?.[reference];
    if(refine&&previous)points=[...previous.points,...points];
    if(points.length&&!points.some(p=>p.label===1)){this.segmenting=false;this.message('先点击目标，再用 Shift 点击排除区域');return;}
    if(points.length>64){this.segmenting=false;this.message('点选最多支持 64 个标记，请重新识别选区');return;}
    this.message('正在识别选区…');
    try{const response=await fetch('/api/edit/segment',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({asset_id:item.assetId,target,points,task_id:t.id,revision,backend:localStorage.getItem('photostudio.models.backend')||'cpu'})});
      const result=await response.json();if(!response.ok)throw new Error(result.detail||'选区识别未完成');
      if(editState(t).revision!==revision||t.items[t.selected]?.assetId!==item.assetId)throw new Error('草稿已有新改动，请重新识别选区');
      let mask=refine?state.recipe.masks.find(m=>m.id===maskId):null;
      const component=mask?.components.find(p=>p.type==='raster'&&p.reference===previous?.reference);
      if(component)component.reference=result.reference;
      else{mask={id:crypto.randomUUID(),name:target==='sky'?'天空':'主体',enabled:true,opacity:1,feather:.005,adjustments:{},components:[{type:'raster',operation:'add',reference:result.reference}]};state.recipe.masks.push(mask);}
      state.modelSelections??={};state.modelSelections[result.reference]={target,reference:result.reference,points:points.length?points:(result.boxes||[]).slice(0,8).map(([x,y,r,b])=>({x:Math.max(0,Math.min(1,(x+r)/2/result.width)),y:Math.max(0,Math.min(1,(y+b)/2/result.height)),label:1}))};
      const references=Object.keys(state.modelSelections);for(const key of references.slice(0,Math.max(0,references.length-128)))delete state.modelSelections[key];
      state.maskId=mask.id;this.maskId=mask.id;this.finish(t,before);
    }catch(e){this.message(e.message);}finally{this.segmenting=false;}
  }
  release(){this.cancel();cancelAnimationFrame(this.overlayFrame);this.overlayFrame=null;this.maskPreview.release();}
  message(text){if(this.state)this.state.textContent=text;}
}
