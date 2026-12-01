import { endpoints } from './api.js';
import { icon } from './controls.js';
import { enter } from './motion.js';
import { sequenceMatches } from './task-state.js';

export function sequenceEntries(task) {
  const entries = [];
  for (const [index, item] of task.items.entries())
    if (sequenceMatches(item, task.sequenceFilter || 'all', task.sequenceQuery || '')) entries.push({ item, index });
  return entries;
}
const text = (element, value) => { if (element.textContent !== value) element.textContent = value; };
// Compare source values, since the translation observer may change DOM labels.
const rendered = new WeakMap();

export function renderSequenceStrip(strip, entries, selected, selection, itemCount) {
  const existing = new Map([...strip.querySelectorAll('[data-item]')].map(el => [el.dataset.item, el]));
  strip.querySelector('.filmstrip-empty')?.remove();
  let position = 0;
  for (const { item, index } of entries) {
    let el = existing.get(item.id);
    const fresh = !el;
    if (fresh) {
      el = document.createElement('div'); el.dataset.item = item.id;
      el.innerHTML = '<input class="thumb-check" type="checkbox"><button class="thumb-body"><img draggable="false" loading="lazy" decoding="async" alt=""><span class="thumb-name"></span><span class="thumb-index"></span></button><button class="thumb-flag" data-thumb-flag title="P 选用 · X 拒绝 · U 清除"></button><span class="thumb-rating"></span><span class="thumb-tags"></span>';
    }
    existing.delete(item.id);
    const state = JSON.stringify([index, item.assetId, item.name, item.included !== false,
      selected === index, selection.has(item.id), item.flag, item.rating, item.tags]);
    if (rendered.get(el) !== state) {
      el.dataset.index = index;
      const image = el.querySelector('img'), source = endpoints.assetPreview(item.assetId);
      if (image.getAttribute('src') !== source) image.src = source;
      el.className = `thumb ${selected === index ? 'active' : ''} ${item.included === false ? 'excluded' : ''} ${selection.has(item.id) ? 'multi-selected' : ''}`;
      const check = el.querySelector('input'); check.checked = selection.has(item.id); check.setAttribute('aria-label', `选择 ${item.name}`);
      const body = el.querySelector('.thumb-body'); body.title = item.name + (item.included === false ? ' · 已排除' : ''); body.setAttribute('aria-label', `查看 ${item.name}`);body.setAttribute('aria-pressed',String(selected===index));
      text(el.querySelector('.thumb-name'), item.name);
      text(el.querySelector('.thumb-index'), `${String(index + 1).padStart(2, '0')}${item.included === false ? ' · 排除' : ''}`);
      const flag = el.querySelector('.thumb-flag');
      flag.className = `thumb-flag ${item.flag === 'pick' ? 'picked' : item.flag === 'reject' ? 'rejected' : ''}`;
      const flagIcon = item.flag === 'reject' ? 'close' : 'flag';
      if (flag.dataset.icon !== flagIcon) { flag.innerHTML = icon(flagIcon); flag.dataset.icon = flagIcon; }
      flag.setAttribute('aria-label', `标记 ${item.name}`);
      const rating = el.querySelector('.thumb-rating'); text(rating, '★'.repeat(item.rating || 0)); rating.title = `${item.rating || 0} 星`;
      const tags = el.querySelector('.thumb-tags'); text(tags, (item.tags || []).join(' · ')); tags.title = (item.tags || []).join(', '); tags.hidden = !item.tags?.length;
      rendered.set(el, state);
    }
    if (strip.children[position] !== el) strip.insertBefore(el, strip.children[position] || null);
    position++;
    if (fresh) enter(el, 4);
  }
  for (const el of existing.values()) el.remove();
  if (!entries.length) {
    const empty = document.createElement('span'); empty.className = 'filmstrip-empty';
    empty.textContent = itemCount ? '没有符合条件的照片' : '导入或从素材库添加照片'; strip.append(empty);
  }
}
