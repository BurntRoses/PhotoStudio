const gridWidth = 48;
const gridHeight = 56;
const blockSize = gridWidth * gridHeight * 4;

export async function readTurntableMotion(url, signal) {
  const response = await fetch(url, { signal });
  if (!response.ok) throw new Error('Motion field unavailable');
  let buffer = await response.arrayBuffer();
  const header = new Uint8Array(buffer, 0, 2);
  if (header[0] === 31 && header[1] === 139) {
    const stream = new Blob([buffer]).stream().pipeThrough(new DecompressionStream('gzip'));
    buffer = await new Response(stream).arrayBuffer();
  }
  if (buffer.byteLength !== blockSize * 36) throw new Error('Invalid motion field');
  return new Uint8Array(buffer);
}

export function createTurntableMotion(canvas, motion) {
  const gl = canvas.getContext('webgl', { alpha: false, antialias: false, depth: false });
  if (!gl) return null;
  const program = gl.createProgram();
  for (const [kind, source] of [
    [gl.VERTEX_SHADER, `
      attribute vec2 vertex;
      varying vec2 uv;
      void main() {
        uv = vertex * vec2(0.5, -0.5) + 0.5;
        gl_Position = vec4(vertex, 0.0, 1.0);
      }`],
    [gl.FRAGMENT_SHADER, `
      precision mediump float;
      varying vec2 uv;
      uniform sampler2D firstPhoto;
      uniform sampler2D secondPhoto;
      uniform sampler2D flow;
      uniform float amount;
      vec4 displacement(vec2 at) {
        return (texture2D(flow, at) * 255.0 - 128.0) / 1024.0;
      }
      void main() {
        vec4 offset = displacement(uv);
        vec2 first = uv - amount * offset.xy;
        vec2 second = uv - (1.0 - amount) * offset.zw;
        first = uv - amount * displacement(first).xy;
        second = uv - (1.0 - amount) * displacement(second).zw;
        vec3 color = mix(texture2D(firstPhoto, first).rgb, texture2D(secondPhoto, second).rgb,
                         smoothstep(0.1, 0.9, amount));
        gl_FragColor = vec4(color, 1.0);
      }`],
  ]) {
    const shader = gl.createShader(kind);
    gl.shaderSource(shader, source);
    gl.compileShader(shader);
    gl.attachShader(program, shader);
    gl.deleteShader(shader);
  }
  gl.linkProgram(program);
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
    gl.deleteProgram(program);
    return null;
  }
  gl.useProgram(program);
  const quad = gl.createBuffer();
  gl.bindBuffer(gl.ARRAY_BUFFER, quad);
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);
  const vertex = gl.getAttribLocation(program, 'vertex');
  gl.enableVertexAttribArray(vertex);
  gl.vertexAttribPointer(vertex, 2, gl.FLOAT, false, 0, 0);
  const textures = ['firstPhoto', 'secondPhoto', 'flow'].map((name, unit) => {
    gl.activeTexture(gl.TEXTURE0 + unit);
    const texture = gl.createTexture();
    gl.bindTexture(gl.TEXTURE_2D, texture);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    gl.uniform1i(gl.getUniformLocation(program, name), unit);
    return texture;
  });
  const amount = gl.getUniformLocation(program, 'amount');
  let previous = -1;
  return {
    draw(index, fraction, first, second) {
      if (gl.isContextLost()) return false;
      if (canvas.width !== first.naturalWidth || canvas.height !== first.naturalHeight) {
        canvas.width = first.naturalWidth;
        canvas.height = first.naturalHeight;
        gl.viewport(0, 0, canvas.width, canvas.height);
      }
      if (index !== previous) {
        const format = [gl.TEXTURE_2D, 0, gl.RGBA];
        gl.activeTexture(gl.TEXTURE0);
        gl.texImage2D(...format, gl.RGBA, gl.UNSIGNED_BYTE, first);
        gl.activeTexture(gl.TEXTURE1);
        gl.texImage2D(...format, gl.RGBA, gl.UNSIGNED_BYTE, second);
        gl.activeTexture(gl.TEXTURE2);
        gl.texImage2D(...format, gridWidth, gridHeight, 0, gl.RGBA, gl.UNSIGNED_BYTE,
                      motion.subarray(index * blockSize, (index + 1) * blockSize));
        previous = index;
      }
      gl.uniform1f(amount, fraction);
      gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
      return true;
    },
    destroy() {
      textures.forEach(texture => gl.deleteTexture(texture));
      gl.deleteBuffer(quad);
      gl.deleteProgram(program);
    },
  };
}
