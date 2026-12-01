import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createAutoPlayback} from '../apps/studio-web/intro/auto-playback.js';
import {filmProgress, spaceProgress, turntableFrame} from '../apps/studio-web/intro/scroll-scenes.js';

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

test('film develops on approach and completes before leaving the center',()=>{
  assert.equal(filmProgress(-1,0),0);
  assert(filmProgress(-.2,0)>0);
  assert(filmProgress(0,0)>.5);
  assert.equal(filmProgress(.29,0),1);
  assert(filmProgress(.27,0)<1&&filmProgress(.27,1)>0);
  assert(filmProgress(.60,1)>0);
  assert.equal(filmProgress(.6,0),1);
  assert(filmProgress(1.15,1)>filmProgress(.9,1));
});

test('space effect reaches result before its centered stage unpins at either height',()=>{
  for(const viewport of [420,836]){
    const travel=viewport*.8;
    assert.equal(spaceProgress(-viewport*.25,viewport,travel),0);
    assert(spaceProgress(0,viewport,travel)>0);
    assert(spaceProgress(travel*.5,viewport,travel)>.5);
    assert.equal(spaceProgress(travel-viewport*.12,viewport,travel),1);
  }
});

test('turntable frame selection wraps in either direction without blending',()=>{
  assert.equal(turntableFrame(0,120),0);
  assert.equal(turntableFrame(1,120),0);
  assert.equal(turntableFrame(.999,120),119);
  assert.equal(turntableFrame(-.001,120),119);
  assert.equal(turntableFrame(1.5,120),60);
});
