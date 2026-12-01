// Exact damped spring integration remains stable across slow and fast frames.
export function springStep(value, velocity, target, seconds, frequency=26, damping=.88) {
  const offset=value-target, decay=Math.exp(-damping*frequency*seconds);
  const omega=frequency*Math.sqrt(1-damping*damping);
  const cosine=Math.cos(omega*seconds),sine=Math.sin(omega*seconds);
  const b=(velocity+damping*frequency*offset)/omega;
  return {value:target+decay*(offset*cosine+b*sine),velocity:decay*(velocity*cosine-(damping*frequency*b+omega*offset)*sine)};
}
