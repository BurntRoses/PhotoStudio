// Pointer-based ordering shares the same path for mouse, pen and touch.
export function moveSequence(items, ids, target, after=false){
  const group=new Set(ids);
  if(group.has(target)||!items.some(item=>item.id===target))return items;
  const moving=items.filter(item=>group.has(item.id)),rest=items.filter(item=>!group.has(item.id));
  rest.splice(rest.findIndex(item=>item.id===target)+(after?1:0),0,...moving);
  return rest;
}

export function setupSequenceDrag(strip,{current,selection,commit}){
  let gesture,frame,suppressClick=0;
  function target(){
    if(!gesture?.ghost)return;
    strip.querySelectorAll('.drop-before,.drop-after').forEach(el=>el.classList.remove('drop-before','drop-after'));
    const el=document.elementFromPoint(gesture.x,gesture.y)?.closest('[data-item]');
    gesture.target=null;
    if(!el||!strip.contains(el)||gesture.ids.includes(el.dataset.item))return;
    const r=el.getBoundingClientRect();gesture.target=el.dataset.item;gesture.after=gesture.x>r.left+r.width/2;
    el.classList.add(gesture.after?'drop-after':'drop-before');
  }
  function tick(){
    if(!gesture?.ghost)return;
    const r=strip.getBoundingClientRect(),before=strip.scrollLeft;
    if(gesture.y>=r.top-30&&gesture.y<=r.bottom+30){
      if(gesture.x>r.right-38)strip.scrollLeft+=Math.min(18,(gesture.x-r.right+38)/2);
      else if(gesture.x<r.left+38)strip.scrollLeft-=Math.min(18,(r.left+38-gesture.x)/2);
    }
    if(strip.scrollLeft!==before)target();
    frame=requestAnimationFrame(tick);
  }
  function finish(cancel=false){
    if(!gesture)return;const g=gesture;gesture=null;cancelAnimationFrame(frame);
    g.ghost?.remove();strip.classList.remove('sequence-dragging');
    strip.querySelectorAll('.drop-before,.drop-after,.drag-source').forEach(el=>el.classList.remove('drop-before','drop-after','drag-source'));
    if(strip.hasPointerCapture(g.pointerId))strip.releasePointerCapture(g.pointerId);
    if(g.ghost){suppressClick=performance.now()+300;if(!cancel&&g.target&&current()===g.task)commit(g.task,moveSequence(g.task.items,g.ids,g.target,g.after));}
  }
  strip.addEventListener('pointerdown',e=>{
    if(e.button!==0||!e.isPrimary||!e.target.closest('.thumb-body'))return;
    const el=e.target.closest('[data-item]'),task=current();if(!el||!task)return;
    const selected=selection(),id=el.dataset.item;
    gesture={task,id,ids:selected.has(id)?task.items.filter(item=>selected.has(item.id)).map(item=>item.id):[id],pointerId:e.pointerId,startX:e.clientX,startY:e.clientY,x:e.clientX,y:e.clientY};
  });
  strip.addEventListener('pointermove',e=>{
    const g=gesture;if(!g||e.pointerId!==g.pointerId)return;
    g.x=e.clientX;g.y=e.clientY;
    if(!g.ghost&&Math.hypot(g.x-g.startX,g.y-g.startY)<6)return;
    e.preventDefault();
    if(!g.ghost){
      const source=strip.querySelector(`[data-item="${g.id}"]`);if(!source){finish(true);return;}
      g.ghost=source.cloneNode(true);g.ghost.className='thumb thumb-drag-ghost';g.ghost.setAttribute('aria-hidden','true');g.ghost.inert=true;
      const badge=document.createElement('b');badge.className='drag-count';badge.textContent=g.ids.length;g.ghost.append(badge);document.body.append(g.ghost);
      strip.querySelectorAll('[data-item]').forEach(el=>el.classList.toggle('drag-source',g.ids.includes(el.dataset.item)));
      strip.setPointerCapture(e.pointerId);strip.classList.add('sequence-dragging');frame=requestAnimationFrame(tick);
    }
    g.ghost.style.transform=`translate(${g.x+12}px,${g.y-40}px)`;target();
  });
  strip.addEventListener('pointerup',()=>finish());
  strip.addEventListener('pointercancel',()=>finish(true));
  strip.addEventListener('lostpointercapture',()=>finish(true));
  strip.addEventListener('click',e=>{if(e.detail&&performance.now()<suppressClick){e.preventDefault();e.stopImmediatePropagation();}},true);
  document.addEventListener('keydown',e=>{if(e.key==='Escape'&&gesture?.ghost){e.preventDefault();e.stopImmediatePropagation();finish(true);}},true);
  addEventListener('blur',()=>finish(true));
}
