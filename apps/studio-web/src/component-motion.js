import { animateUI } from './vendor/prescription-ui.js';
import { animate, reducedMotion, motionTokens } from './motion.js';

// A single moving surface follows real selected controls. It never duplicates
// interactive content or mutates the task's stage/approval state.
export function setupComponentMotion() {
  const states = new Map();
  const update = group => {
    const selected = group.querySelector(':scope>button:is([aria-current=step],[aria-selected=true],.active)');
    let state = states.get(group);
    if (!selected || !group.getClientRects().length) { if(state)state.marker.hidden=true; return; }
    const box = selected.getBoundingClientRect(), parent = group.getBoundingClientRect();
    const next = { x:box.left-parent.left+group.scrollLeft, y:box.top-parent.top, width:box.width, height:box.height };
    if(!state){
      const marker=document.createElement('span');marker.className='ps-selection-indicator';marker.setAttribute('aria-hidden','true');
      state={marker};states.set(group,state);
    }
    if(state.marker.parentElement!==group)group.append(state.marker);
    state.marker.hidden=false;
    if(JSON.stringify(next)===JSON.stringify(state.bounds))return;
    state.animation?.stop();
    if(!state.bounds||reducedMotion()){
      Object.assign(state.marker.style,{transform:`translate(${next.x}px,${next.y}px)`,width:`${next.width}px`,height:`${next.height}px`});
    }else{
      state.animation=animateUI(state.marker,{x:next.x,y:next.y,width:next.width,height:next.height},{...motionTokens.selection});
    }
    state.bounds=next;
  };
  for(const group of document.querySelectorAll('.view-switch')){
    let frame;
    const schedule=()=>{if(frame)return;frame=requestAnimationFrame(()=>{frame=null;update(group);});};
    new MutationObserver(records=>{
      if(records.some(r=>r.target!==states.get(group)?.marker&&!(r.addedNodes.length===1&&r.addedNodes[0]===states.get(group)?.marker)))schedule();
    }).observe(group,{subtree:true,childList:true,attributes:true,attributeFilter:['class','aria-current','aria-selected']});
    new ResizeObserver(schedule).observe(group);schedule();
  }
  const pressed = new Map();
  const glyphFeedback=button=>button.matches('[data-feedback="glyph"],.help-button')||!!button.closest('.rating-control,.flag-control');
  const finish=(button,state)=>{
    if(pressed.get(button)!==state||!state.surfaceDone||!state.motionDone)return;
    if(state.glyph){
      button.style.color=state.colorStyle;
      if(state.glyphElement){state.glyphElement.style.transform=state.glyphTransform;state.glyphElement.style.transformOrigin=state.glyphOrigin;}
    }else{
      button.style.transform=state.transform;
      button.style.backgroundColor=state.backgroundStyle;
      button.style.setProperty('--press-base',state.baseStyle);
    }
    button.removeAttribute('data-press');pressed.delete(button);
  };
  const press = button => {
    if(!button||button.disabled||button.getAttribute('aria-disabled')==='true')return;
    const glyph=glyphFeedback(button),glyphElement=glyph?button.querySelector('svg.icon,svg'):null;
    const state=pressed.get(button)||{glyph,glyphElement,colorStyle:button.style.color,
      glyphTransform:glyphElement?.style.transform,glyphOrigin:glyphElement?.style.transformOrigin,
      transform:button.style.transform,backgroundStyle:button.style.backgroundColor,value:1,baseStyle:button.style.getPropertyValue('--press-base'),base:getComputedStyle(button).backgroundColor};
    clearTimeout(state.timer);clearTimeout(state.fadeTimer);
    state.controls?.stop();state.held=true;pressed.set(button,state);
    state.started=performance.now();state.surfaceDone=false;state.motionDone=false;
    button.setAttribute('data-press','true');
    // The input state owns this short surface pulse, including original-library
    // triggers whose hover/checked rules outrank a shared stylesheet selector.
    if(state.glyph)button.style.color='var(--accent)';
    else{
      button.style.setProperty('--press-base',state.base);
      button.style.backgroundColor='color-mix(in srgb,var(--press-base,transparent),var(--text) 20%)';
    }
    state.write=value=>{
      state.value=value;
      if(state.glyph){state.glyphElement.style.transformOrigin='50% 50%';state.glyphElement.style.transform=`${state.glyphTransform} scale(${value})`;}
      else button.style.transform=`${state.transform} scale(${value})`;
    };
    // Photos, tabs and long rows respond through their surface; compact commands
    // may compress slightly without changing layout or moving the image itself.
    state.scale=!reducedMotion()&&(state.glyph?!!state.glyphElement:button.matches('button')&&!button.matches('.thumb-body,.asset-open,[role=tab],.processing-choice,.stage-trigger,.rt-SegmentedControlItem,.rt-SelectTrigger,.history-item,.saved-task>button,.view-switch>button'));
    // Apply the prescription's whileTap .975 pose immediately. A fast click
    // otherwise stopped its 80ms approach before any visible frame was drawn.
    if(state.scale)state.write(Math.min(state.value,state.glyph ? .92 : .975));
  };
  const release=(immediate=false)=>{
    for(const [button,state] of pressed){
      if(!state.held&&!immediate)continue;
      state.controls?.stop();state.held=false;
      if(immediate||!button.isConnected){
        clearTimeout(state.timer);clearTimeout(state.fadeTimer);state.surfaceDone=state.motionDone=true;finish(button,state);continue;
      }
      // Even a very fast click has one readable pulse; rapid presses replace it.
      state.timer=setTimeout(()=>{
        button.removeAttribute('data-press');
        if(state.glyph)button.style.color=state.colorStyle;else button.style.backgroundColor=state.backgroundStyle;
        state.fadeTimer=setTimeout(()=>{state.surfaceDone=true;finish(button,state);},160);
      },Math.max(0,120-(performance.now()-state.started)));
      if(state.scale&&!reducedMotion())state.controls=animateUI(state.value,1,{...motionTokens.selection,onUpdate:state.write,onComplete:()=>{state.motionDone=true;finish(button,state);}});
      else{state.motionDone=true;finish(button,state);}
    }
  };
  const target=e=>e.target.closest('button,a[href],summary,[role=menuitem],[role=menuitemcheckbox],[role=menuitemradio],[role=option],[role=checkbox],[role=radio],[role=switch],[role=tab]');
  document.addEventListener('pointerdown',e=>{if(e.button===0)press(target(e));},true);
  document.addEventListener('pointerup',()=>release(),true);document.addEventListener('pointercancel',()=>release(true),true);addEventListener('blur',()=>release(true));
  document.addEventListener('keydown',e=>{if(!e.repeat&&[' ','Enter'].includes(e.key)&&!e.target.closest('input,textarea,[contenteditable]'))press(target(e));},true);
  document.addEventListener('keyup',e=>{if([' ','Enter'].includes(e.key))release();},true);
  document.addEventListener('click',e=>{const button=target(e);if(button&&!pressed.has(button)){press(button);release();}},true);
  matchMedia('(prefers-reduced-motion: reduce)').addEventListener('change',()=>{
    release(true);for(const [group,state] of states){state.animation?.stop();state.bounds=null;update(group);}
  });
  document.addEventListener('visibilitychange',()=>{if(document.hidden){release(true);for(const [group,state] of states){state.animation?.complete();state.bounds=null;}}else for(const group of states.keys())update(group);});
  // Confirmation is local to the actual control; a short color fade leaves its
  // label, geometry, focus, and next action available immediately.
  return button=>{if(!reducedMotion()){const opacity=Number(getComputedStyle(button).opacity);animate(button,[{opacity:opacity*.68},{opacity}],{duration:180});}};
}
