import {mountActionMenu} from './vendor/prescription-ui.js';
import {floatingOwner} from './floating.js';

let dismiss;
// Task commands use the same real Radix menu as workflow navigation: bounded
// positioning, roving keys, typeahead, outside dismissal and focus restoration.
export function openTaskMenu(anchor,actions,options={}) {
  dismiss?.(false);
  const host=document.createElement('div');host.className='action-menu-host';
  floatingOwner(anchor).append(host);
  const close=(focus=true)=>{
    if(dismiss!==close)return;
    dismiss=null;anchor.setAttribute('aria-expanded','false');
    options.onClose?.();
    removeEventListener('resize',resize);
    document.removeEventListener('scroll',scroll,true);
    document.removeEventListener('studio-overlay',navigation);
    queueMicrotask(()=>{component.destroy(focus);host.remove();});
  };
  const resize=()=>close(),scroll=()=>{
    const r=anchor.getBoundingClientRect();
    if(!anchor.isConnected||!anchor.getClientRects().length||r.bottom<0||r.top>innerHeight)close(false);
  };
  const navigation=()=>close(false);
  dismiss=close;anchor.setAttribute('aria-haspopup','menu');anchor.setAttribute('aria-expanded','true');
  const component=mountActionMenu(host,anchor,actions,close,options);
  addEventListener('resize',resize);document.addEventListener('scroll',scroll,true);
  document.addEventListener('studio-overlay',navigation);
  return close;
}
