import { animateUI, animateFrames } from './vendor/prescription-ui.js';
import { floatingOwner } from './floating.js';
// Frontend Prescription src/data/studio-motion.ts, applied through Motion.
export const motionTokens = {
  panel: { type: 'spring', stiffness: 310, damping: 38, mass: .8 },
  selection: { type: 'spring', stiffness: 430, damping: 34 },
  enter: { duration: .22, ease: [.22, 1, .36, 1] },
};
// Shared motion primitives. Layout and progress never wait for decoration.
export const reducedMotion = () => matchMedia('(prefers-reduced-motion: reduce)').matches;
const animations = new Map();
const springs=new Map(), ghosts=new WeakMap();
export function finishSpring(element){
  const state=springs.get(element);if(!state)return;
  state.controls.stop();springs.delete(element);state.write(state.target);state.finish();
}
export function springNumber(element, target, {read,write,finish=()=>{}}) {
  const previous=springs.get(element),value=previous?.value??read(),velocity=previous?.velocity??0;
  previous?.controls.stop();
  if(reducedMotion()){springs.delete(element);write(target);finish();return;}
  const state={value,velocity,target,write,finish,time:performance.now()};springs.set(element,state);
  state.controls=animateUI(value,target,{...motionTokens.panel,velocity,
    onUpdate:next=>{
      if(!element.isConnected){state.controls?.stop();springs.delete(element);return;}
      const now=performance.now();state.velocity=(next-state.value)/Math.max(.001,(now-state.time)/1000);
      state.time=now;state.value=next;write(next);
    },
    onComplete:()=>{if(springs.get(element)!==state)return;write(target);springs.delete(element);finish();},
  });
}
export function animate(element, frames, options = {}) {
  if (!element?.isConnected) return;
  if(reducedMotion()){animations.get(element)?.cancel();animations.delete(element);return;}
  animations.get(element)?.cancel();
  const properties=Object.fromEntries(Object.keys(frames[0]).map(key=>[key,frames.map(frame=>frame[key])]));
  const previous=Object.fromEntries(Object.keys(properties).map(key=>[key,element.style[key]]));
  const cleanup=()=>{for(const [key,value] of Object.entries(previous))element.style[key]=value;};
  const timing={...motionTokens.enter,...options,duration:(options.duration??220)/1000,delay:(options.delay??0)/1000};
  delete timing.easing;delete timing.fill;
  // Finite DOM feedback uses Motion's native-frame driver so its cached effect
  // values cannot reapply stale opacity/transform after inline cleanup.
  const controls=typeof Element==='undefined'?null:animateFrames(element,properties,timing);
  let cancelled;
  const interrupted=new Promise(resolve=>{cancelled=resolve;});
  const animation=controls?{finished:Promise.race([Promise.resolve(controls),interrupted]),cancel:()=>{controls.cancel();cleanup();cancelled();},complete:()=>{controls.complete();cleanup();}}:element.animate(frames,{duration:220,...options});
  animations.set(element, animation);
  animation.finished
    .catch(() => {})
    .finally(() => {
      if (animations.get(element) === animation){animations.delete(element);cleanup();}
    });
  return animation;
}
export function enter(element, distance = 6, options = {}) {
  ghosts.get(element)?.remove();ghosts.delete(element);
  const running=animations.has(element),style=running?getComputedStyle(element):null;
  return animate(element, [
    { opacity: style?.opacity??0, translate: style?.translate==='none'?'0 0':style?.translate??`0 ${distance}px` },
    { opacity: 1, translate: '0 0' },
  ], options);
}
export function show(element, distance = 6) {
  if (!element) return;
  element.classList.remove('hidden');
  return enter(element, distance);
}
export function hide(element) {
  if (!element || element.classList.contains('hidden')) return;
  if (reducedMotion()) { element.classList.add('hidden'); return; }
  // Small overlays can leave a short exit ghost. Pages release immediately;
  // cloning their galleries and canvases duplicates expensive resources.
  if (!element.matches('.main-layout,.library-page,.jobs-page')) exitGhost(element);
  element.classList.add('hidden');
}
export function stagger(elements, distance = 5, gap = 18) {
  if (reducedMotion()) return;
  [...elements].forEach((element, index) => enter(element, distance, { delay: Math.min(index * gap, 100), fill: 'backwards' }));
}
export function flip(element, before) {
  if (!before?.width || !element.getClientRects().length) return enter(element);
  const after = element.getBoundingClientRect();
  const dx = before.x - after.x,
    dy = before.y - after.y;
  if (Math.abs(dx) + Math.abs(dy) < 2) return;
  return animate(
    element,
    [
      { transform: `translate(${dx}px,${dy}px)`, opacity: 0.7 },
      { transform: 'translate(0px,0px)', opacity: 1 },
    ],
    { duration: 220 },
  );
}
export function exitGhost(element) {
  if (reducedMotion() || !element.getClientRects().length) return;
  const rect = element.getBoundingClientRect(),
    ghost = element.cloneNode(true);
  ghost.removeAttribute('id');
  ghost.querySelectorAll('[id]').forEach((el) => el.removeAttribute('id'));
  ghost.setAttribute('aria-hidden', 'true');
  ghost.inert = true;
  ghost.classList.add('motion-ghost');
  Object.assign(ghost.style, {
    position: 'fixed',
    left: `${rect.x}px`,
    top: `${rect.y}px`,
    width: `${rect.width}px`,
    height: `${rect.height}px`,
    margin: '0',
    zIndex: getComputedStyle(element).zIndex==='auto'?'var(--layer-menu)':getComputedStyle(element).zIndex,
    pointerEvents: 'none',
    transform: 'none',
    translate: 'none',
  });
  floatingOwner(element.parentElement).append(ghost);
  ghosts.get(element)?.remove();ghosts.set(element,ghost);
  const animation = animate(
    ghost,
    [
      { opacity: 0.8, transform: 'translateY(0px) scale(1)' },
      { opacity: 0, transform: 'translateY(6px) scale(.985)' },
    ],
    { duration: 150 },
  );
  if (animation) animation.finished.catch(() => {}).finally(() => {ghost.remove();if(ghosts.get(element)===ghost)ghosts.delete(element);});
  else ghost.remove();
}
export function imageReveal(image) {
  image.classList.remove('image-loading');
}
export function setupDisclosureMotion(root=document) {
  const transitions = new WeakMap();
  const decorate = node => {
    if(node.nodeType!==1 && node!==document)return;
    const summaries=[...(node.matches?.('summary')?[node]:[]),...node.querySelectorAll('summary')];
    for(const summary of summaries)if(!summary.querySelector('.disclosure-chevron')){
      summary.insertAdjacentHTML('beforeend','<svg class="icon disclosure-chevron" aria-hidden="true"><use href="#down"/></svg>');
    }
  };
  decorate(root);
  new MutationObserver(records=>{
    for(const record of records)for(const node of record.addedNodes)decorate(node);
  }).observe(root,{childList:true,subtree:true});
  root.addEventListener('click', event => {
    const summary=event.target.closest('summary'), details=summary?.parentElement;
    if (!details || details.tagName!=='DETAILS' || event.defaultPrevented) return;
    if(reducedMotion()){finishSpring(details);return;}
    if (event.target.closest('button,a,input,select,textarea')) return;
    event.preventDefault();
    const previous=transitions.get(details);
    const opening=previous ? !previous.opening : !details.open;
    const from=details.getBoundingClientRect().height;
    details.style.height='';
    details.open=opening;
    const to=details.getBoundingClientRect().height;
    details.open=true;
    const overflow=previous?.overflow ?? details.style.overflow;
    details.style.overflow='hidden';
    details.style.height=`${from}px`;
    details.dataset.disclosure=opening?'opening':'closing';
    const state={opening,overflow};transitions.set(details,state);
    springNumber(details,to,{read:()=>from,write:height=>{details.style.height=`${height}px`;},finish:()=>{
      if(transitions.get(details)!==state)return;
      details.open=opening;details.style.height='';details.style.overflow=overflow;delete details.dataset.disclosure;transitions.delete(details);
    }});
  });
  root.addEventListener('toggle',event=>{
    const details=event.target;
    if(details.tagName!=='DETAILS'||!details.open)return;
    [...details.children].filter(el=>el.tagName!=='SUMMARY').forEach(el=>enter(el,-3));
  },true);
}

export function setupDialogMotion() {
  // All command dialogs share one entrance and backdrop dismissal contract.
  for(const dialog of document.querySelectorAll('dialog')){
    new MutationObserver(()=>{if(dialog.open){document.dispatchEvent(new Event('studio-overlay'));enter(dialog,4);}}).observe(dialog,{attributes:true,attributeFilter:['open']});
    let outside=false;
    const backdrop=event=>{const r=dialog.getBoundingClientRect();return event.target===dialog&&(event.clientX<r.left||event.clientX>r.right||event.clientY<r.top||event.clientY>r.bottom);};
    dialog.addEventListener('pointerdown',event=>{outside=backdrop(event);});
    dialog.addEventListener('pointerup',event=>{
      if(outside&&backdrop(event)&&dialog.getAttribute('aria-busy')!=='true'){
        if(dialog.dispatchEvent(new Event('cancel',{cancelable:true})))dialog.close();
      }
      outside=false;
    });
    dialog.addEventListener('cancel',event=>{if(dialog.getAttribute('aria-busy')==='true')event.preventDefault();});
  }
}

export function settleMotion() {
  for(const element of springs.keys())finishSpring(element);
  for(const animation of animations.values())animation.complete?.();
  animations.clear();
}
if(typeof document!=='undefined'){
  matchMedia('(prefers-reduced-motion: reduce)').addEventListener('change',e=>{if(e.matches)settleMotion();});
  document.addEventListener('visibilitychange',()=>{if(document.hidden)settleMotion();});
}
