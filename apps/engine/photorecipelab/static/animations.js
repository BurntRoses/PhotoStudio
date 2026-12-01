(() => {
  const reduced = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const svgNS = 'http://www.w3.org/2000/svg';
  const clamp = v => Math.max(0, Math.min(1, v));
  const ease = t => t < .5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2;
  const make = (name, attrs = {}, text = '') => {
    const el = document.createElementNS(svgNS, name);
    for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
    if (text) el.textContent = text;
    return el;
  };
  function sceneRoot(host) {
    host.innerHTML = '';
    const svg = make('svg', { viewBox: '0 0 1000 600', preserveAspectRatio: 'xMidYMid slice' });
    host.append(svg);
    return svg;
  }
  function line(svg, x1, y1, x2, y2, color = '#88d0c7', width = 2, opacity = 1) {
    svg.append(make('line', { x1, y1, x2, y2, stroke: color, 'stroke-width': width, 'stroke-linecap': 'round', opacity }));
  }
  function rect(svg, x, y, w, h, fill, rx = 0, opacity = 1, stroke = '') {
    const attrs = { x, y, width: w, height: h, fill, rx, opacity };
    if (stroke) attrs.stroke = stroke;
    svg.append(make('rect', attrs));
  }
  function circle(svg, cx, cy, r, fill, opacity = 1, stroke = '') {
    const attrs = { cx, cy, r, fill, opacity };
    if (stroke) attrs.stroke = stroke;
    svg.append(make('circle', attrs));
  }
  function text(svg, x, y, s, size = 18, color = '#dbe8ea', opacity = .9, anchor = 'start') {
    svg.append(make('text', { x, y, fill: color, 'font-size': size, 'font-family': 'Inter,system-ui,sans-serif', opacity, 'text-anchor': anchor } , s));
  }
  function base(svg, title) {
    rect(svg, 0, 0, 1000, 600, '#0f161a');
    rect(svg, 28, 28, 944, 544, '#121b20', 26, 1, '#203139');
    for (let i = 0; i < 12; i++) line(svg, 72 + i * 72, 92, 72 + i * 72, 510, '#1d2b31', 1, .7);
    for (let i = 0; i < 6; i++) line(svg, 72, 92 + i * 70, 928, 92 + i * 70, '#1d2b31', 1, .7);
    text(svg, 78, 78, title, 16, '#89d1c9', .9);
  }
  function scene_hdr(svg, t) {
    base(svg, 'Exposure Alignment / Merge');
    const shifts = [-26, 0, 24];
    const expo = ['#3d6270', '#7db6bb', '#e3d1a3'];
    shifts.forEach((sx, i) => {
      rect(svg, 110 + i * 190, 140, 180, 210, '#0c1216', 22, 1, '#28414a');
      rect(svg, 135 + i * 190 + sx * (1 - ease(t)), 165, 128, 128, expo[i], 64, .85);
      rect(svg, 165 + i * 190 + sx * (1 - ease(t)), 225, 68, 38, '#0f161a', 16, .85);
      text(svg, 200 + i * 190, 382, ['-2 EV', '0 EV', '+2 EV'][i], 14, '#b0c2c7', .9, 'middle');
      if (i < 2) line(svg, 304 + i * 190, 245, 362 + i * 190, 245, '#4f6971', 3, .8);
    });
    rect(svg, 680, 170, 210, 170, '#0c1216', 26, 1, '#2b4650');
    const m = ease(t);
    rect(svg, 713, 196, 144, 112, `rgb(${Math.round(90 + 120 * m)},${Math.round(138 + 60 * m)},${Math.round(143 + 20 * m)})`, 56, .95);
    rect(svg, 750, 244, 70, 40, '#0f161a', 18, .9);
    text(svg, 784, 382, '融合结果', 14, '#d7e3e5', .95, 'middle');
  }
  function scene_focus(svg, t) {
    base(svg, 'Focus Sweep / Selection');
    rect(svg, 124, 126, 300, 310, '#0c1216', 24, 1, '#29414b');
    const focusY = 165 + ease(t) * 180;
    for (let i = 0; i < 6; i++) {
      const y = 155 + i * 44;
      rect(svg, 180, y, 180, 24, i === Math.round(ease(t) * 5) ? '#89d1c9' : '#415d68', 12, i === Math.round(ease(t) * 5) ? .92 : .32);
    }
    line(svg, 150, focusY, 398, focusY, '#f2d9a6', 3, .85);
    rect(svg, 520, 140, 340, 280, '#0c1216', 24, 1, '#29414b');
    for (let i = 0; i < 6; i++) rect(svg, 570, 165 + i * 34, 240, 22, '#89d1c9', 11, .2 + (i / 7));
    text(svg, 694, 454, '清晰区域融合', 14, '#dbe8ea', .9, 'middle');
  }
  function scene_moon(svg, t) {
    base(svg, 'Frame Ranking / Translation Alignment / Stack');
    for (let i = 0; i < 4; i++) {
      rect(svg, 96 + i * 122, 160, 92, 92, '#0c1216', 18, 1, '#28414a');
      circle(svg, 142 + i * 122 + (1 - ease(t)) * (i % 2 ? 18 : -14), 206 + (1 - ease(t)) * (i % 2 ? -8 : 12), 26, '#d7d8df', .92);
      circle(svg, 136 + i * 122, 198, 6, '#8f9098', .65);
      circle(svg, 151 + i * 122, 214, 4, '#8f9098', .55);
    }
    rect(svg, 640, 146, 230, 230, '#0c1216', 26, 1, '#28414a');
    circle(svg, 755, 262, 82, '#d7d8df', .96);
    circle(svg, 737, 240, 18, '#8f9098', .62);
    circle(svg, 776, 274, 11, '#8f9098', .48);
    circle(svg, 724, 286, 8, '#8f9098', .55);
    text(svg, 755, 414, '平均堆栈输出', 14, '#dbe8ea', .9, 'middle');
  }
  function scene_median(svg, t) {
    base(svg, 'Temporal Median / Stable Background');
    rect(svg, 120, 140, 760, 280, '#0c1216', 26, 1, '#28414a');
    rect(svg, 210, 200, 370, 130, '#587785', 18, .85); rect(svg, 600, 160, 90, 220, '#3a5059', 12, .95); rect(svg, 720, 220, 55, 160, '#49616b', 12, .9);
    for (let i = 0; i < 7; i++) circle(svg, 185 + i * 92 + ((i * 31 + t * 220) % 40), 348 - (i % 2) * 32, 11, '#efb793', .75);
    rect(svg, 640, 162, 230, 210, '#0f161a', 22, .94, '#33505b');
    rect(svg, 670, 210, 136, 88, '#587785', 14, .95); text(svg, 756, 322, '稳定背景', 14, '#dbe8ea', .9, 'middle');
  }
  function scene_average(svg, t) {
    base(svg, 'Temporal Average / Motion Blur');
    rect(svg, 120, 150, 760, 270, '#0c1216', 24, 1, '#28414a');
    for (let i = 0; i < 20; i++) {
      const y = 190 + i * 10;
      svg.append(make('path', { d: `M180 ${y} C 260 ${y + Math.sin(i + t * 6) * 14}, 360 ${y - Math.cos(i + t * 5) * 10}, 480 ${y} S 720 ${y + Math.sin(i * .8) * 12}, 820 ${y + Math.cos(i + t * 4) * 8}` , fill: 'none', stroke: i % 3 ? '#76adb0' : '#dfeede', 'stroke-width': i % 3 ? 2 : 3, opacity: .15 + i / 32 }));
    }
    text(svg, 500, 454, '时间平均合成', 14, '#dbe8ea', .9, 'middle');
  }
  function scene_max(svg, t) {
    base(svg, 'Lighten Composite / Trails');
    circle(svg, 270, 180, 34, '#d8cfaa', .85);
    for (let i = 0; i < 44; i++) {
      const r = 36 + i * 6, a = i * .28;
      const len = .05 + ease(t) * .34;
      const x1 = 270 + Math.cos(a) * r, y1 = 180 + Math.sin(a) * r;
      const x2 = 270 + Math.cos(a + len) * r, y2 = 180 + Math.sin(a + len) * r;
      line(svg, x1, y1, x2, y2, i % 5 ? '#c0deea' : '#f1d0a1', i % 5 ? 2 : 2.4, .65);
    }
    for (let i = 0; i < 15; i++) line(svg, 620 + i * 18, 420, 620 + i * 18 + ease(t) * 40, 420, '#f6d08e', 3, .8);
    text(svg, 716, 452, '亮值保留', 14, '#dbe8ea', .9, 'middle');
  }
  function scene_panorama(svg, t) {
    base(svg, 'Feature Match / Projection / Stitch');
    const open = 60 * (1 - ease(t));
    [130 - open, 310, 490 + open].forEach((x, i) => {
      rect(svg, x, 150, 220, 240, '#0c1216', 22, 1, '#29414b');
      rect(svg, x + 32, 190, 154, 100, ['#517382', '#6ea0a0', '#c2aa87'][i], 18, .92);
      if (i < 2) rect(svg, x + 172, 170, 30, 190, '#89d1c9', 8, .16);
    });
    rect(svg, 708, 170, 170, 200, '#0c1216', 22, 1, '#29414b');
    rect(svg, 724, 208, 136, 104, '#7da2a3', 18, .92);
    text(svg, 793, 402, '拼接结果', 14, '#dbe8ea', .9, 'middle');
  }
  function scene_timeslice(svg, t) {
    base(svg, 'Time Slice / Multi-time Composite');
    rect(svg, 132, 140, 736, 300, '#0c1216', 24, 1, '#29414b');
    const cols = ['#e6bf98', '#d9c5a5', '#aca58e', '#7e8ca0', '#445875'];
    for (let i = 0; i < 5; i++) rect(svg, 160 + i * 136, 170, 122, 240, cols[i], 0, (i + 1) / 5 <= ease(t) + .2 ? .95 : .18);
    for (let i = 1; i < 5; i++) line(svg, 160 + i * 136, 170, 160 + i * 136, 410, '#f0f3f4', 1, .35);
    text(svg, 500, 468, '多时刻切片合成', 14, '#dbe8ea', .9, 'middle');
  }
  function scene_timelapse(svg, t) {
    base(svg, 'Interval Capture / Video Encode');
    for (let i = 0; i < 6; i++) rect(svg, 110 + i * 120, 170, 90, 90, `rgba(${50 + i * 18},${102 + i * 12},${136 + i * 8},.95)`, 18);
    circle(svg, 154 + ease(t) * 600, 214, 18, '#f1d7a0', .85);
    rect(svg, 286, 332, 430, 14, '#24353c', 7);
    rect(svg, 286, 332, 430 * ease(t), 14, 'url(#grad)', 7);
    text(svg, 500, 392, '序列编码', 14, '#dbe8ea', .9, 'middle');
    const defs = make('defs');
    const lg = make('linearGradient', { id: 'grad', x1: '0', x2: '1' });
    lg.append(make('stop', { offset: '0%', 'stop-color': '#89d1c9' }));
    lg.append(make('stop', { offset: '100%', 'stop-color': '#6aa7ff' })); defs.append(lg); svg.prepend(defs);
  }
  function scene_spin360(svg, t) {
    base(svg, 'Orbit Sequence / Interactive View');
    circle(svg, 500, 420, 180, 'none', 1, '#35515c');
    rect(svg, 420, 188, 160 + Math.cos(t * Math.PI * 2) * 34, 180, '#8fa59a', 30, .95);
    circle(svg, 500, 180, 68, '#98b284', .9);
    for (let i = 0; i < 5; i++) circle(svg, 472 + i * 16, 150 + Math.sin(i + t * 6) * 8, 10, '#b7cb9d', .85);
    circle(svg, 500 + Math.cos(t * Math.PI * 2) * 180, 420 + Math.sin(t * Math.PI * 2) * 36, 8, '#dfeeed', .9);
    text(svg, 500, 474, '角度序列浏览', 14, '#dbe8ea', .9, 'middle');
  }
  function scene_colmap3d(svg, t) {
    base(svg, 'Feature Matching / Camera Pose / Sparse Cloud');
    for (let i = 0; i < 3; i++) {
      const a = t * Math.PI * 2 + i * 2.08, x = 500 + Math.cos(a) * 220, y = 410 + Math.sin(a) * 60;
      rect(svg, x - 18, y - 12, 36, 24, '#89d1c9', 6, .85); line(svg, x, y, 500, 250, '#89d1c9', 1.4, .35);
    }
    for (let i = 0; i < 180; i++) {
      const a = i * .26 + t, r = 30 + (i % 13) * 5, x = 500 + Math.cos(a) * r * 1.55, y = 250 + Math.sin(a * 1.2) * r * .9;
      circle(svg, x, y, 1.5 + (i % 4) * .3, i % 7 ? '#c9e8da' : '#74b8c0', .45 + (i % 5) * .08);
    }
    text(svg, 500, 474, '稀疏点云', 14, '#dbe8ea', .9, 'middle');
  }
  function scene_denoise(svg,t) {
    base(svg,'Robust Temporal Stack / Trimmed Mean');
    for(let i=0;i<7;i++){rect(svg,92+i*103,146,82,192,'#17262d',8,1,'#3b525c');
      for(let j=0;j<16;j++){const y=164+j*10;const x=109+i*103+((i*17+j*31)%49);circle(svg,x,y,1.4+(j%3),j%4?'#89b4bd':'#e5ba91',.25+(1-t)*.5);}}
    rect(svg,365,373,270,65,'#2d5460',12,.6+t*.35);text(svg,500,414,'ROBUST MEAN',23,'#d5eeef',1,'middle');
  }
  function scene_frame_select(svg,t){base(svg,'Frame Quality / Ranking');
    for(let i=0;i<9;i++){let x=92+i*90,sharp=(i*7+3)%9;rect(svg,x,150,70,86,i/9<t?'#345f72':'#28343c',8,.92,'#57717d');
      circle(svg,x+35,192,14,'#a3bec5',.35+sharp*.06);rect(svg,x,265,70,8,'#26373f',3);rect(svg,x,265,Math.min(70,10+sharp*7),8,i/9<t?'#6dbddf':'#7a8991',3);}
    text(svg,500,395,'SHARPNESS SCORE  /  SELECTED FRAMES',19,'#d6ecee',1,'middle');
  }
  function scene_min(svg,t){base(svg,'Minimum Pixel Projection');
    for(let i=0;i<5;i++){let x=124+i*155;rect(svg,x,150,122,200,'#1e323b',13,.95,'#3a5865');circle(svg,x+61,213,26+(i%2)*8,'#caa46c',1-t*.73);}
    line(svg,160,392,830,392,'#71c5d6',3);circle(svg,160+670*t,392,11,'#71c5d6');text(svg,500,445,'DARK PIXEL COMPOSITE',20,'#dcecef',1,'middle');
  }
  function scene_motion_trail(svg,t){base(svg,'Background Difference / Motion Layer');
    rect(svg,90,122,820,328,'#1b2f38',18,1,'#425d66');rect(svg,155,188,690,178,'#365464',12,.9);
    for(let i=0;i<6;i++){let x=145+i*122+Math.sin(t*6+i)*14;circle(svg,x,269,24,'#e5b188',.18+i/9);line(svg,x,293,x,346,'#e5b188',10,.3+i/10);}
    text(svg,500,471,'MOVING SUBJECTS / STATIC BACKGROUND',18,'#d6eaf0',1,'middle');
  }
  function scene_gradient_blend(svg,t){base(svg,'Temporal Gradient / Continuous Mix');
    const shades=['#ddb58b','#baab9c','#869db0','#5e7397','#3a4e6b'];for(let i=0;i<5;i++){let x=105+i*158;rect(svg,x,148,154,250,shades[i],3,.2+(i/4<t?0.7:0.3));}
    line(svg,120,436,875,436,'#9eceeb',2);circle(svg,120+t*755,436,9,'#aedbe7');text(svg,500,480,'DAYLIGHT TRANSITION',18,'#e5edf1',.95,'middle');
  }
  function scene_deflicker(svg,t){base(svg,'Temporal Luminance Stabilization');
    const raw=[],smooth=[];for(let i=0;i<24;i++){let x=105+i*33;raw.push([x,320-130*(i/24)-(((i*13)%7)-3)*11]);smooth.push([x,320-130*(i/24)]);}
    for(let i=0;i<23;i++){line(svg,...raw[i],...raw[i+1],'#d49d77',2,.5);line(svg,...smooth[i],...smooth[i+1],'#74cbdd',3,Math.max(.12,t));}
    text(svg,130,420,'ORIGINAL',15,'#e6b898');text(svg,340,420,'SMOOTHED LUMINANCE',15,'#78c9db');
  }
  function scene_clahe(svg,t){base(svg,'Local Contrast / Adaptive Equalization');
    for(let i=0;i<9;i++){let x=115+i*90,h=55+((i*11)%7)*23;rect(svg,x,388-h,62,h,t>i/9?'#82c7da':'#395967',4,.85);}
    text(svg,500,463,'LOCAL HISTOGRAM REDISTRIBUTION',18,'#d8edf1',1,'middle');
  }
  function scene_astro_stretch(svg,t){base(svg,'Asinh Transfer / Dark Signal Stretch');
    rect(svg,110,139,780,270,'#0a1520',15,1,'#375168');for(let i=0;i<58;i++){let x=130+(i*73)%730,y=168+(i*43)%195;circle(svg,x,y,(i%4+1)*.9,'#e3e5ce',.10+t*.85);}
    circle(svg,528,260,45,'#648daf',.1+t*.5);text(svg,500,452,'NON-LINEAR STRETCH / DISPLAY ONLY',17,'#dcebed',1,'middle');
  }
  function scene_channel_align(svg,t){base(svg,'RGB Registration / Translation');
    const pos=[[430-32*(1-t),274-10*(1-t),'#e56e72'],[430,274,'#65d5a2'],[430+30*(1-t),274+13*(1-t),'#629fec']];
    for(const [x,y,c] of pos){circle(svg,x,y,95,'none',1,c);circle(svg,x,y,7,c,.88);}
    text(svg,500,457,'CHANNEL ALIGNMENT · R / G / B',18,'#d8edee',1,'middle');
  }
  const SCENES = { hdr_fusion: scene_hdr, focus: scene_focus, moon: scene_moon, median: scene_median, average: scene_average, max: scene_max, panorama: scene_panorama, timeslice: scene_timeslice, timelapse: scene_timelapse, spin360: scene_spin360, colmap3d: scene_colmap3d, denoise: scene_denoise, frame_select: scene_frame_select, min: scene_min, motion_trail: scene_motion_trail, gradient_blend: scene_gradient_blend, deflicker: scene_deflicker, clahe: scene_clahe, astro_stretch: scene_astro_stretch, channel_align: scene_channel_align };

  let objects = [], raf = null, last = 0, visible = !document.hidden;
  const io = ('IntersectionObserver' in window) ? new IntersectionObserver(entries => {
    for (const e of entries) {
      const obj = objects.find(o => o.el === e.target);
      if (obj) obj.inView = e.isIntersecting;
    }
  }, { rootMargin: '120px' }) : null;
  function paint(obj) {
    const svg = sceneRoot(obj.el);
    (SCENES[obj.scene] || scene_moon)(svg, clamp(obj.progress));
  }
  function tick(ts) {
    if (!visible) { raf = requestAnimationFrame(tick); return; }
    const dt = last ? Math.min(.18, (ts - last) / 1000) : .05; last = ts;
    for (const obj of objects) {
      if (!obj.inView) continue;
      if (obj.running && !reduced) obj.progress = (obj.progress + dt / (obj.role === 'detail' ? 9 : 10.5)) % 1;
      const frameInterval = obj.role === 'detail' ? 90 : 180;
      if (!obj.dirty && (!obj.running || reduced || ts - obj.lastPaint < frameInterval)) continue;
      paint(obj); obj.dirty = false; obj.lastPaint = ts;
      if (obj.role === 'detail' && typeof obj.onUpdate === 'function') obj.onUpdate(obj.progress, obj.running);
    }
    raf = requestAnimationFrame(tick);
  }
  function attach(root = document) {
    if (io) objects.forEach(o => { if (!o.el.isConnected) io.unobserve(o.el); });
    objects = objects.filter(o => o.el.isConnected);
    for (const el of root.querySelectorAll('.motion-svg[data-scene], [data-scene].motion-svg')) {
      let obj = objects.find(o => o.el === el);
      if (!obj) {
        obj = { el, scene: el.dataset.scene, role: el.dataset.role || 'card', progress: 0, running: !reduced, inView: true, onUpdate: null, dirty: true, lastPaint: 0 };
        objects.push(obj); if (io) io.observe(el);
      } else { obj.scene = el.dataset.scene; obj.dirty = true; }
      paint(obj);
    }
    if (!raf) raf = requestAnimationFrame(tick);
  }
  function find(el) { return objects.find(o => o.el === el); }
  function setScene(el, name) { const o = find(el); if (o) { o.scene = name; o.progress = 0; o.dirty = true; paint(o); } else { el.dataset.scene = name; attach(el.parentElement || document); } }
  function setProgress(el, p) { const o = find(el); if (o) { o.progress = clamp(p); o.dirty = true; paint(o); } }
  function setPlaying(el, v) { const o = find(el); if (o) { o.running = !!v; o.dirty = true; } }
  function getPlaying(el) { return !!find(el)?.running; }
  function setUpdate(el, fn) { const o = find(el); if (o) o.onUpdate = fn; }
  document.addEventListener('visibilitychange', () => { visible = !document.hidden; last = 0; });
  window.PhotoMotion = { attach, setScene, setProgress, setPlaying, getPlaying, setUpdate, reduced };
})();
