const clamp = value => Math.max(0, Math.min(1, value));

export function filmProgress(unit, index) {
  return clamp((unit - index + .92) / 1.20);
}

export function spaceProgress(distance, viewport, travel) {
  return clamp((distance + viewport * .20) / (travel + viewport * .07));
}

export function turntableFrame(angle, total) {
  const cycle = ((angle % 1) + 1) % 1;
  return Math.min(total - 1, Math.floor(cycle * total));
}
