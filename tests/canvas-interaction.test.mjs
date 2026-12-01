import test from 'node:test';
import assert from 'node:assert/strict';
import { setupCanvasInteraction } from '../apps/studio-web/src/canvas-interaction.js';
import { PhotoEditor } from '../apps/studio-web/src/editor.js';

function frames(t) {
  let next = 0;
  const queue = new Map();
  t.mock.method(globalThis, 'requestAnimationFrame', callback => { queue.set(++next, callback); return next; });
  t.mock.method(globalThis, 'cancelAnimationFrame', id => queue.delete(id));
  return { queue, tick() { const callbacks = [...queue.values()]; queue.clear(); callbacks.forEach(callback => callback()); } };
}
// These browser globals are replaced per test and restored by node:test.
globalThis.requestAnimationFrame ??= () => {};
globalThis.cancelAnimationFrame ??= () => {};
globalThis.addEventListener ??= () => {};

function surface() {
  const handlers = new Map(), captures = new Set();
  return {
    classList: { add() {}, remove() {}, contains: () => false }, focus() {}, closest: () => null,
    addEventListener(name, callback) { handlers.set(name, callback); },
    getBoundingClientRect: () => ({ left: 10, top: 20, width: 200, height: 100 }),
    setPointerCapture: id => captures.add(id), hasPointerCapture: id => captures.has(id),
    releasePointerCapture: id => captures.delete(id),
    fire(name, values = {}) { handlers.get(name)?.({ button: 0, isPrimary: true, pointerId: 1,
      clientX: 110, clientY: 70, target: { closest: () => null }, preventDefault() {}, stopPropagation() {}, ...values }); },
  };
}
function canvas(t, task = { pan: { x: 0, y: 0 }, view: 'original' }) {
  const animation = frames(t), stage = surface(), line = surface(), calls = [];
  let current = task;
  setupCanvasInteraction({ stage, line, current: () => current,
    pan: () => calls.push('pan'), compare: () => calls.push('compare'),
    commit: () => calls.push('commit'), toggleZoom() {} });
  return { ...animation, stage, line, calls, task, switchTo(value) { current = value; } };
}

test('pan coalesces bursts, keeps the last point and flushes before commit', t => {
  const c = canvas(t); c.stage.fire('pointerdown');
  for (let i = 1; i <= 120; i++) c.stage.fire('pointermove', { clientX: 110 + i, clientY: 70 - i });
  assert.equal(c.queue.size, 1); assert.deepEqual(c.calls, []);
  c.tick(); assert.deepEqual(c.calls, ['pan']); assert.deepEqual(c.task.pan, { x: 120, y: -120 });
  c.stage.fire('pointermove', { clientX: 250, clientY: 90 });
  c.stage.fire('pointerup', { pointerId: 2 }); assert.equal(c.queue.size, 1);
  c.stage.fire('pointerup'); assert.deepEqual(c.calls, ['pan', 'pan', 'commit']);
  assert.deepEqual(c.task.pan, { x: 140, y: 20 }); assert.equal(c.queue.size, 0);
  c.tick(); assert.equal(c.calls.length, 3);
});

test('comparison uses both axes, clamps endpoints and keeps keyboard commits immediate', t => {
  const task = { view: 'compare', compare: 50, compareDirection: 'horizontal', pan: { x: 0, y: 0 } };
  const c = canvas(t, task); c.stage.fire('pointerdown', { target: c.line });
  c.stage.fire('pointermove', { clientY: 95 }); c.tick(); assert.equal(task.compare, 75);
  c.stage.fire('pointermove', { clientY: -50 }); c.stage.fire('pointercancel'); assert.equal(task.compare, 0);
  c.line.fire('keydown', { key: 'End' }); assert.equal(task.compare, 100);
  c.line.fire('keydown', { key: 'ArrowUp' }); assert.equal(task.compare, 99);
  c.line.fire('keydown', { key: 'ArrowDown' }); assert.equal(task.compare, 100);
  c.line.fire('keydown', { key: 'ArrowLeft', shiftKey: true }); assert.equal(task.compare, 90);
  task.compareDirection = 'vertical'; c.stage.fire('pointerdown', { target: c.line });
  c.stage.fire('pointermove', { clientX: 60 }); c.stage.fire('lostpointercapture'); assert.equal(task.compare, 25);
});

test('pending drag cannot change a different task after switching documents', t => {
  const c = canvas(t), other = { pan: { x: 7, y: 8 } };
  c.stage.fire('pointerdown'); c.stage.fire('pointermove', { clientX: 200 });
  c.switchTo(other); c.tick(); c.stage.fire('pointerup');
  assert.deepEqual(c.task.pan, { x: 0, y: 0 }); assert.deepEqual(other.pan, { x: 7, y: 8 });
  assert.deepEqual(c.calls, ['commit']); assert.equal(c.queue.size, 0);
});

test('brush batching retains every accepted stroke point and cancels detached work', t => {
  const animation = frames(t), points = [[0, 0]], paints = [];
  const editor = Object.create(PhotoEditor.prototype);
  Object.assign(editor, { stroke: { part: { type: 'brush', strokes: [points] } },
    xy: event => [event.x, event.y], cancel() {}, maskPreview: { release() {} },
    paintOverlay() { cancelAnimationFrame(this.overlayFrame); this.overlayFrame = null; paints.push(points.length); } });
  for (let i = 1; i <= 120; i++) editor.drawMove({ x: i / 200, y: .5, preventDefault() {} });
  assert.equal(points.length, 121); assert.equal(animation.queue.size, 1); assert.equal(paints.length, 0);
  animation.tick(); assert.deepEqual(paints, [121]);
  editor.drawMove({ x: .9, y: .9, preventDefault() {} }); editor.release();
  assert.equal(animation.queue.size, 0); animation.tick(); assert.deepEqual(paints, [121]);
});

test('brush coordinates share layout within a frame and refresh after resizing', t => {
  frames(t);
  let reads = 0, left = 10;
  const editor = Object.create(PhotoEditor.prototype);
  Object.assign(editor, { stroke: {}, current: () => null, maskPreview: { release() {} },
    overlay: { width: 200, height: 100, clientWidth: 200, clientHeight: 100,
      getBoundingClientRect() { reads++; return { left, top: 20, width: 200, height: 100 }; },
      getContext: () => ({ clearRect() {} }) } });
  assert.deepEqual(editor.xy({ clientX: 110, clientY: 70 }), [.5, .5]);
  assert.deepEqual(editor.xy({ clientX: 210, clientY: -1 }), [1, 0]);
  assert.equal(reads, 1);
  left = 30; editor.paintOverlay();
  assert.deepEqual(editor.xy({ clientX: 110, clientY: 70 }), [.4, .5]);
  assert.equal(reads, 2);
});
