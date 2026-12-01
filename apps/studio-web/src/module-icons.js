// Original 24-unit line icons. Shared stroke, corner and optical scale.
export const MODULE_PATHS = {
  develop: 'M4 6h16M4 12h16M4 18h16M8 3v6m8 0v6M9 15v6',
  photo_cull: 'M3 4h13v16H3zM17 8l2 2 3-4M6 15l3-4 4 5',
  frame_select: 'M3 5h18v14H3zM7 5v14m10-14v14M3 9h4m-4 6h4M17 9h4m-4 6h4m-11-6 4 3-4 3z',
  hdr_fusion: 'M3 4h18v16H3zM8 4v16m8-16v16M5 10v4m5-2h4m-2-2v4m6-2h2',
  focus: 'M8 3H3v5m13-5h5v5M8 21H3v-5m13 5h5v-5M8 12a4 4 0 1 0 8 0 4 4 0 1 0-8 0M12 10v4m-2-2h4',
  denoise: 'M3 6h2m3 0h2m3 0h2m3 0h3M3 10h2m3 0h2m3 0h8M3 14h2m3 0h13M3 18h18',
  precision_average: 'M4 4h16v16H4zM8 4v16m8-16v16M4 8h16M4 16h16m-8-7v6m-3-3h6',
  clahe: 'M3 20h18M5 17v-3m4 3V9m4 8V5m4 12V8m4 9V3',
  deblur: 'M3 8h6m-6 4h4m-4 4h6M15 4l6 8-6 8-6-8zM15 8v8',
  super_resolution: 'M3 10V3h7m4 0h7v7M3 14v7h7m4 0h7v-7M8 12h8m-4-4v8',
  max: 'M3 18A15 15 0 0 1 18 3M7 20A13 13 0 0 1 20 7M12 21a9 9 0 0 1 9-9M4 3v4M2 5h4',
  astro_stack: 'm12 3 2 6 6 2-6 2-2 6-2-6-6-2 6-2zM4 18l8 4 8-4',
  moon: 'M16 3a9 9 0 1 0 5 12 8 8 0 0 1-5-12M7 10h1m1 6h1',
  astro_stretch: 'M3 20h18M4 18c10 0 5-14 16-14M6 3v4M4 5h4',
  channel_align: 'M3 7h10v10H3zM7 4h10v10M11 10h10v10H11z',
  average: 'M3 6c3-4 6 4 9 0s6 4 9 0M3 12c3-4 6 4 9 0s6 4 9 0M3 18c3-4 6 4 9 0s6 4 9 0',
  median: 'M3 5h18M3 19h18M5 8h4v8H5zM15 8h4v8h-4zM11 10h2v4h-2z',
  motion_trail: 'M3 7h6m-7 5h5m-4 5h6M12 12a5 5 0 1 0 10 0 5 5 0 1 0-10 0',
  min: 'M3 4h18v16H3zM7 8v8m5-5v5m5-2v2',
  timeslice: 'M3 4h18v16H3zM8 4v16m4-16v16m4-16v16M3 15l5-3 4 2 4-5 5-2',
  gradient_blend: 'M3 4h18v16H3zM7 4v16m4-16v16m3-16v16m2-16v16m2-16v16',
  timelapse: 'M3 7h12v14H3zM7 11l5 3-5 3zM10 3a9 9 0 0 1 11 9M16 4v4h4',
  deflicker: 'M2 8h3l2-4 3 8 3-8 3 8 3-4h3M3 18h18',
  panorama: 'M3 5c6 3 12 3 18 0v14c-6-3-12-3-18 0zM7 14l3-4 4 5 3-3 4 4',
  spin360: 'M8 5h8v10H8zM5 12c-6 6 1 10 7 10s13-4 7-10M3 12v5h5',
  colmap3d: 'm12 3 8 5v9l-8 5-8-5V8zM4 8l8 5 8-5m-8 5v9M8 6l8 14M4 13h16',
};
export function setupModuleIcons() {
  const svg=document.querySelector('.svg-definitions');
  for(const [id,path] of Object.entries(MODULE_PATHS)) {
    const symbol=document.createElementNS('http://www.w3.org/2000/svg','symbol');symbol.id=`tool-${id}`;symbol.setAttribute('viewBox','0 0 24 24');
    const p=document.createElementNS(symbol.namespaceURI,'path');p.setAttribute('d',path);symbol.append(p);svg.append(symbol);
  }
  document.querySelectorAll('[data-quick-method] use').forEach(use=>use.setAttribute('href',`#tool-${use.closest('[data-quick-method]').dataset.quickMethod}`));
}
