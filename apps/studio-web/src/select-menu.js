import { mountSelect } from './vendor/prescription-ui.js';

// Native selects remain the engine value/validation owners. The visible control
// is the real Radix Themes Select from the Frontend Prescription component pool.
export function setupSelectMenus() {
  const entries = new Map();
  const measure=document.createElement('canvas').getContext('2d');
  const attributes=['class','style','hidden','disabled','aria-label','id','label','value','selected','data-user-content'];
  const captionText=element=>{
    let text='';
    for(const node of element?.childNodes||[]){
      if(node.nodeType===3)text+=node.textContent;
      else if(node.nodeType===1&&!node.matches('select,.ps-select-host,button'))text+=captionText(node);
    }
    return text;
  };
  const sameOptions=(a,b)=>a?.length===b.length&&a.every((item,index)=>{
    const next=b[index];return item.label===next.label&&item.disabled===next.disabled&&item.group===next.group&&item.user===next.user;
  });
  const enhance = select => {
    const existing=entries.get(select);
    if(existing){
      if(select.nextElementSibling!==existing.host)select.after(existing.host);
      existing.context();return;
    }
    if (select.dataset.enhanced || select.multiple || select.size > 1 || select.closest('.ps-select-host,.radix-themes')) return;
    const original={tabindex:select.getAttribute('tabindex'),ariaHidden:select.getAttribute('aria-hidden'),
      value:Object.getOwnPropertyDescriptor(select,'value'),selectedIndex:Object.getOwnPropertyDescriptor(select,'selectedIndex')};
    select.dataset.enhanced = 'radix';
    select.classList.add('native-select-source'); select.tabIndex = -1; select.setAttribute('aria-hidden', 'true');
    const host = document.createElement('span'); host.className = 'ps-select-host'; host.setAttribute('data-no-i18n', '');
    select.after(host);
    const component = mountSelect(host, index => {
      select.selectedIndex = index;
      select.dispatchEvent(new Event('change', { bubbles: true }));
    });
    let model,options=[],width=42,label='选项',font,labels=[],caption,field,widths=new Map();
    let optionsDirty=true,labelDirty=true,fontDirty=true,contextDirty=false;
    const invalidate=records=>{
      for(const record of records){
        const element=record.target.nodeType===1?record.target:record.target.parentElement;
        if(element===select){
          if(record.type!=='attributes')optionsDirty=true;
          else if(record.attributeName==='aria-label')labelDirty=true;
          // Direct options inherit the native select's disabled state too.
          else if(record.attributeName==='disabled')optionsDirty=true;
          else if(record.attributeName==='class'||record.attributeName==='style')fontDirty=true;
          else if(record.attributeName==='id')contextDirty=true;
        }else if(select.contains(element))optionsDirty=true;
        else if(!element?.closest('select,.ps-select-host,button'))labelDirty=true;
      }
    };
    const paint = () => {
      if (!select.isConnected) return;
      // A value assignment can follow an option edit before the observer fires.
      // Drain those edits so the visible value remains synchronous with native.
      invalidate(observer.takeRecords());
      if(contextDirty)bindContext();
      host.classList.toggle('hidden', select.classList.contains('hidden'));
      if(labelDirty){
        label=select.getAttribute('aria-label')||captionText(caption).trim()||field?.querySelector('span')?.textContent?.trim()||'选项';
        labelDirty=false;
      }
      let measureDirty=false;
      if(fontDirty){
        const next='13px '+getComputedStyle(select).fontFamily;
        if(next!==font){font=next;widths.clear();measureDirty=true;}
        fontDirty=false;
      }
      if(optionsDirty){
        const next=[...select.options].map(option=>({label:option.label,
          disabled:option.disabled||option.parentElement?.disabled===true,
          group:option.parentElement?.tagName==='OPTGROUP'?option.parentElement.label:null,
          user:option.hasAttribute('data-user-content')}));
        if(!sameOptions(options,next)){
          measureDirty=measureDirty||options.length!==next.length||options.some((item,index)=>item.label!==next[index].label);
          options=next;
        }
        optionsDirty=false;
      }
      if(measureDirty){
        measure.font=font;
        const nextWidths=new Map();let maximum=0;
        for(const option of options){
          const value=widths.get(option.label)??measure.measureText(option.label).width;
          nextWidths.set(option.label,value);maximum=Math.max(maximum,value);
        }
        widths=nextWidths;width=Math.ceil(maximum+42);
      }
      const next={label,index:select.selectedIndex,disabled:select.disabled,
        theme:document.documentElement.dataset.theme==='light'?'light':'dark',
        portal:select.closest('dialog,[popover]')||document.body,width,options};
      if(model&&Object.keys(next).every(key=>next[key]===model[key]))return;
      model=next;component.render(model);
    };
    const observer=new MutationObserver(records=>{invalidate(records);paint();});
    const focusLabel=e=>{
      if(e.target===e.currentTarget||e.target.tagName==='SPAN'){e.preventDefault();host.querySelector('button')?.focus();}
    };
    function bindContext(){
      for(const label of labels)label.removeEventListener('click',focusLabel);
      labels=[...(select.labels||[])];caption=labels[0];
      field=select.closest('.property-row,.field');
      observer.disconnect();
      observer.observe(select,{childList:true,subtree:true,characterData:true,attributes:true,attributeFilter:attributes});
      for(const label of labels){
        label.addEventListener('click',focusLabel);
        observer.observe(label,{childList:true,subtree:true,characterData:true});
      }
      if(field&&!caption)observer.observe(field,{childList:true,subtree:true,characterData:true});
      contextDirty=false;labelDirty=fontDirty=true;
    }
    for (const property of ['value', 'selectedIndex']) {
      const descriptor = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, property);
      Object.defineProperty(select, property, {
        configurable: true, get() { return descriptor.get.call(this); },
        set(value) { descriptor.set.call(this, value); paint(); },
      });
    }
    select.addEventListener('change',paint);
    const destroy=()=>{
      observer.disconnect();component.destroy();host.remove();
      select.removeEventListener('change',paint);for(const label of labels)label.removeEventListener('click',focusLabel);
      for(const property of ['value','selectedIndex']){
        if(original[property])Object.defineProperty(select,property,original[property]);else delete select[property];
      }
      delete select.dataset.enhanced;select.classList.remove('native-select-source');
      for(const [name,value] of [['tabindex',original.tabindex],['aria-hidden',original.ariaHidden]]){
        if(value===null)select.removeAttribute(name);else select.setAttribute(name,value);
      }
    };
    const context=()=>{invalidate(observer.takeRecords());bindContext();paint();};
    entries.set(select,{host,component,paint,observer,destroy,context,refreshFont:()=>{fontDirty=true;paint();}});
    bindContext();paint();
  };
  const scan = root => {
    if (root.closest?.('.ps-select-host,.radix-themes')) return;
    if (root.matches?.('select')) enhance(root);
    if(root.firstElementChild)root.querySelectorAll('select').forEach(enhance);
  };
  scan(document);
  new MutationObserver(records => {
    const added = new Set(); let removed = false;
    for (const record of records) {
      if(record.type==='attributes'){
        if(record.target.matches('label'))entries.forEach(entry=>entry.context());
        continue;
      }
      if(record.target.closest?.('.ps-select-host,.radix-themes'))continue;
      for (const node of record.addedNodes) if (node.nodeType === 1 && node.isConnected) added.add(node);
      if (record.removedNodes.length) removed = true;
    }
    for (const root of added) {
      let parent = root.parentElement;
      while (parent && !added.has(parent)) parent = parent.parentElement;
      if (!parent) scan(root);
    }
    if (removed) for (const [select, entry] of entries) if (!select.isConnected) {
      entry.destroy();entries.delete(select);
    }
  }).observe(document.body, { childList: true, subtree: true,attributes:true,attributeFilter:['for'] });
  const close = () => entries.forEach(entry => entry.component.close());
  document.addEventListener('studio-overlay',close);
  document.addEventListener('studio-language',()=>{close();entries.forEach(entry=>entry.context());});
  new MutationObserver(()=>entries.forEach(entry=>entry.refreshFont())).observe(document.documentElement,{attributes:true,attributeFilter:['data-theme']});
  addEventListener('resize',()=>{close();entries.forEach(entry=>entry.refreshFont());});
  // Radix Popper follows its anchor while the inspector scrolls. Closing on
  // every scroll also caught the browser's focus scroll and interrupted keys.
}
