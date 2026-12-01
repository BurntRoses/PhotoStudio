// Runtime components from the user's Frontend Prescription, not sample lookalikes.
import React, { useState } from 'react';
import { createRoot } from 'react-dom/client';
import { flushSync } from 'react-dom';
import * as Select from '@radix-ui/themes/components/select';
import { Theme } from '@radix-ui/themes/components/theme';
import { Card } from '@radix-ui/themes/components/card';
import * as SegmentedControl from '@radix-ui/themes/components/segmented-control';
import * as DropdownMenu from '@radix-ui/themes/components/dropdown-menu';
import * as Popover from '@radix-ui/themes/components/popover';
import '@radix-ui/themes/styles.css';
export { animate as animateUI, animateMini as animateFrames } from 'motion';

const h = React.createElement;
const themeProps = () => ({ asChild: true, accentColor: 'blue', grayColor: 'gray', radius: 'small',
  appearance: document.documentElement.dataset.theme === 'light' ? 'light' : 'dark' });
const icon = name => h('svg', { className: 'icon', 'aria-hidden': true }, h('use', { href: '#' + name }));
const newerOverlay = anchor => !!document.querySelector('[role=menu][data-state=open],[role=listbox][data-state=open],.sample-info-popover[data-state=open]') ||
  [...document.querySelectorAll('dialog[open]')].some(dialog=>!dialog.contains(anchor));

function useNavigationDismiss(setOpen) {
  React.useEffect(()=>{
    const close=()=>setOpen(false);document.addEventListener('studio-overlay',close);
    return ()=>document.removeEventListener('studio-overlay',close);
  },[setOpen]);
}
function NavigationMenu({children}) {
  const [open,setOpen]=useState(false);useNavigationDismiss(setOpen);
  return h(DropdownMenu.Root,{open,onOpenChange:setOpen},children);
}

// The actual Themes Popover owns dismissal, focus return and bounded placement.
// Attribution stays beside the sample without expanding the entire card row.
export function mountSampleInfo(container, initialModel) {
  const root = createRoot(container);
  function Content({model}) {
    const [open, setOpen] = useState(false);
    const closeRef=React.useRef(null),focusFrame=React.useRef(0);
    React.useEffect(() => {
      const close = () => setOpen(false);
      document.addEventListener('studio-overlay', close);
      return () => { document.removeEventListener('studio-overlay', close);cancelAnimationFrame(focusFrame.current); };
    }, []);
    const link = (url, label) => h('a', { href: url, target: '_blank', rel: 'noopener' }, label, icon('external'));
    return h(Theme, themeProps(), h('div', { className: 'ps-radix-theme sample-info-root' },
      h(Popover.Root, { open, onOpenChange: setOpen },
        h(Popover.Trigger, null, h('button', { type: 'button', className: 'sample-info-trigger', 'data-feedback':'glyph', 'aria-label': '查看样片信息' }, icon('info'), h('span', null, '样片信息'))),
        h(Popover.Content, { className: 'sample-info-popover', size: '2', align: 'start', sideOffset: 8,
          collisionPadding: 12, hideWhenDetached: true, 'aria-label': '样片信息',
          onOpenAutoFocus:event=>{event.preventDefault();cancelAnimationFrame(focusFrame.current);
            const button=closeRef.current;focusFrame.current=requestAnimationFrame(()=>{
              if(button?.isConnected&&button.closest('[data-state=open]'))button.focus({preventScroll:true});
            });} },
          h('header', { className: 'sample-info-heading' }, h('h3', null, '样片信息'),
            h(Popover.Close, null, h('button', { ref:closeRef,className: 'sample-info-close', 'data-feedback':'glyph', type: 'button', 'aria-label': '关闭样片信息' }, icon('close')))),
          h('p', { className: 'sample-info-title', 'data-user-content': true }, model.title),
          model.files ? h('p', {className:'sample-space'}, h('span',null,'所需空间'), h('b',null,model.required)) : null,
          h('p', {className:'sample-attribution'}, h('span',{'data-user-content':true},model.author),
            link(model.licenseUrl,model.license),link(model.source,'来源'))))));

  }
  const render = model => flushSync(() => root.render(h(Content,{model})));
  render(initialModel);
  return { render, destroy() { root.unmount(); } };
}

// The stage switcher is navigation, not another row of primary actions.
// Radix owns roving focus, dismissal, disabled items and focus return.
export function mountStageNavigation(container, onChange) {
  const root = createRoot(container);
  return {
    render(stages, value) {
      const labels={inputs:'素材准备',align:'对齐检查',crop:'裁切检查',settings:'处理参数',process:'处理进度',inspect:'候选检查',result:'处理结果'};
      const label=stage=>stage.id==='process'?stage.label:stage.id==='inputs'&&stage.label==='视角'?'拍摄视角':stage.id==='settings'&&stage.label==='调整'?'照片调整':labels[stage.id]||stage.label;
      const trigger = h(DropdownMenu.Trigger, null, h('button', {
        className: 'stage-trigger', id: 'workflow-stage-menu', type: 'button', 'aria-label': '切换处理阶段',
      }, h('span', null, label(stages.find(stage => stage.id === value))), icon('down')));
      const content = h(DropdownMenu.Content, { className: 'stage-menu', variant: 'soft', size: '2', color: 'gray', align: 'start', sideOffset: 6,
        onCloseAutoFocus:event=>{if(newerOverlay(document.getElementById('workflow-stage-menu')))event.preventDefault();},
      },
        h(DropdownMenu.Label, null, '处理阶段'),
        ...stages.map(stage => h(DropdownMenu.Item, {
          key: stage.id, disabled: !stage.available, 'data-stage': stage.id,
          'aria-current': stage.id === value ? 'step' : undefined, onSelect: () => onChange(stage.id),
        }, h('span', null, label(stage)), stage.id === value ? icon('check') : null)));
      flushSync(() => root.render(h(Theme, themeProps(),
        h('div', { className: 'ps-radix-theme stage-navigation' }, h(NavigationMenu, null, trigger, content)))));
    },
  };
}

// The catalog uses the actual Card/Slot implementation, with one interactive
// boundary per entry. PhotoStudio supplies content and the compact layout.
export function mountProcessingCatalog(container) {
  const root = createRoot(container);
  return {
    render(groups) {
      flushSync(() => root.render(h(Theme, themeProps(),
        h('div', { className: 'ps-radix-theme processing-groups' },
          groups.length ? groups.map(group => h('section', { key: group.name, className: 'processing-group' },
            h('h2', null, group.name, h('span', null, group.items.length)),
            h('div', null, ...group.items.map(item => h(Card, {
              key: item.id, asChild: true, size: '1', variant: 'ghost', className: 'processing-choice',
            }, h('button', { type: 'button', 'data-processing': item.id, title: item.description },
              icon(item.icon), h('span', { className: 'processing-choice-copy' },
                h('b', null, item.title), h('small', null, item.description)),
              h('span', { className: 'processing-choice-meta' }, `${item.min} 张起`, h('em', null, item.output)),
              icon('right')))))))
          : h('p', { className: 'soft processing-no-results', role: 'status' }, '没有匹配的处理方式')))));
    },
  };
}

// Panel switching uses Radix's original segmented control and keyboard model.
// Its filled indicator replaces underline tabs; the business panel stays native.
function mountPanelSegments(container, onChange, {items, label, attribute, className}) {
  const root = createRoot(container);
  let previous;
  return {
    render(value) {
      const key = value + document.documentElement.dataset.theme;
      if (key === previous) return;
      previous = key;
      flushSync(() => root.render(h(Theme, themeProps(),
        h(SegmentedControl.Root, {
          className: `ps-radix-theme ps-panel-segments ${className}`, size: '1', value,
          'aria-label': label, onValueChange: onChange,
        }, ...items.map(([id, label]) => h(SegmentedControl.Item, {
          key: id, value: id, [attribute]: id, className: id === value ? 'active' : undefined,
        }, label))))));
    },
  };
}

export const mountInformationSegments = (container, onChange) => mountPanelSegments(container, onChange, {
  items: [['histogram', '直方图'], ['details', '信息'], ['results', '结果']],
  label: '照片面板', attribute: 'data-info-tab', className: 'ps-information-segments',
});
export const mountJobsSegments = (container, onChange) => mountPanelSegments(container, onChange, {
  items: [['runs', '运行记录'], ['drafts', '已保存任务']],
  label: '任务中心视图', attribute: 'data-jobs-view', className: 'ps-jobs-segments',
});

// Checkbox menu from the same Radix Themes runtime; selection stays open.
export function mountFormatFilter(container, change) {
  const root=createRoot(container);
  function Filter({values}) {
    const [open,setOpen]=useState(false);
    useNavigationDismiss(setOpen);
    const groups=[['RAW',['nef','dng','arw','cr2','cr3','raf']],['图像',['jpg','jpeg','png','tif','tiff','webp']]];
    const label=values.length ? `格式 · ${values.length}` : '所有格式';
    return h(Theme,themeProps(),h('span',{className:'ps-radix-theme'},
      h(DropdownMenu.Root,{open,onOpenChange:setOpen},
        h(DropdownMenu.Trigger,null,h('button',{type:'button',className:'format-filter-trigger','aria-label':'格式筛选'},label,icon('down'))),
        h(DropdownMenu.Content,{className:'format-menu',variant:'soft',color:'gray',size:'2',align:'start',sideOffset:6,collisionPadding:8},
          h(DropdownMenu.Item,{onSelect:event=>{event.preventDefault();change([]);}},'所有格式',values.length?null:icon('check')),
          ...groups.map(([label,formats])=>h(DropdownMenu.Group,{key:label},h(DropdownMenu.Label,null,label),
            ...formats.map(format=>h(DropdownMenu.CheckboxItem,{key:format,checked:values.includes(format),
              onSelect:event=>event.preventDefault(),onCheckedChange:checked=>change(checked?[...values,format]:values.filter(v=>v!==format)),
            },format.toUpperCase()))))))));
  }
  return {render(values){flushSync(()=>root.render(h(Filter,{values})));},destroy(){root.unmount();}};
}

export function mountSelect(container, change) {
  const root = createRoot(container);
  let setOpen;
  function Component({ model }) {
    const [open, updateOpen] = useState(false);
    setOpen = updateOpen;
    let previousGroup = null, children = [];
    // Group boundaries follow the native optgroups, including duplicate labels.
    const groups = [];
    model.options.forEach((option, index) => {
      if (option.group !== previousGroup || !groups.length) {
        previousGroup = option.group;
        groups.push({ label: option.group, items: [] });
      }
      groups.at(-1).items.push(h(Select.Item, {
        key: index, value: String(index), disabled: option.disabled,
        'data-user-content': option.user || undefined,
      }, option.label));
    });
    children = groups.map((group, i) => group.label
      ? h(Select.Group, { key: i }, h(Select.Label, null, group.label), ...group.items)
      : h(React.Fragment, { key: i }, ...group.items));
    return h(Theme, { asChild: true, accentColor: 'blue', grayColor: 'gray', radius: 'small', appearance: model.theme },
      h('span', { className: 'ps-radix-theme' },
        h(Select.Root, {
          value: model.index < 0 ? '' : String(model.index), size: '2', open: open && !model.disabled,
          onOpenChange: updateOpen, disabled: model.disabled,
          onValueChange: index => change(Number(index)),
        },
        h(Select.Trigger, {
          className: 'select-trigger', 'aria-label': model.label, title: model.options[model.index]?.label,
          style: { '--select-content-width': `${model.width}px` },
          variant: 'surface', 'data-user-content': true,
        }),
        h(Select.Content, {
          className: 'select-listbox', position: 'popper', container: model.portal,
          sideOffset: 5, collisionPadding: 8, 'data-no-i18n': true,
          onCloseAutoFocus:event=>{if(newerOverlay(container.querySelector('button')))event.preventDefault();},
        }, ...children))));
  }
  return {
    render(model) { flushSync(() => root.render(h(Component, { model }))); },
    close() { setOpen?.(false); },
    destroy() { root.unmount(); },
  };
}

export function mountActionMenu(container, anchor, actions, dismiss,options={}) {
  const root=createRoot(container);
  // Bind Radix's anchor ref to the existing native button without replacing its
  // delegated handlers or introducing a second interactive/transparent trigger.
  const Trigger=React.forwardRef(function ExternalTrigger(props,ref){
    React.useImperativeHandle(ref,()=>anchor,[anchor]);return null;
  });
  let restoreFocus=true;
  const content=h(DropdownMenu.Content,{
    className:`${options.className||'task-context'} ps-action-menu`,variant:'soft',color:'gray',size:'2',
    container:container.parentElement,align:options.align||'start',sideOffset:6,collisionPadding:8,
    onCloseAutoFocus:event=>{event.preventDefault();if(restoreFocus&&anchor.isConnected)anchor.focus({preventScroll:true});},
  },...actions.map(([label,action,meta={}],index)=>h(DropdownMenu.Item,{
    key:index,'data-id':meta.id,'aria-current':meta.checked?'page':undefined,
    onSelect:()=>{restoreFocus=false;anchor.focus({preventScroll:true});dismiss(false);action();},
  },h('span',{'data-user-content':meta.user||undefined},label),meta.checked?icon('check'):null)));
  flushSync(()=>root.render(h(Theme,themeProps(),h('div',{className:'ps-radix-theme'},
    h(DropdownMenu.Root,{defaultOpen:true,modal:false,onOpenChange:open=>{if(!open)dismiss();}},
      h(DropdownMenu.Trigger,{asChild:true},h(Trigger)),content)))));
  return {destroy(focus=true){restoreFocus=focus;root.unmount();}};
}
