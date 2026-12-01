import { parameterBar } from './parameter-bar.js';
import { show, hide } from './motion.js';
import {floatingOwner} from './floating.js';
export const $ = (id) => document.getElementById(id);
export const escapeHTML = (s) =>
  String(s ?? '').replace(
    /[&<>"']/g,
    (ch) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[ch],
  );
export const icon = (name) =>
  `<svg class="icon" aria-hidden="true"><use href="#${name}"></use></svg>`;
export function toast(message, action, label = '打开') {
  const el = $('toast');
  floatingOwner(document.activeElement).append(el);
  el.replaceChildren();
  const text = document.createElement('span');
  text.textContent = message;
  el.append(text);
  if (action) {
    const b = document.createElement('button');
    b.textContent = label;
    b.onclick = () => {
      hide(el);
      action();
    };
    el.append(b);
  }
  const close = document.createElement('button');
  close.textContent = '×';
  close.setAttribute('aria-label', '关闭通知');
  close.onclick = () => hide(el);
  el.append(close);
  show(el, 3);
  clearTimeout(el._timer);
  const pause=()=>clearTimeout(el._timer),resume=()=>{pause();el._timer=setTimeout(()=>hide(el),action?10000:5000);};
  el.onpointerenter=pause;el.onpointerleave=()=>{if(!el.contains(document.activeElement))resume();};
  el.onfocusin=pause;el.onfocusout=event=>{if(!el.contains(event.relatedTarget))resume();};
  resume();
}
export function askName(title, initial = '') {
  return new Promise((resolve) => {
    const dialog = $('name-dialog');
    dialog.returnValue='';
    $('name-title').textContent = title;
    $('name-value').value = initial;
    dialog.onclose = () =>
      resolve(dialog.returnValue === 'save' ? $('name-value').value.trim() : null);
    dialog.showModal();
    $('name-value').focus();
    $('name-value').select();
  });
}
export function helpButton(text) {
  const b = document.createElement('button');
  b.type = 'button';
  b.className = 'help-button';
  b.dataset.feedback = 'glyph';
  b.textContent = '?';
  b.dataset.help = text;
  b.setAttribute('aria-label', '查看说明');
  return b;
}
export function parameterControls(container, schema, values, onChange) {
  container.replaceChildren();
  for (const spec of schema) {
    const field = document.createElement('div');
    field.className = 'parameter-field';
    field.dataset.field = spec.key;
    const row = document.createElement('div');
    row.className = 'field';
    const label = document.createElement('label');
    label.textContent = spec.label;
    label.htmlFor = `param-${spec.key}`;
    const help = helpButton(
      `${spec.help}${spec.type === 'number' ? ` 范围 ${spec.min}–${spec.max}，推荐 ${spec.default}。` : ''}`,
    );
    const title = document.createElement('span');
    title.append(label, help);
    row.append(title);
    if (spec.type === 'number') {
      const bar = parameterBar(spec, values[spec.key] ?? spec.default, (value, event) => {
        if(event.phase !== 'begin') values[spec.key] = value;
        dependencies(container, schema, values);
        onChange({...event,key:spec.key});
      });
      bar.input.id = `param-${spec.key}`;
      row.append(bar.root.firstChild);bar.root.prepend(row);
      field.append(bar.root);
    } else {
      const input = document.createElement('select');
      input.id = `param-${spec.key}`; input.dataset.param = spec.key;
      input.setAttribute('aria-label', spec.label);
      for (const choice of spec.choices) {
        const option = document.createElement('option');option.value=choice.value;option.textContent=choice.label;input.append(option);
      }
      input.value=values[spec.key] ?? spec.default;
      input.onchange=()=>{onChange({phase:'begin',key:spec.key});const before=values[spec.key];values[spec.key]=input.value;dependencies(container,schema,values);onChange({phase:'commit',key:spec.key,before});};
      row.append(input);field.append(row);
    }
    container.append(field);
  }
  if (!schema.length)
    container.replaceChildren();
  dependencies(container, schema, values);
}
export function dependencies(container, schema, values) {
  const hidden = [];
  for (const spec of schema) {
    if (!spec.depends_on) continue;
    const d = spec.depends_on,
      field = container.querySelector(`[data-field="${spec.key}"]`),
      unavailable = d.values ? !d.values.includes(values[d.key]) : values[d.key] !== d.value;
    field.classList.toggle('hidden', unavailable);
    field.title = d.reason;
    if (unavailable) hidden.push(spec);
  }
  let summary = container.querySelector('.dependent-options');
  if (!hidden.length) {
    summary?.remove();
    return;
  }
  if (!summary) {
    summary = document.createElement('details');
    summary.className = 'dependent-options';
    container.append(summary);
  }
  summary.innerHTML =
    `<summary>${hidden.length} 项随设置启用</summary>` +
    hidden
      .map((s) => `<p><b>${escapeHTML(s.label)}</b><br>${escapeHTML(s.depends_on.reason)}</p>`)
      .join('');
}
