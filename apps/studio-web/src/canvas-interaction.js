// Pointer ownership stays with the canvas, never the browser's image drag UI.
export function setupCanvasInteraction({stage, line, current, compare, pan, commit, toggleZoom}) {
  let drag, pending, frame;
  const clamp=value=>Math.max(0,Math.min(100,value));
  const flush=()=>{
    frame=null;
    const point=pending;pending=null;
    if(!drag||!point||current()!==drag.task)return;
    if(drag.compare){
      const rect=stage.getBoundingClientRect(),horizontal=drag.task.compareDirection==='horizontal';
      drag.task.compare=clamp(100*(horizontal?(point.y-rect.top)/rect.height:(point.x-rect.left)/rect.width));
      compare();
    }else{
      drag.task.pan={x:drag.pan.x+point.x-drag.x,y:drag.pan.y+point.y-drag.y};pan();
    }
  };
  const end=event=>{
    if(!drag || (event?.pointerId!=null && event.pointerId!==drag.pointerId))return;
    cancelAnimationFrame(frame);flush();
    const saved=drag;drag=null;
    stage.classList.remove('panning','comparing');
    if(stage.hasPointerCapture(saved.pointerId))stage.releasePointerCapture(saved.pointerId);
    commit();
  };
  stage.addEventListener('dragstart',e=>e.preventDefault());
  stage.addEventListener('selectstart',e=>e.preventDefault());
  stage.addEventListener('pointerdown',e=>{
    if(e.button!==0 || !e.isPrimary || !current() || e.defaultPrevented || e.target.closest('.mask-overlay.drawing'))return;
    if(drag)end();
    e.preventDefault();
    const task=current(),rect=stage.getBoundingClientRect(),horizontal=task.compareDirection==='horizontal';
    const nearLine=task.view==='compare' && !stage.classList.contains('temporarily-comparing') &&
      (e.target===line || Math.abs((horizontal?e.clientY-rect.top:e.clientX-rect.left)-(horizontal?rect.height:rect.width)*(task.compare??50)/100)<16);
    drag={pointerId:e.pointerId,task,x:e.clientX,y:e.clientY,pan:{...task.pan},compare:nearLine};
    stage.setPointerCapture(e.pointerId);
    stage.classList.add(nearLine?'comparing':'panning');
    if(nearLine)line.focus({preventScroll:true});
  });
  stage.addEventListener('pointermove',e=>{
    if(!drag || e.pointerId!==drag.pointerId)return;
    if(current()!==drag.task){end(e);return;}
    pending={x:e.clientX,y:e.clientY};
    if(frame==null)frame=requestAnimationFrame(flush);
  });
  for(const type of ['pointerup','pointercancel','lostpointercapture'])stage.addEventListener(type,end);
  addEventListener('blur',()=>end());
  line.addEventListener('keydown',e=>{
    const task=current();if(!task || task.view!=='compare')return;
    const step=e.shiftKey?10:1, verticalMove=task.compareDirection==='horizontal'?step:-step;
    const keys={ArrowLeft:-step,ArrowDown:verticalMove,ArrowRight:step,ArrowUp:-verticalMove};
    if(e.key==='Home')task.compare=0;
    else if(e.key==='End')task.compare=100;
    else if(e.key in keys)task.compare=clamp((task.compare??50)+keys[e.key]);
    else return;
    e.preventDefault();e.stopPropagation();compare();commit();
  });
  line.addEventListener('dblclick',e=>{e.preventDefault();e.stopPropagation();if(current()){current().compare=50;compare();commit();}});
  stage.addEventListener('dblclick',e=>{if(!e.target.closest('.mask-overlay.drawing'))toggleZoom();});
}
