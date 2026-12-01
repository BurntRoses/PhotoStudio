export function histogramData(pixels) {
  const bins = Array.from({length:4}, () => new Uint32Array(256));
  let count=0, shadows=0, highlights=0;
  for(let i=0;i<pixels.length;i+=4) {
    if(pixels[i+3]===0)continue;
    const r=pixels[i],g=pixels[i+1],b=pixels[i+2];
    bins[0][r]++;bins[1][g]++;bins[2][b]++;
    bins[3][Math.round(r*.2126+g*.7152+b*.0722)]++;
    if(r===0||g===0||b===0)shadows++;
    if(r===255||g===255||b===255)highlights++;
    count++;
  }
  return {bins,count,shadows,highlights};
}

// One bounded sample per displayed image. Invalidate on load even when the URL
// is reused; a new edit Blob or source URL also invalidates before its load event.
export class ImageHistogram {
  constructor(createCanvas = () => document.createElement('canvas')) {
    this.createCanvas = createCanvas;
    this.entries = new WeakMap();
  }
  invalidate(image) { this.entries.delete(image); }
  read(image) {
    const source = image.currentSrc || image.src;
    const previous = this.entries.get(image);
    if (previous?.source === source && previous.width === image.naturalWidth &&
        previous.height === image.naturalHeight) return previous.data;
    this.canvas ??= this.createCanvas();
    const canvas = this.canvas;
    const scale = Math.min(256 / image.naturalWidth, 160 / image.naturalHeight);
    const width = Math.max(1, Math.round(image.naturalWidth * scale));
    const height = Math.max(1, Math.round(image.naturalHeight * scale));
    if (canvas.width !== width) canvas.width = width;
    if (canvas.height !== height) canvas.height = height;
    const context = canvas.getContext('2d', { willReadFrequently: true });
    context.clearRect(0, 0, width, height);
    context.drawImage(image, 0, 0, width, height);
    const data = histogramData(context.getImageData(0, 0, width, height).data);
    this.entries.set(image, { source, width: image.naturalWidth, height: image.naturalHeight, data });
    return data;
  }
}
