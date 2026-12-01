import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createAutoPlayback} from '../apps/studio-web/intro/auto-playback.js';
import {sceneScrollDistance} from '../apps/studio-web/intro/intro-controls.js';

function reader() {
  const previous={document:globalThis.document,raf:globalThis.requestAnimationFrame,cancel:globalThis.cancelAnimationFrame};
  let time=100,id=0;const pending=new Map(),events=new Map(),element={dataset:{}},draws=[];
  globalThis.document={hidden:false,getElementById:()=>({})};
  globalThis.requestAnimationFrame=callback=>{pending.set(++id,callback);return id;};
  globalThis.cancelAnimationFrame=key=>pending.delete(key);
  const playback=createAutoPlayback({listen:(target,name,callback)=>events.set(name,callback)});
  playback.register('photo',{duration:1000,element,render:value=>draws.push(value)});
  const scroll=(distance,position,visible=true)=>playback.setScene('photo',{visible,distanceProgress:distance,position});
  const step=(milliseconds=1000)=>{for(let elapsed=0;elapsed<milliseconds;elapsed+=16){time+=16;const callbacks=[...pending.values()];pending.clear();callbacks.forEach(callback=>callback(time));}};
  return {playback,element,draws,scroll,step,pending,
    get value(){return +element.dataset.playhead;},
    close(){playback.destroy();globalThis.document=previous.document;globalThis.requestAnimationFrame=previous.raf;globalThis.cancelAnimationFrame=previous.cancel;}};
}

test('forward scenes finish at rest; reversing restores and holds a readable earlier phase',()=>{
  const r=reader();try{
    r.scroll(.05,0);r.step(1400);assert.equal(r.value,1);
    r.scroll(.8,500);r.scroll(.5,300);r.step(800);
    assert(r.value>.2&&r.value<.8);assert.equal(r.element.dataset.playbackState,'review');
    const held=r.value,count=r.draws.length;r.step(800);
    assert.equal(r.value,held);assert.equal(r.draws.length,count);assert.equal(r.pending.size,0);
    r.scroll(.55,350);r.step(1200);assert.equal(r.value,1);
  }finally{r.close();}
});

test('reverse out of a scene restores its source and a later visit can replay',()=>{
  const r=reader();try{
    r.scroll(.1,0);r.step(1200);assert.equal(r.value,1);
    r.scroll(.8,500);r.scroll(-.2,-200,false);assert.equal(r.value,0);assert.equal(r.pending.size,0);
    r.scroll(.05,0);r.step(200);assert(r.value>0&&r.value<1);
  }finally{r.close();}
});

test('media/layout notifications without document movement never reverse or resume a review',()=>{
  const r=reader();try{
    r.scroll(.1,0);r.step(1200);r.scroll(.8,500);r.scroll(.5,300);r.step(800);
    const held=r.value;r.scroll(.35,300);r.playback.notify();r.step(400);
    assert.equal(r.value,held);assert.equal(r.pending.size,0);
    r.scroll(.3,250);r.step(800);assert(r.value<held);
  }finally{r.close();}
});

test('hidden, paused and reduced-motion scenes release scheduling in both directions',()=>{
  const r=reader();try{
    r.scroll(.1,0);r.step(160);r.playback.update({paused:true});const paused=r.value;r.step(300);
    assert.equal(r.value,paused);assert.equal(r.pending.size,0);
    r.playback.update({paused:false});r.step(1200);assert.equal(r.value,1);
    r.scroll(.8,500);r.scroll(.4,200);r.step(32);document.hidden=true;r.playback.notify();
    const hidden=r.value;r.step(300);assert.equal(r.value,hidden);assert.equal(r.pending.size,0);
    document.hidden=false;r.playback.update({reduced:true});assert.equal(r.value,1);
    r.scroll(.1,0);r.step(300);assert.equal(r.value,1);assert.equal(r.pending.size,0);
    r.playback.update({reduced:false});r.step(300);assert.equal(r.value,1);assert.equal(r.pending.size,0);
  }finally{r.close();}
});

test('space scene approach slows large wheel steps before they skip the scene',()=>{
  const approach={top:950,bottom:1750,progress:0,holding:false};
  assert.equal(sceneScrollDistance(100,800,[approach]),100);
  assert.equal(sceneScrollDistance(1600,800,[approach]),854);
  assert.equal(sceneScrollDistance(-1600,800,[approach]),-1600);
  assert.equal(sceneScrollDistance(1600,800,[{...approach,top:-900,bottom:100}]),1600);
  const visible={...approach,top:100,bottom:850};
  assert(sceneScrollDistance(100,800,[visible])<sceneScrollDistance(100,800,[{...visible,progress:.9}]));
  assert.equal(sceneScrollDistance(100,800,[{...visible,holding:true}]),25);
});

test('playback holds the result briefly and removes the hold on replay',()=>{
  const r=reader();try{
    r.scroll(.1,0);r.step(1400);
    assert.equal(r.value,1);
    assert(Number(r.element.dataset.playbackHoldUntil)>0);
    r.playback.restart('photo');
    assert.equal(r.element.dataset.playbackHoldUntil,undefined);
    assert.equal(r.value,0);
  }finally{r.close();}
});
