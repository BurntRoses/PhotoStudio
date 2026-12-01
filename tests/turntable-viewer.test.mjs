import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';

const source=readFileSync(new URL('../apps/engine/photorecipelab/geometry_viewers.py',import.meta.url),'utf8');
const script=source.match(/<script>\n([\s\S]*?)\n<\/script>/)[1];
const flush=async()=>{for(let i=0;i<8;i++)await Promise.resolve()};

function viewer(options={}){
  const frames=Array.from({length:options.frameCount||5},(_,i)=>`frames/${String(i).padStart(4,'0')}.png`);
  const nodes=new Map(),events=new Map(),timers=new Map(),draws=new Map(),pictures=[],motion={matches:false,addEventListener(_,fn){this.changed=fn}};
  let timerId=0;
  for(const id of ['data','view','scrub','pos','stage','play','back','forward'])nodes.set(id,{
    textContent:'',attrs:{},listeners:new Map(),setAttribute(k,v){this.attrs[k]=v},
    addEventListener(k,fn){this.listeners.set(k,fn)},setPointerCapture(){},
    closest(){return ['scrub','play','back','forward'].includes(id)?this:null},
  });
  nodes.get('data').textContent=JSON.stringify({frames,speed:12,reverse:false,autoplay:false,...options});
  const document={hidden:false,documentElement:{classList:{toggle(){}}},querySelector:id=>nodes.get(id.slice(1)),addEventListener:(k,fn)=>events.set(k,fn)};
  class Picture{constructor(){pictures.push(this)}set src(value){this.url=value}get src(){return this.url}
    decode(){return options.manualDecode?new Promise(resolve=>{this.decoded=resolve}):Promise.resolve()}}
  vm.runInNewContext(script,{document,window:{addEventListener:(k,fn)=>events.set(k,fn)},Image:Picture,Map,Set,Number,String,Math,JSON,Error,
    requestAnimationFrame:fn=>{draws.set(++timerId,fn);return timerId},cancelAnimationFrame:id=>draws.delete(id),
    matchMedia:()=>motion,performance:{now:()=>0},setTimeout:fn=>{timers.set(++timerId,fn);return timerId},clearTimeout:id=>timers.delete(id)});
  async function finish(index,ok=true){const suffix=frames[index];for(const p of pictures.filter(p=>p.url===suffix&&!p.done)){p.done=true;ok?p.onload?.():p.onerror?.()}await flush()}
  async function tick(){const [id,fn]=timers.entries().next().value;timers.delete(id);fn();await flush()}
  async function draw(){const [id,fn]=draws.entries().next().value;draws.delete(id);fn();await flush()}
  async function decode(index){for(const p of pictures.filter(p=>p.url===frames[index]))p.decoded?.();await flush()}
  return {frames,nodes,events,timers,draws,motion,document,pictures,finish,tick,draw,decode};
}

test('slow older angle cannot overwrite a later requested view',async()=>{
  const v=viewer();await v.finish(0);
  assert.equal(v.nodes.get('view').src,v.frames[0]);
  v.nodes.get('forward').onclick();v.nodes.get('forward').onclick();
  await v.finish(2);assert.equal(v.nodes.get('view').src,v.frames[2]);
  await v.finish(1);assert.equal(v.nodes.get('view').src,v.frames[2]);
  assert.equal(v.nodes.get('pos').textContent,'3 / 5');
  assert(v.pictures.filter(p=>p.url).length<=12,'decoded look-ahead stays bounded');
});

test('an image that has loaded still waits for pixel decoding before display',async()=>{
  const v=viewer({manualDecode:true});await v.finish(0);
  assert.equal(v.nodes.get('view').src,undefined);
  await v.decode(0);assert.equal(v.nodes.get('view').src,v.frames[0]);
  v.nodes.get('forward').onclick();await v.finish(1);
  assert.equal(v.nodes.get('view').src,v.frames[0]);
  await v.decode(1);assert.equal(v.nodes.get('view').src,v.frames[1]);
});

test('fast drag paints only the latest requested angle once per display frame',async()=>{
  const v=viewer({frameCount:100});await v.finish(0);
  const stage=v.nodes.get('stage');
  stage.listeners.get('pointerdown')({button:0,pointerType:'mouse',clientX:100,pointerId:1});
  for(const clientX of [-156,-300,-476])stage.listeners.get('pointermove')({clientX});
  assert.equal(v.draws.size,1);assert(!v.pictures.some(p=>p.url===v.frames[32]));
  await v.draw();await v.finish(72);
  assert.equal(v.nodes.get('view').src,v.frames[72]);
  assert(!v.pictures.some(p=>p.url===v.frames[50]));
  assert(v.pictures.filter(p=>p.url).length<=12);
  stage.listeners.get('pointermove')({clientX:-484});stage.listeners.get('pointerup')();
  assert.equal(v.draws.size,0);await v.finish(73);assert.equal(v.nodes.get('view').src,v.frames[73]);
});

test('autoplay waits for decoded images and stops on a missing frame',async()=>{
  const v=viewer({autoplay:true});await v.finish(0);
  assert.equal(v.timers.size,1);await v.tick();
  assert.equal(v.timers.size,0);assert.match(v.nodes.get('pos').textContent,/加载 2/);
  await v.finish(1,false);assert.equal(v.timers.size,0);
  assert.equal(v.nodes.get('play').textContent,'播放');assert.match(v.nodes.get('pos').textContent,/无法加载/);
});

test('reverse playback, visibility, pointerdown and reduced motion stop correctly',async()=>{
  const v=viewer({reverse:true});await v.finish(0);v.nodes.get('play').onclick();await v.tick();await v.finish(4);
  assert.equal(v.nodes.get('view').src,v.frames[4]);assert.equal(v.timers.size,1);
  v.document.hidden=true;v.events.get('visibilitychange')();assert.equal(v.timers.size,0);
  v.document.hidden=false;v.nodes.get('play').onclick();assert.equal(v.timers.size,1);
  v.nodes.get('stage').listeners.get('pointerdown')({button:0,pointerType:'mouse',clientX:100,pointerId:1});assert.equal(v.timers.size,0);
  v.nodes.get('play').onclick();v.motion.matches=true;v.motion.changed();assert.equal(v.timers.size,0);
});

test('focused controls retain native space activation instead of a second global action',async()=>{
  const v=viewer();await v.finish(0);let prevented=false;
  v.events.get('keydown')({target:v.nodes.get('play'),key:' ',preventDefault(){prevented=true}});
  assert.equal(prevented,false);assert.equal(v.timers.size,0);
  v.events.get('keydown')({target:v.nodes.get('stage'),key:'ArrowLeft',preventDefault(){prevented=true}});
  await v.finish(4);assert.equal(v.nodes.get('view').src,v.frames[4]);assert.equal(prevented,true);
});
