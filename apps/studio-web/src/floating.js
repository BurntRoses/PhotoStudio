// Native top-layer ownership and bounded placement are shared by contextual help
// and the filmstrip popover. Radix menus keep their own collision handling.
export const floatingOwner = anchor => anchor?.closest('dialog[open],[popover]:popover-open') || document.body;

export function placeFloating(element, anchor, {align='start',gap=8}={}) {
  const r=anchor.getBoundingClientRect(),width=element.offsetWidth,height=element.offsetHeight;
  const left=align==='end'?r.right-width:align==='center'?r.left+(r.width-width)/2:r.left;
  const below=innerHeight-r.bottom-gap-8,above=r.top-gap-8;
  const top=height<=below||below>=above?r.bottom+gap:r.top-height-gap;
  Object.assign(element.style,{
    left:`${Math.max(8,Math.min(left,innerWidth-width-8))}px`,
    top:`${Math.max(8,Math.min(top,innerHeight-height-8))}px`,
  });
}

export function setupAnchoredPopover(element,anchor) {
  const place=()=>{
    if(!element.matches(':popover-open'))return;
    if(!anchor.getClientRects().length){element.hidePopover();return;}
    placeFloating(element,anchor,{align:'end'});
  };
  element.addEventListener('toggle',event=>{
    anchor.setAttribute('aria-expanded',String(event.newState==='open'));
    if(event.newState==='open')place();
  });
  addEventListener('resize',place);
  document.addEventListener('scroll',place,true);
  new ResizeObserver(place).observe(element);
}
