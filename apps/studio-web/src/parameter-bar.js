// One transaction per gesture; all values snap to the backend's legal step.
export function snapValue(value, spec) {
  const step = Number(spec.step) || 1;
  const v = Math.max(spec.min, Math.min(spec.max, Number(value)));
  return Number(Math.max(spec.min, Math.min(spec.max, spec.min + Math.round((v-spec.min)/step)*step)).toFixed(8));
}
export function parameterBar(spec, initial, change) {
  const root = document.createElement('div'); root.className = 'parameter-bar';
  root.dataset.tone = ['temperature','tint'].includes(spec.key) ? spec.key : '';
  const input = document.createElement('input');
  Object.assign(input, {type:'number', min:spec.min, max:spec.max, step:spec.step, value:initial});
  input.dataset.param = spec.key; input.setAttribute('aria-label',spec.label);
  const unit = document.createElement('span'); unit.className='parameter-unit'; unit.textContent=spec.unit || '';
  const numeric = document.createElement('div'); numeric.className='parameter-number'; numeric.append(input,unit);
  const track = document.createElement('div'); track.className='parameter-track';
  const slider = document.createElement('input');
  Object.assign(slider,{type:'range',min:spec.min,max:spec.max,step:spec.step,value:initial});
  slider.className='parameter-slider'; slider.setAttribute('aria-label',`${spec.label}滑块`);
  slider.title = `${spec.min}–${spec.max}${spec.unit || ''} · 双击复位 · Shift 大步 · Alt 精调`;
  const neutral = Math.max(spec.min,Math.min(spec.max,spec.neutral ?? spec.default));
  const zero = document.createElement('i'); zero.className='parameter-neutral';
  zero.style.left=`${(neutral-spec.min)/(spec.max-spec.min)*100}%`;
  track.append(zero,slider); root.append(numeric,track);
  const error = document.createElement('span'); error.className='parameter-error'; error.setAttribute('aria-live','polite'); root.append(error);
  let value=Number(initial), start=value, active=false, drag, cancelled=false;
  function paint(v, typing=false) {
    value=v; if(!typing) input.value=String(v); slider.value=String(v);
    const position=(v-spec.min)/(spec.max-spec.min)*100, base=(neutral-spec.min)/(spec.max-spec.min)*100;
    root.style.setProperty('--fill-start',`${Math.min(position,base)}%`);
    root.style.setProperty('--fill-size',`${Math.abs(position-base)}%`);
    error.textContent=''; input.removeAttribute('aria-invalid');
    slider.setAttribute('aria-valuetext',`${v}${spec.unit ? ' '+spec.unit : ''}`);
  }
  function begin(){if(active)return; start=value; active=true; change(start,{phase:'begin'});}
  function preview(v,typing=false){begin();v=snapValue(v,spec);paint(v,typing);change(v,{phase:'input',before:start});}
  function commit(){if(!active)return;active=false;paint(value);change(value,{phase:'commit',before:start});}
  function cancel(){if(!active)return;active=false;paint(start);change(start,{phase:'cancel',before:start});}
  function valid(){return input.value!=='' && Number.isFinite(input.valueAsNumber) && input.checkValidity();}
  function invalid(){error.textContent=`范围 ${spec.min}–${spec.max}${spec.unit ? ' '+spec.unit : ''}，步长 ${spec.step}`;input.setAttribute('aria-invalid','true');}
  slider.onpointerdown=e=>{
    cancelled=false;begin();
    if(e.altKey){e.preventDefault();slider.setPointerCapture(e.pointerId);drag={x:e.clientX,value};}
  };
  slider.onpointermove=e=>{if(drag&&!cancelled)preview(drag.value+(e.clientX-drag.x)/Math.max(100,slider.clientWidth)*(spec.max-spec.min)/10);};
  slider.onpointerup=()=>{drag=null;if(!cancelled)commit();cancelled=false;};
  slider.onpointercancel=()=>{drag=null;cancel();};
  slider.oninput=()=>{if(cancelled){paint(start);return;}preview(slider.value);};
  slider.onchange=()=>{if(!cancelled)commit();};
  input.onfocus=begin;
  input.oninput=()=>{begin();if(valid())preview(input.valueAsNumber,true);else invalid();};
  input.onblur=()=>{if(valid())commit();else cancel();};
  root.onkeydown=e=>{
    if(e.key==='Escape'&&active){e.preventDefault();e.stopPropagation();cancelled=true;drag=null;cancel();}
    if(e.key==='Enter'&&e.target===input){e.preventDefault();if(valid()){commit();input.blur();}else invalid();}
    const keys=['ArrowLeft','ArrowDown','ArrowRight','ArrowUp','Home','End'];
    if(keys.includes(e.key)&&(e.target===slider || (e.target===input&&['ArrowUp','ArrowDown'].includes(e.key)))){
      e.preventDefault();e.stopPropagation();const direction=['ArrowLeft','ArrowDown'].includes(e.key)?-1:1;
      preview(e.key==='Home'?spec.min:e.key==='End'?spec.max:value+direction*Number(spec.step)*(e.shiftKey?10:1));
    }
  };
  root.onkeyup=e=>{if(['ArrowLeft','ArrowDown','ArrowRight','ArrowUp','Home','End'].includes(e.key))commit();};
  slider.onblur=commit;
  slider.ondblclick=e=>{e.preventDefault();begin();preview(spec.default);commit();};
  root.addEventListener('wheel',e=>{
    if(!root.contains(document.activeElement))return;e.preventDefault();begin();
    preview(value+(e.deltaY<0?1:-1)*Number(spec.step)*(e.shiftKey?10:1));commit();
  },{passive:false});
  paint(value);return {root,input,slider};
}
