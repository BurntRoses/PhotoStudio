'use strict';

const byId = id => document.getElementById(id);
const fileInput = byId('file');
const stage = byId('stage');
const picture = byId('picture');
const original = byId('original');
const edited = byId('edited');
const split = byId('split');
const controls = byId('controls');
const save = byId('save');
const format = byId('format');
const sliders = [...controls.querySelectorAll('input')];
const outputs = [...controls.querySelectorAll('output')];
const tools = [...document.querySelectorAll('[data-tool]')];
const views = [...document.querySelectorAll('[data-view][aria-pressed]')];
const filmstrip = byId('filmstrip');
const process = byId('process');
const confirm = byId('confirm');
const originalContext = original.getContext('2d', { willReadFrequently: true });
const editedContext = edited.getContext('2d');
const modes = {
  develop: { title: '照片调整' },
  average: { title: '平均堆栈', detail: '平均多张照片以降低噪点。' },
  max: { title: '星轨合成', detail: '保留各张照片中的最亮像素。' },
};
const supported = ['image/jpeg', 'image/png', 'image/webp'];
const limit = 16;
const clamp = value => Math.max(0, Math.min(1, value));
const settings = () => sliders.map(input => Number(input.value));
const yieldFrame = () => new Promise(resolve => setTimeout(resolve, 0));
const scale = 8192;
const linear = Float32Array.from({ length: 256 }, (_, channel) => {
  const value = channel / 255;
  return value <= .04045 ? value / 12.92 : ((value + .055) / 1.055) ** 2.4;
});
const encoded = Uint8ClampedArray.from({ length: scale + 1 }, (_, index) => {
  const value = index / scale;
  return 255 * (value <= .0031308 ? 12.92 * value : 1.055 * value ** (1 / 2.4) - .055);
});
const byte = value => encoded[Math.round(clamp(value) * scale)];

let photos = [], selected = null, mode = 'develop', view = 'original';
let preview = null, merged = null, confirmed = false, busy = false, previewFrame = 0, dragging = null;
const mergeResults = new Map();
let leavingGuard = false;
const warnBeforeLeaving = event => { event.preventDefault(); event.returnValue = ''; };

function adjust(pixels, values) {
  if (!values.some(Boolean)) return;
  const [exposure, highlights, shadows, contrast, saturation] = values;
  const gain = 2 ** exposure, slope = 2 ** (contrast / 100), chroma = 1 + saturation / 100;
  for (let offset = 0; offset < pixels.length; offset += 4) {
    const red = linear[pixels[offset]] * gain;
    const green = linear[pixels[offset + 1]] * gain;
    const blue = linear[pixels[offset + 2]] * gain;
    const luminance = red * .2126 + green * .7152 + blue * .0722;
    const level = clamp(luminance);
    const tone = (level - .18) * (slope - 1) +
      .45 * (shadows / 100 * (1 - level) ** 3 + highlights / 100 * level ** 3);
    pixels[offset] = byte(luminance + (red - luminance) * chroma + tone);
    pixels[offset + 1] = byte(luminance + (green - luminance) * chroma + tone);
    pixels[offset + 2] = byte(luminance + (blue - luminance) * chroma + tone);
  }
}

function mergeBlock(context, images, width, height, top, scaledHeight) {
  const average = mode === 'average';
  const sums = new Float32Array(width * height * 4);
  for (const image of images) {
    context.clearRect(0, 0, width, height);
    context.drawImage(image, 0, -top, width, scaledHeight);
    const { data } = context.getImageData(0, 0, width, height);
    for (let offset = 0; offset < data.length; offset += 4) {
      const alpha = data[offset + 3] / 255;
      sums[offset + 3] = average ? sums[offset + 3] + alpha : Math.max(sums[offset + 3], alpha);
      for (let channel = offset; channel < offset + 3; channel++) {
        const value = linear[data[channel]] * alpha;
        sums[channel] = average ? sums[channel] + value : Math.max(sums[channel], value);
      }
    }
  }
  const result = context.createImageData(width, height);
  for (let offset = 0; offset < sums.length; offset += 4) {
    const alpha = sums[offset + 3];
    if (!alpha) continue;
    result.data[offset + 3] = 255 * alpha / (average ? images.length : 1);
    for (let channel = offset; channel < offset + 3; channel++) result.data[channel] = byte(sums[channel] / alpha);
  }
  return result;
}

function notice(message = '', error = false) {
  const status = byId('status');
  status.textContent = message;
  status.toggleAttribute('data-error', error);
}

function mergeIssue() {
  if (photos.length < 2) return '至少导入两张照片。';
  const { width, height } = photos[0];
  if (photos.some(photo => photo.width !== width || photo.height !== height)) return '照片的尺寸不一致。请移出不同尺寸的照片。';
  if (width * height * photos.length > 96_000_000) return '这组照片过大。请减少张数或缩小尺寸。';
  return '';
}

function sync() {
  if(leavingGuard!==Boolean(photos.length)){
    leavingGuard=Boolean(photos.length);
    if(leavingGuard)addEventListener('beforeunload',warnBeforeLeaving);
    else removeEventListener('beforeunload',warnBeforeLeaving);
  }
  const develop = mode === 'develop';
  const result = !!selected && (develop || !!merged);
  const ready = !!selected && (develop || confirmed);
  const phase = !selected ? 'import' : ready && !develop ? 'export' : 'process';
  save.disabled = format.disabled = busy || !ready;
  controls.hidden = !develop;
  controls.disabled = busy || !selected;
  byId('reset').hidden = !develop;
  byId('reset').disabled = controls.disabled;
  byId('tool-title').textContent = modes[mode].title;
  byId('merge').hidden = develop;
  const issue = develop ? '' : mergeIssue();
  byId('merge-rule').textContent = develop ? '' : confirmed ? '合成已确认。导出为原尺寸照片。' :
    merged ? '拖动分界线检查合成，再确认结果。' : issue || `${modes[mode].detail} 使用同尺寸、已对齐的照片。`;
  process.hidden = !!merged;
  process.disabled = busy || !!issue;
  confirm.hidden = !merged || confirmed;
  confirm.disabled = busy;
  byId('import').disabled = byId('empty-import').disabled = fileInput.disabled = busy;
  byId('remove').disabled = busy || !selected;
  tools.forEach(button => {
    button.disabled = busy;
    button.setAttribute('aria-pressed', String(button.dataset.tool === mode));
  });
  views.forEach(button => {
    button.disabled = !selected || (button.dataset.view !== 'original' && !result);
    button.setAttribute('aria-pressed', String(button.dataset.view === view));
  });
  for (const step of document.querySelectorAll('[data-phase]')) {
    if (step.dataset.phase === phase) step.setAttribute('aria-current', 'step');
    else step.removeAttribute('aria-current');
  }
  for (const button of filmstrip.children) {
    button.disabled = busy;
    if (photos[Number(button.dataset.index)] === selected) button.setAttribute('aria-current', 'true');
    else button.removeAttribute('aria-current');
  }
  byId('asset-count').textContent = photos.length;
  byId('empty').hidden = !!selected;
  picture.hidden = !selected;
  picture.dataset.view = view;
  byId('compare').hidden = !result || view !== 'compare';
  const dimensions = byId('dimensions');
  dimensions.textContent = selected ? `${selected.file.name} · ${selected.width} × ${selected.height}` : '';
  dimensions.title = dimensions.textContent;
}

function syncSplit() {
  picture.style.setProperty('--split', `${split.value}%`);
  picture.toggleAttribute('data-edge', split.value === '0' || split.value === '100');
}

function render() {
  cancelAnimationFrame(previewFrame);
  if (!selected || mode !== 'develop' || !preview) return;
  const values = settings();
  selected.values = values;
  outputs.forEach((output, index) => { output.value = index ? values[index] : `${values[index].toFixed(2)} EV`; });
  previewFrame = requestAnimationFrame(() => {
    const frame = new ImageData(new Uint8ClampedArray(preview.data), preview.width, preview.height);
    adjust(frame.data, values);
    editedContext.putImageData(frame, 0, 0);
  });
}

function invalidate() {
  mergeResults.clear();
  merged = null;
  confirmed = false;
  view = mode === 'develop' ? 'compare' : 'original';
}

async function selectPhoto(photo) {
  cancelAnimationFrame(previewFrame);
  preview = null;
  selected = photo;
  if (!photo) { sync(); return; }
  const { width, height, url, values } = photo;
  const image = new Image();
  image.src = url;
  await image.decode();
  const ratio = Math.min(1, 1400 / Math.max(width, height));
  original.width = edited.width = Math.max(1, Math.round(width * ratio));
  original.height = edited.height = Math.max(1, Math.round(height * ratio));
  originalContext.drawImage(image, 0, 0, original.width, original.height);
  preview = originalContext.getImageData(0, 0, original.width, original.height);
  picture.style.setProperty('--ratio', original.width / original.height);
  picture.style.setProperty('--preview-width', `${original.width}px`);
  sliders.forEach((input, index) => { input.value = values[index]; });
  if (merged&&mode!=='develop') editedContext.putImageData(merged, 0, 0);
  else render();
  sync();
}

function renderFilmstrip() {
  filmstrip.replaceChildren(...photos.map((photo, index) => {
    const button = document.createElement('button');
    const thumbnail = new Image();
    const number = document.createElement('span');
    button.type = 'button';
    button.dataset.index = index;
    button.title = photo.file.name;
    button.setAttribute('aria-label', `${index + 1} · ${photo.file.name}`);
    thumbnail.alt = '';
    thumbnail.src = photo.thumbnail;
    number.textContent = index + 1;
    button.append(thumbnail, number);
    return button;
  }));
}

async function openPhotos(files) {
  if (busy || !files.length) return;
  if (photos.length >= limit) { notice(`最多导入 ${limit} 张照片。`, true); return; }
  busy = true;
  sync();
  notice('正在读取照片…');
  const thumbnail = document.createElement('canvas');
  const context = thumbnail.getContext('2d');
  let rejected = 0;
  const added = [];
  try {
    for (const file of files.slice(0, limit - photos.length)) {
      if (!supported.includes(file.type) && (file.type || !/\.(jpe?g|png|webp)$/i.test(file.name))) { rejected++; continue; }
      const url = URL.createObjectURL(file);
      try {
        const image = new Image();
        image.src = url;
        await image.decode();
        const width = image.naturalWidth, height = image.naturalHeight;
        if (!width || !height || width * height > 24_000_000 || Math.max(width, height) > 8192) throw new Error();
        const ratio = Math.min(1, 150 / Math.max(width, height));
        thumbnail.width = Math.max(1, Math.round(width * ratio));
        thumbnail.height = Math.max(1, Math.round(height * ratio));
        context.drawImage(image, 0, 0, thumbnail.width, thumbnail.height);
        added.push({ file, width, height, url, values: sliders.map(() => 0), thumbnail: thumbnail.toDataURL('image/png') });
      } catch {
        URL.revokeObjectURL(url);
        rejected++;
      }
    }
    if (added.length) {
      invalidate();
      photos = photos.concat(added);
      renderFilmstrip();
      const photo = selected || added[0];
      if (!selected) format.value = photo.file.type === 'image/png' ? 'image/png' : 'image/jpeg';
      await selectPhoto(photo);
    }
    const omitted = files.length - added.length - rejected;
    notice([
      added.length ? `已导入 ${added.length} 张。` : '',
      rejected ? `${rejected} 张未读取。支持 JPEG、PNG、WebP，最多 2400 万像素、单边 8192 像素。` : '',
      omitted ? `超过 ${limit} 张上限，未导入 ${omitted} 张。` : '',
    ].filter(Boolean).join(' '), Boolean(omitted || rejected));
  } catch {
    notice('无法创建照片预览。请尝试较小的照片。', true);
  } finally {
    busy = false;
    sync();
  }
}

async function mergeInto(canvas, width, height) {
  const images = await Promise.all(photos.map(async photo => {
    const image = new Image();
    image.src = photo.url;
    await image.decode();
    return image;
  }));
  const scratch = document.createElement('canvas');
  const context = scratch.getContext('2d', { willReadFrequently: true });
  const target = canvas.getContext('2d', { willReadFrequently: true });
  const rows = Math.max(1, Math.trunc(160_000 / width));
  canvas.width = scratch.width = width;
  canvas.height = height;
  for (let top = 0; top < height; top += rows) {
    scratch.height = Math.min(rows, height - top);
    target.putImageData(mergeBlock(context, images, width, scratch.height, top, height), 0, top);
    await yieldFrame();
  }
}

async function generatePreview() {
  if (busy || mode === 'develop' || mergeIssue()) return;
  busy = true;
  sync();
  notice('正在合成预览…');
  const canvas = document.createElement('canvas');
  try {
    await mergeInto(canvas, original.width, original.height);
    merged = canvas.getContext('2d').getImageData(0, 0, canvas.width, canvas.height);
    mergeResults.set(mode,{preview:merged,confirmed:false});
    editedContext.putImageData(merged, 0, 0);
    view = 'compare';
    notice('预览已生成。检查对比，再确认结果。');
  } catch {
    notice('无法生成预览。请尝试减少照片数量。', true);
  } finally {
    busy = false;
    sync();
  }
}

async function exportPhoto() {
  if (save.disabled) return;
  busy = true;
  sync();
  notice('正在导出原尺寸照片…');
  const canvas = document.createElement('canvas');
  try {
    const { width, height, url, file } = selected;
    const context = canvas.getContext('2d', { willReadFrequently: true });
    if (mode === 'develop') {
      const values = settings();
      const image = new Image();
      image.src = url;
      await image.decode();
      canvas.width = width;
      canvas.height = height;
      context.drawImage(image, 0, 0);
      if (values.some(Boolean)) {
        for (let top = 0; top < height; top += 128) {
          const block = context.getImageData(0, top, width, Math.min(128, height - top));
          adjust(block.data, values);
          context.putImageData(block, 0, top);
          await yieldFrame();
        }
      }
    } else {
      await mergeInto(canvas, width, height);
    }
    const mime = format.value;
    if (mime === 'image/jpeg') {
      context.globalCompositeOperation = 'destination-over';
      context.fillStyle = '#fff';
      context.fillRect(0, 0, width, height);
    }
    const blob = await new Promise(resolve => canvas.toBlob(resolve, mime, .94));
    if (blob?.type !== mime) throw new Error();
    const link = document.createElement('a');
    const download = URL.createObjectURL(blob);
    link.href = download;
    const name = mode === 'develop' ? file.name.replace(/\.[^.]+$/, '') : modes[mode].title;
    link.download = `${name || 'Photo'}-PhotoStudio.${mime === 'image/png' ? 'png' : 'jpg'}`;
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(download), 60_000);
    notice(`已导出 ${width} × ${height} 照片。`);
  } catch {
    notice('导出失败。请尝试较小的照片或切换导出格式。', true);
  } finally {
    canvas.width = canvas.height = 1;
    busy = false;
    sync();
  }
}

async function changePhoto(photo) {
  busy = true;
  sync();
  try { await selectPhoto(photo); }
  catch { notice('无法创建照片预览。', true); }
  finally { busy = false; sync(); }
}

for (const id of ['import', 'empty-import']) byId(id).addEventListener('click', () => fileInput.click());
fileInput.addEventListener('change', () => { openPhotos([...fileInput.files]); fileInput.value = ''; });
stage.addEventListener('dragover', event => {
  event.preventDefault();
  event.dataTransfer.dropEffect = busy ? 'none' : 'copy';
  if (!busy) stage.setAttribute('data-drop', '');
});
stage.addEventListener('dragleave', event => { if (!stage.contains(event.relatedTarget)) stage.removeAttribute('data-drop'); });
stage.addEventListener('drop', event => {
  event.preventDefault();
  stage.removeAttribute('data-drop');
  openPhotos([...event.dataTransfer.files]);
});
filmstrip.addEventListener('click', event => {
  const button = event.target.closest('[data-index]');
  const photo = photos[Number(button?.dataset.index)];
  if (!busy && photo && photo !== selected) changePhoto(photo);
});
byId('remove').addEventListener('click', () => {
  if (busy || !selected) return;
  const index = photos.indexOf(selected);
  URL.revokeObjectURL(selected.url);
  photos.splice(index, 1);
  invalidate();
  renderFilmstrip();
  changePhoto(photos[Math.min(index, photos.length - 1)] || null);
});
tools.forEach(button => button.addEventListener('click', () => {
  if (mode === button.dataset.tool) return;
  mode = button.dataset.tool;
  const cached=mergeResults.get(mode);
  merged=cached?.preview||null;confirmed=!!cached?.confirmed;
  view=confirmed?'result':merged||mode==='develop'?'compare':'original';
  if(merged)editedContext.putImageData(merged,0,0);
  notice();
  render();
  sync();
}));
views.forEach(button => button.addEventListener('click', () => { view = button.dataset.view; sync(); }));
controls.addEventListener('input', render);
split.addEventListener('input', syncSplit);
byId('reset').addEventListener('click', () => { sliders.forEach(input => { input.value = 0; }); render(); });
process.addEventListener('click', generatePreview);
confirm.addEventListener('click', () => {
  confirmed=true;mergeResults.set(mode,{preview:merged,confirmed:true});
  view='result';sync();save.focus();notice('已确认，可以导出。');
});
save.addEventListener('click', exportPhoto);

function moveSplit(event) {
  const bounds = picture.getBoundingClientRect();
  split.value = Math.round(clamp((event.clientX - bounds.left) / bounds.width) * 100);
  syncSplit();
}
picture.addEventListener('pointerdown', event => {
  if (view !== 'compare' || event.button !== 0 || !event.isPrimary) return;
  dragging = event.pointerId;
  picture.setPointerCapture(dragging);
  moveSplit(event);
});
picture.addEventListener('pointermove', event => { if (event.pointerId === dragging) moveSplit(event); });
picture.addEventListener('lostpointercapture', () => { dragging = null; });
sync();
