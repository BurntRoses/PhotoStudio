import { $ } from './controls.js';
import { ImageHistogram } from './histogram.js';
import { imageReveal } from './motion.js';

// Own canvas measurements, image-load feedback and histogram sampling.
export function createCanvasView({ current, commit, curvePaint }) {
  const imageHistogram = new ImageHistogram();
  let previewTimer, histogramFrame, mode='original';
  function refreshLoading() {
    clearTimeout(previewTimer);
    const image=mode==='adjusted'&&$('edit-image').hasAttribute('src')?$('edit-image'):displayImage();
    if(mode!=='media'&&image.hasAttribute('src')&&!image.complete&&!image.naturalWidth){
      previewTimer=setTimeout(()=>{
        if(!image.complete)$('preview-loading').classList.remove('hidden');
      },180);
    }else $('preview-loading').classList.add('hidden');
  }
  function setMode(value){
    if(mode===value)return;
    mode=value;
    refreshLoading();
  }
  function setSrc(el, url) {
    if((el.getAttribute('src')||'')===(url||''))return;
    if(url)el.src=url;
    else el.removeAttribute('src');
    if(el.tagName==='IMG')refreshLoading();
  }
  function applyCompare() {
    const t=current();if(!t)return;const value=Math.max(0,Math.min(100,Number(t.compare??50)));t.compare=value;
    const horizontal=t.compareDirection==='horizontal',swap=!!t.compareSwapped;
    $('image-stage').classList.toggle('horizontal-compare',horizontal);
    $('overlay').style.clipPath=mode==='compare'?(horizontal?`inset(${swap?0:value}% 0 ${swap?100-value:0}% 0)`:`inset(0 ${swap?100-value:0}% 0 ${swap?0:value}%)`):'none';
    $('compare-line').style.left=horizontal?'0':`${value}%`;$('compare-line').style.top=horizontal?`${value}%`:'0';
    const line=$('compare-line');line.setAttribute('aria-valuenow',String(Math.round(value)));line.setAttribute('aria-orientation',horizontal?'vertical':'horizontal');
    $('compare-labels').classList.toggle('swapped',swap);$('compare-labels').classList.toggle('horizontal',horizontal);
  }
  function displayImage() {
    return $(mode==='result'||mode==='compare'&&!$('result-image').classList.contains('hidden')?'result-image':'base-image');
  }
  function checkComparison() {
    const stage=$('image-stage');
    if(mode!=='compare'){stage.removeAttribute('data-comparison');return;}
    const before=$('base-image'),after=$('result-image').classList.contains('hidden')?$('edit-image'):$('result-image');
    if(!before.naturalWidth||!after.naturalWidth){stage.dataset.comparison='loading';return;}
    const mismatch=Math.abs(before.naturalWidth*after.naturalHeight-after.naturalWidth*before.naturalHeight)>
      Math.max(before.naturalWidth,before.naturalHeight,after.naturalWidth,after.naturalHeight)*2;
    stage.dataset.comparison=mismatch?'unmatched':'ready';
    if(mismatch)$('canvas-note').textContent='画幅不同，请分别查看原图和结果';
  }
  function updateViewport() {
    const t = current();
    if (!t) return;
    checkComparison();
    const image = displayImage(),
      rect = $('viewer').getBoundingClientRect();
    if (!image.naturalWidth || !rect.width || !rect.height) return;
    const fit = Math.min(rect.width / image.naturalWidth, rect.height / image.naturalHeight, 1),
      scale = t.zoom === 'fit' ? fit : t.zoom;
    const width = image.naturalWidth * scale,
      height = image.naturalHeight * scale,
      x = Math.max(
        -Math.max(0, (width - rect.width) / 2),
        Math.min(Math.max(0, (width - rect.width) / 2), t.pan.x),
      ),
      y = Math.max(
        -Math.max(0, (height - rect.height) / 2),
        Math.min(Math.max(0, (height - rect.height) / 2), t.pan.y),
      );
    t.pan = { x, y };
    Object.assign($('image-stage').style, {
      width: `${width}px`,
      height: `${height}px`,
      transform: `translate(${x}px,${y}px)`,
    });
    $('zoom-label').textContent = `${t.zoom === 'fit' ? '适应 · ' : ''}${Math.round(scale * 100)}%`;
    $('zoom-fit').setAttribute('aria-pressed',String(t.zoom==='fit'));
    $('zoom-actual').setAttribute('aria-pressed',String(t.zoom===1));
    $('zoom-fit').classList.toggle('active', t.zoom === 'fit');
  }
  function zoom(value) {
    const t = current();
    if (!t || !displayImage().naturalWidth) return;
    t.zoom = value;
    t.pan = { x: 0, y: 0 };
    updateViewport();
    commit();
  }
  function stepZoom(direction) {
    const t = current();
    if (!t) return;
    const image = displayImage(),
      rect = $('viewer').getBoundingClientRect(),
      scale =
        t.zoom === 'fit'
          ? Math.min(rect.width / image.naturalWidth, rect.height / image.naturalHeight, 1)
          : t.zoom;
    zoom(Math.max(0.1, Math.min(4, scale * (direction > 0 ? 1.25 : 0.8))));
  }
  function scheduleHistogram() {
    cancelAnimationFrame(histogramFrame);
    histogramFrame = requestAnimationFrame(drawHistogram);
  }
  function drawHistogram() {
    const t = current(),
      edited = mode==='adjusted'&&$('edit-image').naturalWidth,
      image = edited?$('edit-image'):displayImage(),
      canvas = $('histogram'),
      ctx = canvas.getContext('2d');
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    if (
      !t ||
      !image.complete ||
      !image.naturalWidth ||
      mode==='media'
    ) {
      curvePaint();
      return;
    }
    const {bins,count,shadows,highlights}=imageHistogram.read(image);
    const channel=t.histogramChannel||'rgb',channels=channel==='rgb'?[0,1,2]:[{red:0,green:1,blue:2,luminance:3}[channel]??3];
    let max = 1;
    for (const c of channels) for (const value of bins[c]) if (value > max) max = value;
    ctx.strokeStyle=getComputedStyle(canvas).getPropertyValue('--line');ctx.lineWidth=1;
    for(let i=1;i<4;i++){ctx.beginPath();ctx.moveTo(canvas.width*i/4,0);ctx.lineTo(canvas.width*i/4,canvas.height);ctx.stroke();}
    ctx.globalCompositeOperation =
      document.documentElement.dataset.theme === 'light' ? 'multiply' : 'screen';
    channels.forEach(c => {
      const color=['#d97575','#78aa83','#7e9dca','#b5b5b5'][c];
      ctx.beginPath();
      ctx.moveTo(0, canvas.height);
      for (let x = 0; x < 256; x++)
        ctx.lineTo(
          (x * canvas.width) / 255,
          canvas.height - Math.min(1, Math.sqrt(bins[c][x] / max)) * (canvas.height - 5),
        );
      ctx.lineTo(canvas.width, canvas.height);
      ctx.closePath();
      ctx.fillStyle = color;
      ctx.globalAlpha = 0.5;
      ctx.fill();
    });
    ctx.globalAlpha = 1;
    ctx.globalCompositeOperation = 'source-over';
    $('histogram-caption').textContent = image.id==='result-image'?'结果':edited?'当前调整':'原图';
    $('histogram-channels').querySelectorAll('button').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.channel===channel)));
    $('histogram-clipping').textContent=`阴影 ${count?(shadows/count*100).toFixed(1):0}% · 高光 ${count?(highlights/count*100).toFixed(1):0}%`;
    curvePaint();
  }
  function release() {
    clearTimeout(previewTimer);
    cancelAnimationFrame(histogramFrame);
  }
  function setup() {
    for (const id of ['base-image', 'result-image', 'edit-image']) {
      $(id).onload = () => {
        imageHistogram.invalidate($(id));
        imageReveal($(id));
        refreshLoading();
        updateViewport();
        scheduleHistogram();
      };
      $(id).onerror = () => {
        $(id).classList.remove('image-loading');
        refreshLoading();
        if ($(id).getAttribute('src')&&!$(id).classList.contains('hidden')&&
          (displayImage()===$(id)||mode==='compare'||mode==='adjusted'))
          $('canvas-note').textContent = '预览暂不可用，可重新选择素材或检查文件';
      };
    }
  }
  return { setSrc, setMode, applyCompare, updateViewport, zoom, stepZoom, scheduleHistogram, release, setup };
}
