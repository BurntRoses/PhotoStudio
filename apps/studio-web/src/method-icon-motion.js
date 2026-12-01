import { animate, reducedMotion } from './motion.js';
import { MODULE_PATHS as paths } from './module-icons.js';

// Frontend Prescription IconSpecimen.tsx supplies the fixed glyph box and
// input-driven feedback model; StudioControls.tsx supplies short, interruptible
// activation. These local tracks move the existing PhotoStudio paths only.
const move = (part, x = 0, y = 0, delay = 0) => ({ part, x, y, delay });
const draw = (part, delay = 0) => ({ part, draw: true, delay });
const turn = (part, angle, origin = '12px 12px') => ({ part, angle, origin });
const scale = (part, sx, sy = sx, origin = '12px 12px') => ({ part, sx, sy, origin });
const light = (part, delay = 0) => ({ part, light: true, delay });

export const METHOD_ICON_MOTION = {
  develop: [move(3, 1.2), move(4, -1.2, 0, 35)],
  photo_cull: [draw(1), light(2, 40)],
  frame_select: [move(2, 1), light(1, 35)],
  hdr_fusion: [light(1), light(2, 70)],
  focus: [scale(2, 1.17), light(3, 60)],
  denoise: [light(0), light(1, 45), light(2, 90), draw(3, 100)],
  precision_average: [scale(1, .9, 1), scale(2, 1, .9), light(3, 60)],
  clahe: [scale(1, 1, .78, '12px 20px')],
  deblur: [move(0, 1.4), turn(1, -7), light(2, 55)],
  super_resolution: [scale(0, 1.1), scale(1, 1.1), draw(2, 35)],
  max: [draw(0), draw(1, 50), draw(2, 100), light(3, 40)],
  astro_stack: [scale(0, .85), move(1, 0, -.9, 45)],
  moon: [turn(0, -6), light(1, 80)],
  astro_stretch: [draw(1), light(2, 65)],
  channel_align: [move(0, -1.4, .6), move(1, 0, -1), move(2, 1.4, .6)],
  average: [move(0, 0, 1.2), light(1, 45), move(2, 0, -1.2)],
  median: [light(2), light(3, 30), scale(4, 1, 1.2)],
  motion_trail: [draw(0), move(1, 1.4)],
  min: [scale(1, 1, .75, '12px 16px')],
  timeslice: [light(1), draw(2, 55)],
  gradient_blend: [draw(1), light(0, 65)],
  timelapse: [move(1, .7), turn(2, -14)],
  deflicker: [scale(0, 1, .7, '12px 8px'), light(1, 60)],
  panorama: [scale(0, 1.08, 1), move(1, -.9)],
  spin360: [scale(0, .84, 1, '12px 10px'), turn(1, -13, '12px 17px')],
  colmap3d: [turn(0, -5), turn(1, -5), light(2, 60), light(3, 100)],
};

const SVG = 'http://www.w3.org/2000/svg';
const owners = 'button,a[href],[role=tab],[role=menuitem],[role=option]';

export function setupMethodIconMotion(root = document) {
  const active = new Map();
  const restore = (svg, state) => {
    if (active.get(svg) !== state) return;
    active.delete(svg);
    for (const animation of state.animations) animation?.cancel();
    state.group.remove();
    state.use.style.opacity = state.opacity;
    if (state.viewBox === null) svg.removeAttribute('viewBox');
    else svg.setAttribute('viewBox', state.viewBox);
    svg.removeAttribute('data-icon-motion');
  };
  const glyph = owner => [...(owner?.querySelectorAll('svg.icon') || [])].find(svg => {
    const name = svg.querySelector('use')?.getAttribute('href');
    return name?.startsWith('#tool-') && Object.hasOwn(paths, name.slice(6));
  });
  const play = (owner, activation = false) => {
    if (!owner || owner.disabled || owner.getAttribute('aria-disabled') === 'true') return;
    const svg = glyph(owner);
    if (!svg?.getClientRects().length) return;
    if (active.has(svg)) restore(svg, active.get(svg));
    if (reducedMotion() || document.hidden) return;
    const use = svg.querySelector('use'), method = use.getAttribute('href').slice(6);
    const group = document.createElementNS(SVG, 'g');
    group.setAttribute('aria-hidden', 'true');
    // Uppercase M begins an independent path. Relative moves remain with their
    // preceding path so the original drawing is identical after subdivision.
    for (const d of paths[method].split(/(?=M)/).filter(Boolean)) {
      const path = document.createElementNS(SVG, 'path');
      path.setAttribute('d', d);
      group.append(path);
    }
    const state = { group, use, activation, opacity: use.style.opacity, viewBox: svg.getAttribute('viewBox'), animations: [] };
    active.set(svg, state);
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.dataset.iconMotion = activation ? 'activate' : 'inspect';
    use.style.opacity = '0';
    svg.append(group);
    for (const track of METHOD_ICON_MOTION[method]) {
      const path = group.children[track.part];
      if (!path) continue;
      const amount = activation ? 1.2 : 1;
      path.style.transformBox = 'view-box';
      path.style.transformOrigin = track.origin || '12px 12px';
      let frames;
      if (track.draw) {
        const length = path.getTotalLength();
        frames = [{ strokeDasharray: `${length} ${length}`, strokeDashoffset: length * .35 * amount, opacity: .55 },
          { strokeDasharray: `${length} ${length}`, strokeDashoffset: 0, opacity: 1 }];
      } else if (track.light) {
        frames = [{ opacity: 1 }, { opacity: activation ? .32 : .48 }, { opacity: 1 }];
      } else {
        const sx = 1 + ((track.sx ?? 1) - 1) * amount, sy = 1 + ((track.sy ?? 1) - 1) * amount;
        const pose = `translate(${(track.x || 0) * amount}px,${(track.y || 0) * amount}px) rotate(${(track.angle || 0) * amount}deg) scale(${sx},${sy})`;
        frames = [{ transform: 'none' }, { transform: pose }, { transform: 'none' }];
      }
      state.animations.push(animate(path, frames, { duration: activation ? 280 : 340, delay: track.delay || 0 }));
    }
    Promise.all(state.animations.filter(Boolean).map(animation => animation.finished.catch(() => {})))
      .then(() => restore(svg, state));
  };
  const owner = event => event.target.closest?.(owners);
  root.addEventListener('pointerover', event => {
    const target = owner(event);
    if (event.pointerType === 'touch' || target?.contains(event.relatedTarget)) return;
    play(target);
  }, true);
  root.addEventListener('focusin', event => {
    const target = owner(event);
    if (target?.matches(':focus-visible')) play(target);
  }, true);
  root.addEventListener('pointerdown', event => { if (event.button === 0) play(owner(event), true); }, true);
  root.addEventListener('keydown', event => {
    if (!event.repeat && [' ', 'Enter'].includes(event.key) && !event.target.closest('input,textarea,[contenteditable]')) play(owner(event), true);
  }, true);
  root.addEventListener('click', event => {
    const target = owner(event), svg = glyph(target);
    if (svg && active.get(svg)?.activation !== true) play(target, true);
  }, true);
  const settle = () => { for (const [svg, state] of active) restore(svg, state); };
  matchMedia('(prefers-reduced-motion: reduce)').addEventListener('change', settle);
  root.addEventListener('visibilitychange', () => { if (document.hidden) settle(); });
  addEventListener('blur', settle);
  // A task jump can replace its triggering node before its finite track ends.
  root.addEventListener('studio-overlay', settle);
  return settle;
}
