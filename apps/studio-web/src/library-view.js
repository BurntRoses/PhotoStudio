import { endpoints } from './api.js';
import { escapeHTML } from './controls.js';
import { stagger } from './motion.js';

export const formatBytes = (n) =>
  n == null ? '—' : n >= 1024 ** 2 ? `${(n / 1024 ** 2).toFixed(1)} MB` : `${(n / 1024).toFixed(1)} KB`;

export function metadataRows(asset) {
  return [
    ['文件名', asset.name],
    ['格式', asset.type?.toUpperCase()],
    ['尺寸', asset.width && asset.height ? `${asset.width} × ${asset.height}` : null],
    ['位深', asset.source_bit_depth ? `${asset.source_bit_depth} bit` : null],
    ['文件大小', formatBytes(asset.bytes)],
    ['相机', [asset.make, asset.camera].filter(Boolean).join(' ')],
    ['镜头', asset.lens],
    ['拍摄时间', asset.datetime],
    ['感光度', asset.iso ? `ISO ${asset.iso}` : null],
    [
      '曝光',
      asset.exposure_time
        ? `${asset.exposure_time < 1 ? '1/' + Math.round(1 / asset.exposure_time) : asset.exposure_time} s`
        : null,
    ],
    ['光圈', asset.aperture ? `f/${asset.aperture}` : null],
    ['焦距', asset.focal_length ? `${asset.focal_length} mm` : null],
  ]
    .map(
      ([key, value]) =>
        `<div class="metadata-row"><dt>${key}</dt><dd title="${escapeHTML(value || '—')}">${escapeHTML(value || '—')}</dd></div>`,
    )
    .join('');
}
// Compare source markup, since the translation observer may change DOM text.
const sources = new WeakMap();
export function updateMarkup(element, markup) {
  if (sources.get(element) === markup) return false;
  element.innerHTML = markup;
  sources.set(element, markup);
  return true;
}
const textSources = new WeakMap();
export function updateText(element, value) {
  const text=String(value),previous=textSources.get(element),userContent=element.hasAttribute('data-user-content');
  if(previous?.source===text&&previous.node===element.firstChild&&previous.userContent===userContent)return;
  if(element.textContent!==text||(previous&&previous.userContent!==userContent))element.textContent=text;
  textSources.set(element,{source:text,node:element.firstChild,userContent});
}
export function updateAttribute(element, name, value) {
  const text=String(value);
  if(element.getAttribute(name)!==text)element.setAttribute(name,text);
}
const cardControls = new WeakMap();
export function updateAssetSelection(card, active) {
  let controls=cardControls.get(card);
  if(!controls){controls={input:card.querySelector('input'),button:card.querySelector('.asset-open')};cardControls.set(card,controls);}
  card.classList.toggle('selected', active);
  if(controls.input.checked!==active)controls.input.checked=active;
  updateAttribute(controls.button,'aria-pressed',active);
}

export function renderAssetGrid(root, items) {
  const existing = new Map([...root.children].map(card => [card.dataset.assetId, card]));
  for (const [index, asset] of items.entries()) {
    let card = existing.get(asset.id);
    if (!card) {
      card = document.createElement('article');
      card.className = 'asset-card';
      card.dataset.assetId = asset.id;
      card.setAttribute('role', 'listitem');
    }
    existing.delete(asset.id);
    if(updateMarkup(card, `<label class="asset-check"><input type="checkbox" aria-label="选择 ${escapeHTML(asset.name)}"></label><button class="asset-open" title="${escapeHTML(asset.name)}"><span class="asset-preview"><img src="${endpoints.assetPreview(asset.id)}" alt="" loading="lazy" decoding="async"></span><span class="asset-name">${escapeHTML(asset.name)}</span><span class="asset-meta">${escapeHTML(asset.type.toUpperCase())}<span>${formatBytes(asset.bytes)}</span></span></button>`)){
      cardControls.delete(card);
    }
    if (root.children[index] !== card)root.insertBefore(card, root.children[index] || null);
  }
  for (const card of existing.values())card.remove();
  stagger(root.children, 5, 14);
}
