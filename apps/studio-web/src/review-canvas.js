import {$} from './controls.js';

// Observations use frozen engine images. Replay blends actual before/after outputs.
export class ReviewCanvas {
  constructor(){
    this.root=$('review-canvas');this.image=$('review-image');this.box=$('review-crop');this.before=$('review-before');
    $('review-replay').onclick=()=>this.replay();$('review-fit').onclick=()=>this.root.classList.remove('actual-size');$('review-actual').onclick=()=>this.root.classList.toggle('actual-size');
    $('review-position').oninput=e=>{this.stop();this.before.style.opacity=String(1-Number(e.target.value)/100);};
    this.image.onload=()=>this.paint();new ResizeObserver(()=>this.paint()).observe($('review-image-wrap'));
    let start=null;
    const point=e=>{const r=this.image.getBoundingClientRect(),size=this.data.size||[this.image.naturalWidth,this.image.naturalHeight];return [Math.round(Math.max(0,Math.min(size[0],(e.clientX-r.left)/r.width*size[0]))),Math.round(Math.max(0,Math.min(size[1],(e.clientY-r.top)/r.height*size[1])))];};
    this.image.onpointerdown=e=>{if(!this.data?.crop||!this.image.naturalWidth)return;e.preventDefault();start=point(e);this.rect=[...start,0,0];this.image.setPointerCapture(e.pointerId);};
    this.image.onpointermove=e=>{if(!start)return;const p=point(e);this.rect=[Math.min(start[0],p[0]),Math.min(start[1],p[1]),Math.abs(start[0]-p[0]),Math.abs(start[1]-p[1])];this.paint();};
    this.image.onpointerup=e=>{if(!start)return;start=null;if(this.rect[2]>=16&&this.rect[3]>=16)this.data.onRect?.([...this.rect]);else{this.rect=this.data.rect;this.paint();}if(this.image.hasPointerCapture(e.pointerId))this.image.releasePointerCapture(e.pointerId);};this.image.onpointercancel=()=>{start=null;this.rect=this.data?.rect;this.paint();};
    document.addEventListener('visibilitychange',()=>{if(document.hidden)this.stop();});
  }
  show(data){
    this.stop();this.data=data;this.root.classList.toggle('hidden',!data);if(!data)return;
    if(this.image.getAttribute('src')!==data.url)this.image.src=data.url;
    this.rect=data.rect;$('review-caption').textContent=data.label||'阶段检查';$('review-full').href=data.url;
    this.before.classList.toggle('hidden',!data.before);if(data.before)this.before.src=data.before;else this.before.removeAttribute('src');
    $('review-replay-tools').classList.toggle('hidden',!data.before);$('review-position').value=100;this.before.style.opacity='0';this.image.classList.toggle('can-crop',!!data.crop);this.paint();
  }
  paint(){
    const d=this.data,r=this.rect;this.box.classList.toggle('hidden',!d?.crop||!r);if(!d?.crop||!r)return;
    const [w,h]=d.size||[this.image.naturalWidth,this.image.naturalHeight];if(!w||!h)return;
    Object.assign(this.box.style,{left:r[0]/w*100+'%',top:r[1]/h*100+'%',width:r[2]/w*100+'%',height:r[3]/h*100+'%'});
  }
  stop(){cancelAnimationFrame(this.frame);this.frame=0;$('review-replay').textContent='回放';}
  replay(){if(this.frame){this.stop();return;}if(matchMedia('(prefers-reduced-motion: reduce)').matches){$('review-position').value=100;this.before.style.opacity='0';return;}const start=performance.now();$('review-replay').textContent='暂停回放';const tick=now=>{const p=Math.min(1,(now-start)/2200);$('review-position').value=p*100;this.before.style.opacity=String(1-p);if(p<1)this.frame=requestAnimationFrame(tick);else this.stop();};this.frame=requestAnimationFrame(tick);}
}
