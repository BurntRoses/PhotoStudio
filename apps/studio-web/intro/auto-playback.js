/* A visible-scene clock with reversible reading. Forward scrolling lets time
   tell the story; reverse scrolling restores a position and holds it to inspect. */
const clamp = value => Math.max(0, Math.min(1, value));

export function createAutoPlayback({ listen }) {
  const scenes = new Map();
  let frame = 0, last = 0, paused = false, reduced = false, destroyed = false;
  const ready = scene => !scene.ready || scene.ready();
  const playing = scene => !destroyed && !paused && !reduced && !document.hidden
    && scene.visible && ready(scene) && (scene.review
      ? Math.abs(scene.target - scene.value) > .0001 : scene.value < 1);
  const publish = (scene, force = false) => {
    const active = playing(scene), complete = scene.value >= 1;
    const state = complete ? 'complete' : paused || document.hidden ? 'paused'
      : !scene.visible ? 'dormant' : !ready(scene) ? 'waiting'
      : scene.review ? active ? 'reversing' : 'review' : active ? 'playing' : 'waiting';
    if (scene.element) {
      const data = scene.element.dataset, value = scene.value.toFixed(5), running = String(active);
      if (data.playhead !== value) data.playhead = value;
      if (data.playbackState !== state) data.playbackState = state;
      if (data.playing !== running) data.playing = running;
    }
    if (force || scene.drawn !== scene.value || scene.wasPlaying !== active) {
      scene.drawn = scene.value; scene.wasPlaying = active;
      scene.render(scene.value, { playing: active, complete });
    }
  };
  const tick = now => {
    frame = 0;
    const delta = last ? Math.min(64, Math.max(0, now - last)) : 16;
    last = now;
    for (const scene of scenes.values()) {
      if (playing(scene)) {
        scene.started = true;
        if (scene.review) {
          scene.value += (scene.target - scene.value) * (1 - Math.exp(-delta / 80));
          if (Math.abs(scene.target - scene.value) <= .0001) scene.value = scene.target;
        } else {
          const distance = clamp((scene.distance - .22) / .72);
          const ease = distance * distance * (3 - 2 * distance);
          const targetRate = 1 + (scene.maxRate - 1) * ease * (1 - scene.value);
          scene.rate += (targetRate - scene.rate) * (1 - Math.exp(-delta / 180));
          scene.value = clamp(scene.value + delta / scene.duration * scene.rate);
          if (scene.value >= 1 && scene.hold && scene.element) {
            scene.element.dataset.playbackHoldUntil = String(now + scene.hold);
          }
        }
      }
      publish(scene);
    }
    schedule();
  };
  const schedule = () => {
    if (destroyed) return;
    const running = [...scenes.values()].some(playing);
    if (running && !frame) frame = requestAnimationFrame(tick);
    else if (!running) { cancelAnimationFrame(frame); frame = 0; last = 0; }
  };
  const notify = () => { if (!destroyed) { scenes.forEach(scene => publish(scene)); schedule(); } };
  listen(document, 'visibilitychange', notify);
  listen(document.getElementById('intro-scroll'), 'load', notify, { capture: true });
  return {
    register(id, { duration = 5000, maxRate = 3.2, hold = 450, ready: isReady, render, element }) {
      const scene = { duration: Math.max(1, duration), defaultDuration: duration, maxRate, hold, ready: isReady, render, element,
        value: reduced ? 1 : 0, rate: 1, drawn: -1, wasPlaying: false, started: false,
        visible: false, distance: 0, position: null, review: false, target: 0, anchor: null };
      scenes.set(id, scene); publish(scene, true);
      return () => { scenes.delete(id); schedule(); };
    },
    setScene(id, { visible, departed, distanceProgress, position, duration }) {
      const scene = scenes.get(id); if (!scene || destroyed) return;
      scene.duration = Math.max(1, duration ?? scene.defaultDuration);
      const next = Number.isFinite(distanceProgress) ? distanceProgress : scene.distance;
      // Layout/decode notifications can change the distance without any reader
      // input. Only a changed document position changes playback direction.
      const measuredPosition = Number.isFinite(position) ? position : next * 1000;
      const movement = scene.position === null ? 0 : measuredPosition - scene.position;
      const forward = movement > .5, reverse = movement < -.5;
      const band = value => Math.max(-.1, Math.min(1, value));
      if (reverse && !reduced) {
        if (!scene.review) scene.anchor = { value: scene.value, distance: band(scene.distance) };
        scene.review = true; scene.rate = 1;
        scene.target = clamp(scene.anchor.value + (band(next) - scene.anchor.distance) / .75);
      } else if (forward) {
        scene.review = false; scene.anchor = null;
      } else if (scene.review && scene.anchor) {
        scene.anchor.distance += band(next) - band(scene.distance);
      }
      scene.visible = Boolean(visible); scene.distance = next;
      scene.position = measuredPosition;
      // An initial jump into a visible card starts with its source. An already
      // playing card is completed when forward scrolling takes it away.
      if (reduced || (!scene.review && scene.started && forward && departed)) scene.value = 1;
      if (scene.review && !scene.visible && next < 0) {
        scene.value = scene.target = 0; scene.started = false;
      }
      publish(scene); schedule();
    },
    update(state) {
      paused = Boolean(state.paused); reduced = Boolean(state.reduced);
      if (reduced) scenes.forEach(scene => { scene.value = scene.target = 1; scene.review = false; scene.anchor = null; });
      notify();
    },
    restart(id) {
      const scene = scenes.get(id);
      if (!scene || destroyed || reduced) return;
      scene.value = scene.target = 0;
      scene.rate = 1;
      scene.review = false;
      scene.anchor = null;
      if (scene.element) delete scene.element.dataset.playbackHoldUntil;
      publish(scene, true);
      schedule();
    },
    finish(id) {
      const scene = scenes.get(id);
      if (!scene || destroyed) return;
      scene.value = scene.target = 1;
      scene.review = false;
      publish(scene);
      schedule();
    },
    notify,
    destroy() { destroyed = true; cancelAnimationFrame(frame); scenes.clear(); },
  };
}
