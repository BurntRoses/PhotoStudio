import { curveValue, curvePoint, CURVE_GAP } from './curve.js';
import { editState, editSnapshot, commitEdit } from './edit-state.js';
import { helpButton } from './controls.js';

const CHANNELS=[['luminance','亮度'],['rgb','RGB'],['red','红'],['green','绿'],['blue','蓝']];
const clamp=v=>Math.max(0,Math.min(1,v));

export function createCurvePanel(task,{changed,preview}) {
  const recipe=editState(task).recipe;
  const ui=task.curveUI??={channel:'luminance',point:0};
  const section=document.createElement('details');section.className='edit-section';section.dataset.section='曲线';
  section.open=task.editorSections?.['曲线']??false;
  section.innerHTML='<summary>曲线</summary>';
  const tools=document.createElement('div');tools.className='edit-curve-tools';
  const channel=document.createElement('select');channel.setAttribute('aria-label','曲线通道');
  CHANNELS.forEach(([id,label])=>channel.add(new Option(label,id)));channel.value=ui.channel;
  const reset=document.createElement('button');reset.textContent='复位';reset.title='复位当前通道';
  tools.append(channel,reset,helpButton('拖动两端设置黑白场；底边控制输入范围，左边控制输出范围。点击曲线加点，Delete 删除中间点；方向键调整，Shift 加速，Esc 取消拖动。'));
  const canvas=document.createElement('canvas');canvas.width=560;canvas.height=360;
  canvas.className='edit-curve';canvas.tabIndex=0;
  canvas.setAttribute('aria-label','曲线控制点；Home 黑场，End 白场，方向键调整，Delete 删除中间点');
  const coords=document.createElement('div');coords.className='curve-coordinates';
  const point=document.createElement('select');point.setAttribute('aria-label','曲线控制点');
  const fields=[];let gesture=null;
  const points=()=>recipe.curves[channel.value]||[[0,0],[1,1]];
  const editable=()=>recipe.curves[channel.value]??=[[0,0],[1,1]];
  function notify(before){commitEdit(task,before);changed();paint();preview(task,false);}
  function setPoint(index,x,y){const p=editable();p[index]=curvePoint(p,index,x,y);}
  function graph(){return {x:24,y:12,w:canvas.width-38,h:canvas.height-40};}
  function paint(){
    const ctx=canvas.getContext('2d'),g=graph(),p=points();
    if(!p[ui.point])ui.point=0;
    ctx.clearRect(0,0,canvas.width,canvas.height);
    const theme=getComputedStyle(canvas),text=theme.getPropertyValue('--text').trim()||'#ddd';
    const muted=theme.getPropertyValue('--muted').trim()||'#888';
    const color=({red:'#dd8881',green:'#8fbc8c',blue:'#82a4d8'})[channel.value]||text;
    const histogram=document.getElementById('histogram');
    if(histogram){ctx.globalAlpha=.2;ctx.drawImage(histogram,g.x,g.y,g.w,g.h);ctx.globalAlpha=1;}
    ctx.strokeStyle=muted;ctx.lineWidth=1;ctx.globalAlpha=.3;
    ctx.strokeRect(g.x,g.y,g.w,g.h);
    for(let i=1;i<4;i++){ctx.beginPath();ctx.moveTo(g.x+g.w*i/4,g.y);ctx.lineTo(g.x+g.w*i/4,g.y+g.h);ctx.moveTo(g.x,g.y+g.h*i/4);ctx.lineTo(g.x+g.w,g.y+g.h*i/4);ctx.stroke();}
    ctx.setLineDash([4,5]);ctx.beginPath();ctx.moveTo(g.x,g.y+g.h);ctx.lineTo(g.x+g.w,g.y);ctx.stroke();ctx.setLineDash([]);ctx.globalAlpha=1;
    // Show clipped input regions without changing the image or hiding endpoints.
    ctx.fillStyle=muted;ctx.globalAlpha=.08;
    ctx.fillRect(g.x,g.y,p[0][0]*g.w,g.h);ctx.fillRect(g.x+p.at(-1)[0]*g.w,g.y,(1-p.at(-1)[0])*g.w,g.h);ctx.globalAlpha=1;
    ctx.strokeStyle=color;ctx.lineWidth=2;ctx.beginPath();
    for(let i=0;i<=300;i++){const x=i/300,y=curveValue(p,x);i?ctx.lineTo(g.x+x*g.w,g.y+(1-y)*g.h):ctx.moveTo(g.x+x*g.w,g.y+(1-y)*g.h);}ctx.stroke();
    p.forEach(([x,y],i)=>{ctx.fillStyle=i===ui.point?text:muted;ctx.strokeStyle=theme.backgroundColor;ctx.lineWidth=2;ctx.beginPath();ctx.arc(g.x+x*g.w,g.y+(1-y)*g.h,i===ui.point?6:4.5,0,Math.PI*2);ctx.fill();ctx.stroke();});
    for(const i of [0,p.length-1]){
      const [x,y]=p[i];ctx.fillStyle=i===0?muted:text;
      ctx.beginPath();ctx.moveTo(g.x+x*g.w,g.y+g.h+3);ctx.lineTo(g.x+x*g.w-6,g.y+g.h+13);ctx.lineTo(g.x+x*g.w+6,g.y+g.h+13);ctx.closePath();ctx.fill();
      ctx.beginPath();ctx.moveTo(g.x-3,g.y+(1-y)*g.h);ctx.lineTo(g.x-13,g.y+(1-y)*g.h-6);ctx.lineTo(g.x-13,g.y+(1-y)*g.h+6);ctx.closePath();ctx.fill();
    }
    const labels=p.map((_,i)=>i===0?'黑场':i===p.length-1?'白场':`控制点 ${i}`);
    if(point.options.length!==p.length)point.replaceChildren(...labels.map((label,i)=>new Option(label,String(i))));
    else labels.forEach((label,i)=>point.options[i].textContent=label);
    point.value=String(ui.point);
    fields.forEach(({input,index,axis})=>{
      const i=index==='selected'?ui.point:index==='last'?p.length-1:index;
      input.value=Math.round(p[i][axis]*255);
      input.min=axis===0?Math.ceil((i===0?0:p[i-1][0]+CURVE_GAP)*255-1e-6):0;
      input.max=axis===0?Math.floor((i===p.length-1?1:p[i+1][0]-CURVE_GAP)*255+1e-6):255;
      input.removeAttribute('aria-invalid');input.setCustomValidity('');
    });
  }
  function field(parent,label,index,axis){
    const wrap=document.createElement('label');wrap.textContent=label;
    const input=document.createElement('input');Object.assign(input,{type:'number',min:0,max:255,step:1});
    input.setAttribute('aria-label',label==='输入'||label==='输出'?`曲线${label}值`:label);
    const restore=()=>paint();
    input.onkeydown=e=>{e.stopPropagation();if(e.key==='Escape'){e.preventDefault();restore();input.blur();}else if(e.key==='Enter'){e.preventDefault();input.onchange();input.blur();}};
    input.onchange=()=>{
      if(!input.checkValidity()||input.value===''){input.setAttribute('aria-invalid','true');input.reportValidity();return;}
      const p=editable(),i=index==='selected'?ui.point:index==='last'?p.length-1:index;
      if(p[i][axis]===Number(input.value)/255)return;
      const before=editSnapshot(task),next=[...p[i]];next[axis]=Number(input.value)/255;
      setPoint(i,...next);ui.point=i;notify(before);
    };
    input.addEventListener('focus',()=>input.select());wrap.append(input);parent.append(wrap);fields.push({input,index,axis});
  }
  coords.append(point);field(coords,'输入','selected',0);field(coords,'输出','selected',1);
  const ranges=document.createElement('div');ranges.className='curve-ranges';
  field(ranges,'输入黑场',0,0);field(ranges,'输入白场','last',0);
  field(ranges,'输出黑场',0,1);field(ranges,'输出白场','last',1);
  const rangeDetails=document.createElement('details');rangeDetails.className='curve-range-details';
  rangeDetails.open=Boolean(ui.ranges);rangeDetails.innerHTML='<summary>黑白场范围</summary>';rangeDetails.append(ranges);
  rangeDetails.addEventListener('toggle',()=>{if(ui.ranges===rangeDetails.open)return;ui.ranges=rangeDetails.open;changed();});
  section.append(tools,canvas,coords,rangeDetails);
  point.onchange=()=>{ui.point=Number(point.value);paint();changed();};
  channel.onchange=()=>{ui.channel=channel.value;ui.point=0;paint();changed();};
  reset.onclick=()=>{const before=editSnapshot(task);delete recipe.curves[channel.value];ui.point=0;notify(before);};
  function position(e){const b=canvas.getBoundingClientRect(),g=graph();return [(e.clientX-b.left)*canvas.width/b.width-g.x,(e.clientY-b.top)*canvas.height/b.height-g.y];}
  function hit(e){
    const [px,py]=position(e),g=graph(),p=points(),scale=canvas.clientWidth/canvas.width;
    for(const index of [0,p.length-1]){
      if(py>g.h&&Math.abs(px-p[index][0]*g.w)*scale<12)return {index,axis:0};
      if(px<0&&Math.abs(py-(1-p[index][1])*g.h)*scale<12)return {index,axis:1};
    }
    const distance=p.map(([x,y])=>Math.hypot((x*g.w-px)*scale,((1-y)*g.h-py)*scale));
    const i=distance.indexOf(Math.min(...distance));
    if(distance[i]<12)return {index:i,axis:null};
    return null;
  }
  function cancel(){if(!gesture)return;const {before}=gesture;gesture=null;Object.assign(recipe,structuredClone(before));paint();preview(task,false);}
  canvas.onpointerdown=e=>{
    if(e.button!==0)return;e.preventDefault();const before=editSnapshot(task),g=graph(),[px,py]=position(e);
    let target=hit(e);const p=editable();
    if(!target){
      if(px<0||py<0||px>g.w||py>g.h||p.length>=24)return;
      const x=clamp(px/g.w),index=p.findIndex(v=>v[0]>x);
      // Clicks outside the current input range select its nearest boundary.
      if(index<=0){target={index:index===0?0:p.length-1,axis:null};}
      else if(x-p[index-1][0]>=CURVE_GAP&&p[index][0]-x>=CURVE_GAP){p.splice(index,0,[x,clamp(1-py/g.h)]);target={index,axis:null};}
      else target={index,axis:null};
    }
    ui.point=target.index;gesture={before,axis:target.axis};canvas.setPointerCapture(e.pointerId);canvas.focus({preventScroll:true});paint();
  };
  canvas.onpointermove=e=>{if(!gesture)return;const g=graph(),[px,py]=position(e),old=points()[ui.point];setPoint(ui.point,gesture.axis===1?old[0]:clamp(px/g.w),gesture.axis===0?old[1]:clamp(1-py/g.h));paint();preview(task,true);};
  canvas.onpointerup=e=>{if(!gesture)return;const {before}=gesture;gesture=null;if(canvas.hasPointerCapture(e.pointerId))canvas.releasePointerCapture(e.pointerId);notify(before);};
  canvas.onpointercancel=cancel;canvas.onlostpointercapture=()=>{if(gesture)cancel();};
  canvas.onkeydown=e=>{
    const p=points(),i=ui.point,before=editSnapshot(task),step=(e.shiftKey?10:1)/255;
    if(e.key==='Escape'&&gesture){e.preventDefault();e.stopPropagation();cancel();return;}
    if(e.key==='Home'||e.key==='End'){e.preventDefault();e.stopPropagation();ui.point=e.key==='Home'?0:p.length-1;paint();return;}
    if(['Delete','Backspace'].includes(e.key)&&i>0&&i<p.length-1){editable().splice(i,1);ui.point=Math.min(i,p.length-2);}
    else if(e.key.startsWith('Arrow')){const [x,y]=p[i];setPoint(i,x+(e.key==='ArrowRight'?step:e.key==='ArrowLeft'?-step:0),y+(e.key==='ArrowUp'?step:e.key==='ArrowDown'?-step:0));}
    else return;e.preventDefault();e.stopPropagation();notify(before);
  };
  paint();return {element:section,cleanup:cancel,paint};
}
