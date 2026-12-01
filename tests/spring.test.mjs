import test from 'node:test';
import assert from 'node:assert/strict';
import {springStep} from '../apps/studio-web/src/spring.js';

test('spring settles with bounded overshoot at different frame rates',()=>{
  for(const fps of [30,60,120]){
    let state={value:204,velocity:0},minimum=204;
    for(let i=0;i<fps;i++){
      state=springStep(state.value,state.velocity,40,1/fps);minimum=Math.min(minimum,state.value);
      assert.ok(Number.isFinite(state.velocity));
    }
    assert.ok(minimum>38.5);assert.ok(Math.abs(state.value-40)<.01);
  }
});
test('spring retargeting preserves position and velocity; integration is time independent',()=>{
  const a=springStep(40,0,204,.06),b=springStep(a.value,a.velocity,40,.00001);
  const instant=springStep(a.value,a.velocity,40,0);
  assert.deepEqual(instant,a);
  assert.ok(Math.abs(a.value-b.value)<.02);assert.ok(Math.abs(a.velocity-b.velocity)<2);
  const whole=springStep(40,0,204,.08);
  const half=springStep(40,0,204,.04),two=springStep(half.value,half.velocity,204,.04);
  assert.ok(Math.abs(whole.value-two.value)<1e-9);assert.ok(Math.abs(whole.velocity-two.velocity)<1e-9);
});
