import { $, icon } from './controls.js';
import { enter, show, hide } from './motion.js';
import { mountInformationSegments } from './vendor/prescription-ui.js';

// Fixed editing column; auxiliary tools use dialogs and jobs have their own page.
export class Panels {
  constructor(layout, onChange, navigate) {
    this.layout=layout; this.onChange=onChange; this.navigate=navigate;
    const informationTabs=document.querySelector('.information-tabs');
    informationTabs.removeAttribute('role');informationTabs.removeAttribute('aria-label');
    this.informationSegments=mountInformationSegments(informationTabs,tab=>this.infoTab(tab));
    new MutationObserver(()=>this.informationSegments.render(this.layout.information?.tab||'histogram')).observe(document.documentElement,{attributes:true,attributeFilter:['data-theme']});
    this.narrowOpen=new Set(); this.lastFocus=new Map(); this.booting=true;
    document.body.classList.add('professional-workbench');
    this.drawerClose=document.createElement('button');this.drawerClose.className='inspector-close';this.drawerClose.innerHTML=icon('close');this.drawerClose.setAttribute('aria-label','关闭参数面板');this.drawerClose.title='关闭参数面板';this.drawerClose.onclick=()=>this.close('parameters');$('dock-right').prepend(this.drawerClose);
    for(let p of document.querySelectorAll('[data-panel]')){
      const id=p.dataset.panel;layout[id]??={};
      Object.assign(layout[id],{mode:p.hasAttribute('data-task-panel')?'right':'dialog',open:p.hasAttribute('data-task-panel'),collapsed:false});
      if(id==='jobs'){
        p.id='jobs-page';p.classList.add('jobs-page');p.classList.remove('workspace-panel');
        document.querySelector('.workbench').prepend(p);p.classList.add('hidden');continue;
      }
      if(id==='output')continue;
      if(!p.hasAttribute('data-task-panel')){
        // Native modal top-layer owns background inertness and focus trapping.
        // Keep the existing panel attributes/children and all public entry IDs.
        const dialog=document.createElement('dialog');
        for(const attribute of p.attributes)dialog.setAttribute(attribute.name,attribute.value);
        dialog.append(...p.childNodes);p.replaceWith(dialog);p=dialog;
        p.addEventListener('cancel',event=>{event.preventDefault();this.close(id);});
        p.addEventListener('close',()=>{if(!p.open&&this.modal===id)this.close(id);});
      }
      const header=document.createElement('header');header.className='fixed-panel-head';
      const title=document.createElement('b');title.textContent=p.dataset.title;header.append(title);
      if(id==='information'){
        const toggle=document.createElement('button');toggle.id='information-toggle';toggle.className='information-toggle';toggle.dataset.feedback='glyph';
        toggle.innerHTML=icon('info')+'<span>影像信息</span>'+icon('right');
        toggle.setAttribute('aria-expanded','false');toggle.setAttribute('aria-controls','information-body');
        p.querySelector('.panel-body').id='information-body';p.classList.add('information-collapsed');
        toggle.onclick=()=>this.revealInformation(p.classList.contains('information-collapsed'));
        header.replaceChildren(toggle);
      }
      if(!p.hasAttribute('data-task-panel')){
        const close=document.createElement('button');close.innerHTML=icon('close');close.title=`关闭${p.dataset.title}`;close.setAttribute('aria-label',close.title);close.onclick=()=>this.close(id);header.append(close);
        p.setAttribute('role','dialog');p.setAttribute('aria-modal','true');p.setAttribute('aria-label',p.dataset.title);p.tabIndex=-1;
      }
      p.prepend(header);this.apply(id,false);
    }
    // Results share the upper information area, not a second scrolling panel.
    const result=$('result-list');$('information-results').append(result);this.panel('output').classList.add('hidden');
    this.restoreOrder();this.booting=false;
    addEventListener('resize',()=>{for(const id of Object.keys(layout))this.apply(id,false);});
    document.addEventListener('keydown',e=>{
      if(e.key==='Escape'&&!e.defaultPrevented){if(this.modal){e.preventDefault();this.close(this.modal);}else if(this.narrowOpen.size){e.preventDefault();this.close('parameters');}}
      if(e.key==='Tab'&&(this.modal||(innerWidth<=860&&this.narrowOpen.size))){const panel=this.modal?this.panel(this.modal):$('dock-right'),els=[...panel.querySelectorAll('button:not([disabled]),input:not([disabled]),textarea:not([disabled]),select:not([disabled]),summary,[tabindex="0"],a[href]')].filter(el=>el.getClientRects().length),first=els[0],last=els.at(-1);if(e.shiftKey&&document.activeElement===first){e.preventDefault();last?.focus();}else if(!e.shiftKey&&document.activeElement===last){e.preventDefault();first?.focus();}}
    });
  }
  panel(id){return document.querySelector(`[data-panel="${id}"]`);}
  open(id){
    if(document.body.classList.contains('focus-viewing')){document.body.classList.remove('focus-viewing');this.onFocusExit?.();}
    if(id==='jobs'){this.navigate?.('jobs');return;}
    if(id==='output'){this.infoTab('results');id='information';}
    if(id==='information')this.revealInformation(true);
    const panel=this.panel(id);if(!panel)return;
    if(panel.hasAttribute('data-task-panel')){
      if(innerWidth<=860){this.lastFocus.set('parameters',document.activeElement);this.narrowOpen.add('parameters');}
    }else{
      if(this.modal&&this.modal!==id)this.close(this.modal);
      this.lastFocus.set(id,document.activeElement);this.modal=id;
      this.layout[id].open=true;
    }
    if(panel.hasAttribute('data-task-panel'))for(const key of ['information','parameters'])this.apply(key,false);
    this.apply(id);
    if(panel instanceof HTMLDialogElement){if(!panel.open)panel.showModal();}
    else show(panel,4);
    if(panel.hasAttribute('data-task-panel')&&innerWidth<=860)this.drawerClose.focus();
    if(!panel.hasAttribute('data-task-panel'))panel.querySelector('button')?.focus({preventScroll:true});
  }
  close(id){
    if(!id)return;if(id==='output')id='information';const panel=this.panel(id);if(!panel)return;
    hide(panel);
    if(panel instanceof HTMLDialogElement&&panel.open)panel.close();
    if(panel.hasAttribute('data-task-panel'))this.narrowOpen.clear();else this.layout[id].open=false;
    if(this.modal===id)this.modal=null;
    if(panel.hasAttribute('data-task-panel'))for(const key of ['information','parameters'])this.apply(key,false);
    this.apply(id);const focus=this.lastFocus.get(id);if(focus?.isConnected)focus.focus({preventScroll:true});
  }
  infoTab(tab){
    const changed=this.layout.information?.tab!==tab;
    this.informationSegments.render(tab);
    document.querySelectorAll('[data-info-page]').forEach(p=>p.classList.toggle('hidden',p.dataset.infoPage!==tab));
    this.layout.information.tab=tab;
    if(changed)enter(document.querySelector(`[data-info-page="${tab}"]`),3);
  }
  revealInformation(expanded){
    if(this.panel('information').classList.contains('information-collapsed')===!expanded)return;
    this.panel('information').classList.toggle('information-collapsed',!expanded);
    $('information-toggle').setAttribute('aria-expanded',String(expanded));
    requestAnimationFrame(()=>dispatchEvent(new Event('resize')));
  }
  apply(id,save=true){
    const p=this.panel(id),s=this.layout[id];if(!p||id==='jobs'||id==='output')return;
    if(p.hasAttribute('data-task-panel')){
      const visible=innerWidth>860||this.narrowOpen.size>0;
      p.classList.add('fixed-panel');p.classList.toggle('hidden',!visible);
      if(p.parentElement!==$('dock-right'))$('dock-right').append(p);
    }else{
      p.classList.add('modal-panel');p.classList.toggle('hidden',!s.open);
    }
    for(const k of ['left','top','height','width','zIndex'])p.style[k]='';
    this.syncDocks();if(save&&!this.booting)this.onChange();
  }
  restoreOrder(){const dock=$('dock-right');for(const id of ['information','parameters']){const p=this.panel(id);if(p)dock.append(p);}this.infoTab(this.layout.information?.tab||'histogram');this.syncDocks();}
  taskVisible(visible){this.visible=visible;document.querySelectorAll('[data-task-panel]').forEach(p=>p.classList.toggle('task-inactive',!visible));this.syncDocks();}
  syncDocks(){const visible=this.visible!==false&&(innerWidth>860||this.narrowOpen.size>0);$('dock-right').classList.toggle('empty-dock',!visible);$('dock-bottom').classList.add('empty-dock');$('studio').classList.toggle('inspector-open',innerWidth<=860&&this.narrowOpen.size>0);}
  reset(){this.narrowOpen.clear();this.infoTab('histogram');for(const id of Object.keys(this.layout))this.apply(id,false);this.onChange();}
}
