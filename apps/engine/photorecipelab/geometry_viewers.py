"""Self-contained offline HTML viewer for real 360° photo sequences."""
from __future__ import annotations

import json
import re
from pathlib import Path


def write_turntable_viewer(target: Path, frames: list[str], *, autoplay: bool = False,
                           speed: int = 12, reverse: bool = False) -> None:
    if not frames or not 1 <= speed <= 30:
        raise ValueError('360° 浏览帧率或序列无效')
    # Only internal generated filenames, never user-provided HTML.
    if any(not re.fullmatch(r'frames/\d{4,}\.(?:jpg|png)',f) for f in frames):
        raise ValueError('360° 浏览器包含无效资源路径')
    payload = json.dumps({'frames': frames, 'autoplay': bool(autoplay),
                          'speed': speed, 'reverse': bool(reverse)}, ensure_ascii=False)
    # Prevent accidental closing of the script tag in embedded data.
    payload = payload.replace('<', '\\u003c')
    html = r'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="dark"><title>PhotoStudio · 360°</title>
<style>
:root{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",system-ui,sans-serif;color:#e6e6e6;background:#181818;font-size:13px}
*{box-sizing:border-box}body{margin:0;height:100dvh;display:flex;flex-direction:column;overflow:hidden}
header{height:36px;flex:none;display:flex;align-items:center;justify-content:space-between;border-bottom:1px solid #3f3f3f;padding:0 16px}
header strong{font-size:13px;font-weight:500}.embedded header{display:none}
main{flex:1;min-height:0;display:grid;place-items:center;overflow:hidden;padding:12px}
#stage{position:relative;width:100%;height:100%;min-height:0;display:grid;place-items:center;background:#181818;overflow:hidden;cursor:grab;touch-action:pan-y;user-select:none}
#stage:active{cursor:grabbing}img{position:absolute;inset:0;width:100%;height:100%;object-fit:contain;pointer-events:none;user-select:none}
footer{flex:none;background:#282828;border-top:1px solid #3f3f3f;padding:8px 16px;display:flex;gap:10px;justify-content:center;align-items:center}
button{background:transparent;border:0;color:inherit;border-radius:4px;padding:5px 9px;cursor:pointer;font:inherit;min-height:30px;min-width:32px;transition:background .16s,color .16s,transform .12s}
button:hover,button:focus-visible{background:#ffffff12;color:#fff;outline:none}button:active{background:#ffffff21;transform:translateY(1px)}#stage:focus-visible{outline:none;background:#202020}
input{width:min(48vw,430px);accent-color:#80b2ff}input:focus-visible{outline:none;filter:brightness(1.2)}output{color:#b8b8b8;width:128px;flex:none;text-align:right;font-variant-numeric:tabular-nums}
@media(prefers-reduced-motion:reduce){*{scroll-behavior:auto}}
</style></head><body>
<header><strong>PhotoStudio · 360° 序列</strong></header>
<main><div id="stage" role="group" tabindex="0" aria-label="拖动或使用左右方向键查看实拍序列"><img id="view" alt="旋转序列当前角度" draggable="false"></div></main>
<footer><button id="back" aria-label="上一张">←</button><button id="play" aria-label="开始自动播放">播放</button><button id="forward" aria-label="下一张">→</button><input id="scrub" aria-label="照片序列位置" type="range" min="0" value="0"><output id="pos">1 / 1</output></footer>
<script id="data" type="application/json">__CONFIG__</script>
<script>
(()=>{'use strict';
document.documentElement.classList.toggle('embedded',window.self!==window.top);
const cfg=JSON.parse(document.querySelector('#data').textContent),frames=cfg.frames;
const img=document.querySelector('#view'),range=document.querySelector('#scrub'),out=document.querySelector('#pos');
const stage=document.querySelector('#stage'),play=document.querySelector('#play');
let index=0,shown=-1,timer=null,drag=null,playing=false,request=0,playRun=0,pointerFrame=0,pointerTarget=0;
const cache=new Map();
const cacheLimit=12,cacheBytes=64*1024*1024;
range.max=String(Math.max(0,frames.length-1));
const wrap=i=>(i%frames.length+frames.length)%frames.length;
function load(i){i=wrap(i);if(cache.has(i))return cache.get(i).promise;
  const picture=new Image();picture.decoding='async';let rejectLoad;
  const entry={bytes:2*1024*1024,cancel(){picture.onload=picture.onerror=null;rejectLoad(new Error('superseded frame'));picture.src='';}};
  entry.promise=new Promise((resolve,reject)=>{rejectLoad=reject;
    picture.onload=async()=>{try{if(picture.decode)await picture.decode();entry.bytes=(picture.naturalWidth||1)*(picture.naturalHeight||1)*4;trim();resolve(picture);}catch(error){reject(error)}};
    picture.onerror=()=>reject(new Error('frame load failed'));picture.src=frames[i];});
  cache.set(i,entry);return entry.promise;}
function prepare(desired){
  const direction=cfg.reverse?-1:1,nearby=new Set([desired,shown,...[-2,-1,1,2,3,4].map(n=>wrap(desired+n*direction))]);
  for(const [key,entry] of cache)if(!nearby.has(key)){entry.cancel();cache.delete(key)}
  let bytes=[...cache.values()].reduce((sum,entry)=>sum+entry.bytes,0);
  for(const key of nearby){if(key<0||cache.has(key)||cache.size>=cacheLimit||bytes>=cacheBytes)continue;
    bytes+=2*1024*1024;const pending=load(key);pending.catch(()=>{if(cache.get(key)?.promise===pending)cache.delete(key)});}
  trim();
}
function trim(){
  // Large photographs keep the current and requested frames while releasing
  // distant decoded previews. Original output files remain unchanged.
  let bytes=[...cache.values()].reduce((sum,entry)=>sum+entry.bytes,0);
  for(const key of [...cache.keys()].reverse()){
    if(bytes<=cacheBytes&&cache.size<=cacheLimit)break;
    if(key===index||key===shown)continue;const entry=cache.get(key);bytes-=entry.bytes;entry.cancel();cache.delete(key);
  }
}
async function frame(i){index=wrap(i);const desired=index,token=++request;
  prepare(desired);
  range.value=String(desired);out.textContent=`加载 ${desired+1} / ${frames.length}`;
  try{const picture=await load(desired);if(token!==request)return false;
    img.src=picture.src;shown=desired;img.alt=`旋转序列第 ${desired+1} 张`;out.textContent=`${desired+1} / ${frames.length}`;
    prepare(desired);return true;
  }catch{if(token===request){stop();out.textContent=`第 ${desired+1} 张无法加载`;cache.delete(desired);}return false;}}
function stop(){playing=false;playRun++;if(timer!==null){clearTimeout(timer);timer=null;}play.textContent='播放';play.setAttribute('aria-label','开始自动播放');}
function start(){stop();playing=true;const run=++playRun;play.textContent='暂停';play.setAttribute('aria-label','暂停自动播放');
  const tick=async()=>{const began=performance.now();if(!playing||run!==playRun)return;
    const ready=await frame(index+(cfg.reverse?-1:1));if(!ready||!playing||run!==playRun)return;
    timer=setTimeout(tick,Math.max(0,1000/cfg.speed-(performance.now()-began)));};
  timer=setTimeout(tick,1000/cfg.speed);}
document.querySelector('#back').onclick=()=>{stop();frame(index-1)};
document.querySelector('#forward').onclick=()=>{stop();frame(index+1)};
play.onclick=()=>playing?stop():start();range.oninput=()=>{stop();frame(Number(range.value))};
function flushPointer(){if(pointerFrame){cancelAnimationFrame(pointerFrame);pointerFrame=0;frame(pointerTarget)}}
stage.addEventListener('pointerdown',e=>{if(e.button!==0&&e.pointerType==='mouse')return;stop();drag={x:e.clientX,index};pointerTarget=index;stage.setPointerCapture(e.pointerId);});
stage.addEventListener('pointermove',e=>{if(drag===null)return;const desired=wrap(drag.index-Math.trunc((e.clientX-drag.x)/8));
  if(desired===pointerTarget)return;pointerTarget=desired;if(!pointerFrame)pointerFrame=requestAnimationFrame(()=>{pointerFrame=0;frame(pointerTarget)});});
stage.addEventListener('pointerup',()=>{flushPointer();drag=null});stage.addEventListener('pointercancel',()=>{flushPointer();drag=null});
stage.addEventListener('lostpointercapture',()=>{flushPointer();drag=null});
document.addEventListener('keydown',e=>{if(e.target.closest('button,input,select,textarea,a,[contenteditable]'))return;if(e.key==='ArrowLeft'){e.preventDefault();stop();frame(index-1)}if(e.key==='ArrowRight'){e.preventDefault();stop();frame(index+1)}if(e.key===' '){e.preventDefault();playing?stop():start();}});
document.addEventListener('visibilitychange',()=>{if(document.hidden){stop();flushPointer();drag=null}});
window.addEventListener('pagehide',()=>{stop();if(pointerFrame)cancelAnimationFrame(pointerFrame);request++;for(const entry of cache.values())entry.cancel();cache.clear()});
const motion=matchMedia('(prefers-reduced-motion: reduce)');motion.addEventListener('change',()=>{if(motion.matches)stop()});
frame(0).then(ready=>{if(ready&&cfg.autoplay&&!motion.matches&&!document.hidden)start()});
})();
</script></body></html>'''
    target.write_text(html.replace('__CONFIG__', payload), encoding='utf-8')
