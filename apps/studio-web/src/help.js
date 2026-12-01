import { $, helpButton, icon } from './controls.js';
import { enter, exitGhost, reducedMotion } from './motion.js';
import {floatingOwner,placeFloating} from './floating.js';
function setupActionHints() {
  const tip=document.createElement('div');tip.className='action-hint hidden';tip.id='action-hint';tip.setAttribute('role','tooltip');document.body.append(tip);
  let owner,timer,title,keyboardNavigation=false,source,pressedAnchor;
  const hide=()=>{
    clearTimeout(timer);timer=null;
    if(!tip.classList.contains('hidden'))tip.classList.add('hidden');
    if(owner){if(title&&!owner.hasAttribute('title'))owner.title=title;
      const described=(owner.getAttribute('aria-describedby')||'').split(/\s+/).filter(id=>id&&id!==tip.id);
      if(described.length)owner.setAttribute('aria-describedby',described.join(' '));else owner.removeAttribute('aria-describedby');}
    owner=null;source=null;title=null;
  };
  const eligible=button=>button?.isConnected&&button.getClientRects().length&&!button.closest('[inert],[aria-hidden=true],.motion-ghost')&&
    !button.disabled&&button.getAttribute('aria-disabled')!=='true'&&button.getAttribute('aria-expanded')!=='true';
  const show=(button,origin)=>{
    if(owner===button&&source===origin)return;hide();
    const text=button?.title||button?.getAttribute('aria-label');
    if(!eligible(button)||!text||button.hasAttribute('data-help'))return;
    owner=button;source=origin;title=button.title;button.removeAttribute('title');
    timer=setTimeout(()=>{
      if(!eligible(button)||(origin==='pointer'?!button.matches(':hover'):document.activeElement!==button))return hide();
      floatingOwner(button).append(tip);tip.textContent=text;tip.classList.remove('hidden');
      placeFloating(tip,button,{align:'center',gap:7});
      const described=new Set((button.getAttribute('aria-describedby')||'').split(/\s+/).filter(Boolean));described.add(tip.id);
      button.setAttribute('aria-describedby',[...described].join(' '));enter(tip,2);
    },450);
  };
  // Match the prescription's Tooltip input distinction: pointer activation and
  // automatic focus transfer never open a hint. Tab navigation remains readable.
  document.addEventListener('pointermove',e=>{
    if(e.pointerType==='touch')return;
    const button=e.target.closest('button');
    if(button!==pressedAnchor)show(button,'pointer');
  });
  document.addEventListener('pointerout',e=>{
    if(pressedAnchor&&!pressedAnchor.contains(e.relatedTarget))pressedAnchor=null;
    if(source==='pointer'&&owner&&!owner.contains(e.relatedTarget))hide();
  });
  document.addEventListener('focusin',e=>{
    const fromKeyboard=keyboardNavigation;keyboardNavigation=false;
    const button=e.target.closest('button');
    if(fromKeyboard&&button?.matches(':focus-visible'))show(button,'keyboard');else hide();
  });
  document.addEventListener('focusout',e=>{if(owner===e.target)hide();});
  document.addEventListener('pointerdown',e=>{pressedAnchor=e.target.closest('button');keyboardNavigation=false;hide();},true);
  document.addEventListener('click',hide,true);
  document.addEventListener('keydown',e=>{keyboardNavigation=e.key==='Tab';hide();},true);
  document.addEventListener('scroll',hide,true);
  document.addEventListener('close',hide,true);document.addEventListener('toggle',hide,true);
  addEventListener('resize',hide);addEventListener('blur',hide);
  document.addEventListener('visibilitychange',()=>{if(document.hidden)hide();});
  document.addEventListener('studio-language',hide);document.addEventListener('studio-overlay',hide);
  new MutationObserver(records=>{
    if(!owner)return;
    if(!owner.isConnected)return hide();
    // Gallery/progress animations elsewhere cannot change this anchor's
    // eligibility. Read its geometry only when it or an ancestor changes.
    const relevant=records.some(record=>record.type==='attributes'&&record.target.contains(owner));
    if(relevant&&(!eligible(owner)||owner.title))hide();
  }).observe(document.body,{subtree:true,childList:true,attributes:true,attributeFilter:['class','hidden','inert','disabled','aria-hidden','aria-expanded','title']});
}
export function setupHelp() {
  setupActionHints();
  const bubble = $('help-bubble');
  let owner = null,
    pinned = false,
    closing;
  const hide = () => {
    clearTimeout(closing);
    if(!bubble.classList.contains('hidden'))bubble.classList.add('hidden');
    owner?.setAttribute('aria-expanded', 'false');
    owner?.removeAttribute('aria-describedby');
    owner = null;
    pinned = false;
  };
  const show = (button, pin = false) => {
    clearTimeout(closing);
    if (pinned && !pin) return;
    if (owner && owner !== button){owner.setAttribute('aria-expanded', 'false');owner.removeAttribute('aria-describedby');}
    owner = button;
    pinned = pin;
    bubble.textContent = button.dataset.help;
    floatingOwner(button).append(bubble);
    bubble.classList.remove('hidden');
    button.setAttribute('aria-describedby', 'help-bubble');
    button.setAttribute('aria-expanded', String(pin));
    placeFloating(bubble,button);enter(bubble,2);
  };
  document.addEventListener('studio-language',hide);
  document.addEventListener('studio-overlay',hide);
  document.addEventListener('scroll',event=>{if(!bubble.contains(event.target))hide();},true);
  addEventListener('resize',hide);
  document.addEventListener('pointerover', (e) => {
    const b = e.target.closest('[data-help]');
    if (b && !pinned) show(b);
  });
  document.addEventListener('pointerout', (e) => {
    if (e.target.closest('[data-help]') && !pinned) closing = setTimeout(hide, 120);
  });
  bubble.onpointerenter = () => clearTimeout(closing);
  bubble.onpointerleave = () => {
    if (!pinned) hide();
  };
  document.addEventListener('focusin', (e) => {
    const b = e.target.closest('[data-help]');
    if (b) show(b);
    else if (!pinned) hide();
  });
  document.addEventListener('click', (e) => {
    const b = e.target.closest('[data-help]');
    if (b) {
      e.preventDefault();
      if (owner === b && pinned) hide();
      else show(b, true);
    } else if (!e.target.closest('#help-bubble')) hide();
  });
  document.addEventListener(
    'keydown',
    (e) => {
      if (e.key === 'Escape' && !bubble.classList.contains('hidden')) {
        hide();
        e.preventDefault();
        e.stopPropagation();
      }
    },
    true,
  );
  document
    .querySelectorAll('[data-explain]')
    .forEach((el) => el.append(helpButton(el.dataset.explain)));
}
export function setupTour({
  library,
  newTask,
  parameters,
  process,
  output,
  onStart,
  onFinish,
  examples,
  exposure,
  curves,
  masks,
  models,
}) {
  const steps = [
    {
      title: '素材库',
      copy: '导入时完成文件检查。同一张照片可加入多个任务，集合用于整理素材。',
      target: library,
      key: '素材库',
      hint: '⌘ / Ctrl O 导入照片',
      icon: 'grid',
    },
    {
      title: '独立任务',
      copy: '每个标签保存独立参数和结果。底部素材条支持星级、标签、筛选与排序。',
      target: newTask,
      key: '任务标签',
      hint: '⌘ / Ctrl T 新建任务',
      icon: 'layers',
    },
    {
      title: '处理与调整',
      copy: '在顶部菜单切换处理阶段，右侧调整参数；影像信息中查看直方图和结果。',
      target: parameters,
      key: '参数面板',
      hint: '问号查看参数帮助 · 双击滑条复位',
      icon: 'settings',
    },
    {
      title: '后台处理',
      copy: '提交后可继续编辑或切换任务。任务中心集中显示进度、历史、取消和重试。',
      target: process,
      key: '后台处理',
      hint: '⌘ / Ctrl ↵ 提交处理',
      icon: 'play',
    },
    {
      title: '结果与导出',
      copy: '拖动分界线对比画面，选择方向或交换两侧。检查后导出结果。',
      target: output,
      key: '结果与导出',
      hint: 'F 适应画布 · 0–5 星级 · \\ 临时对比',
      icon: 'download',
    },
  ];
  steps.splice(3,0,
    {title:'调整曝光',key:'曝光',copy:'在练习任务中拖动曝光滑条，或输入数值。1 EV 对应两倍线性光亮度；双击滑条恢复默认值。',hint:'拖动、输入、方向键 · Esc 取消',icon:'settings',target:exposure,interactive:true},
    {title:'曲线与层次',key:'曲线',copy:'点击曲线添加控制点。拖动改变亮度映射，输入和输出数值可以精调；Delete 删除中间点。',hint:'亮度、RGB 与独立通道分别保存',icon:'settings',target:curves,interactive:true},
    {title:'绘制局部选区',key:'局部',copy:'在照片上拖出渐变选区。红色覆盖显示作用范围，局部曝光、反转和羽化在局部调整中设置。',hint:'拖动创建选区，羽化调整边缘',icon:'settings',target:masks,interactive:true});
  steps.splice(6,0,{title:'可选选区模型',key:'选区模型',copy:'安装模型后可自动选择天空和主体，或点选修正选区。',hint:'可跳过 · 设置中可续传、暂停或卸载',icon:'download',target:models});
  const layer = $('tour-layer'),
    card = $('tour-card'),
    hole = $('tour-mask-hole'),
    ring = $('tour-spotlight');
  let index = -1,
    previous,
    snapshot,
    target,
    rect,
    frame,
    revision = 0,
    active = false;
  const blockers = [...layer.querySelectorAll('.tour-blocker')];
  function holeRect(r) {
    for (const el of [hole, ring])
      for (const [key, value] of Object.entries(r)) el.setAttribute(key, value);
  }
  function shade(r) {
    const x = r?.x || 0,
      y = r?.y || 0,
      w = r?.width || 0,
      h = r?.height || 0;
    const boxes = r
      ? [
          [0, 0, innerWidth, y],
          [0, y, x, h],
          [x + w, y, innerWidth - x - w, h],
          [0, y + h, innerWidth, innerHeight - y - h],
        ]
      : [[0, 0, innerWidth, innerHeight]];
    const shield = $('tour-target-shield');
    shield.hidden = !r || !!steps[index]?.interactive;
    if (r)
      Object.assign(shield.style, {
        left: `${x}px`,
        top: `${y}px`,
        width: `${w}px`,
        height: `${h}px`,
      });
    blockers.forEach((el, i) => {
      const b = boxes[i];
      el.hidden = !b;
      if (b)
        Object.assign(el.style, {
          left: `${b[0]}px`,
          top: `${b[1]}px`,
          width: `${Math.max(0, b[2])}px`,
          height: `${Math.max(0, b[3])}px`,
        });
    });
  }
  function position(immediate = false) {
    if (!active) return;
    if (steps[index]?.interactive && !target?.isConnected) {
      target = steps[index].key === '曲线' ? document.querySelector('.edit-curve') :
        steps[index].key === '曝光' ? document.querySelector('[data-field=exposure]') : $('image-stage');
      target?.classList.add('tour-target');
    }
    let next;
    if (index >= 0 && target?.getClientRects().length) {
      const r = target.getBoundingClientRect(),
        pad = 6;
      const x = Math.max(6, r.left - pad),
        y = Math.max(6, r.top - pad);
      next = {
        x,
        y,
        width: Math.max(0, Math.min(innerWidth - 6, r.right + pad) - x),
        height: Math.max(0, Math.min(innerHeight - 6, r.bottom + pad) - y),
      };
    }
    const photo=$('tour-image-hole'),stage=$('image-stage');
    const visible=steps[index]?.interactive&&steps[index]?.key!=='局部'&&stage.getClientRects().length;
    const pr=visible?stage.getBoundingClientRect():{x:0,y:0,width:0,height:0};
    for(const key of ['x','y','width','height'])photo.setAttribute(key,pr[key]);
    card.classList.toggle('tour-welcome', index < 0);
    card.classList.toggle('tour-no-target', !next);
    const cw = Math.min(index < 0 ? 560 : 366, innerWidth - 24);
    card.style.width = `${cw}px`;
    const ch = card.offsetHeight;
    let x = (innerWidth - cw) / 2,
      y = Math.max(12, (innerHeight - ch) / 2);
    let side = 'center';
    if (next) {
      const gap = 20;
      if (innerWidth <= 620) {
        x = 12;
        y = innerHeight - ch - 14;
        side = 'bottom';
      } else if (next.x >= cw + gap + 12) {
        x = next.x - cw - gap;
        y = next.y;
        side = 'left';
      } else if (innerWidth - next.x - next.width >= cw + gap + 12) {
        x = next.x + next.width + gap;
        y = next.y;
        side = 'right';
      } else if (innerHeight - next.y - next.height > ch + gap + 12) {
        y = next.y + next.height + gap;
        side = 'bottom';
      } else {
        y = next.y - ch - gap;
        side = 'top';
      }
    }
    x = Math.max(12, Math.min(innerWidth - cw - 12, x));
    y = Math.max(12, Math.min(innerHeight - ch - 12, y));
    Object.assign(card.style, {
      left: `${x}px`,
      top: `${y}px`,
      bottom: 'auto',
      right: 'auto',
    });
    card.dataset.side = side;
    layer.classList.toggle('has-spotlight', !!next);
    cancelAnimationFrame(frame);
    if (!next) {
      holeRect({ x: 0, y: 0, width: 0, height: 0 });
      rect = null;
      shade(null);
      return;
    }
    const from = rect || next,
      start = performance.now();
    function tick(now) {
      const t = immediate || reducedMotion() ? 1 : Math.min(1, (now - start) / 260),
        eased = 1 - (1 - t) ** 3;
      rect = Object.fromEntries(
        Object.keys(next).map((k) => [k, from[k] + (next[k] - from[k]) * eased]),
      );
      holeRect(rect);
      shade(rect);
      if (t < 1) frame = requestAnimationFrame(tick);
    }
    frame = requestAnimationFrame(tick);
  }
  function end(action) {
    if (!active) return;
    active = false;
    revision++;
    cancelAnimationFrame(frame);
    exitGhost(card);
    layer.classList.add('hidden');
    document.body.classList.remove('tour-open');
    document.querySelectorAll('.tour-target').forEach((el) => el.classList.remove('tour-target'));
    onFinish?.(snapshot);
    localStorage.setItem('photostudio.onboarded', '1');
    if (previous?.isConnected && previous.getClientRects().length) previous.focus();
    else $('guide-button').focus();
    if (action === 'examples') examples?.();
    else if(action==='complete'&&localStorage.getItem('photostudio.showExamples')!=='false') { import('./controls.js').then(({toast})=>toast('引导完成，试试示例照片',examples,'选择示例')); }
  }
  async function render() {
    const token = ++revision;
    card.setAttribute('aria-busy', 'true');
    document.querySelectorAll('.tour-target').forEach((el) => el.classList.remove('tour-target'));
    $('tour-step').textContent =
      index < 0
        ? '开始使用'
        : `${String(index + 1).padStart(2, '0')} / ${String(steps.length).padStart(2, '0')}`;
    $('tour-title').textContent = index < 0 ? '熟悉工作台' : steps[index].title;
    $('tour-copy').textContent =
      index < 0
        ? '练习导入、处理、曝光、曲线与局部选区。'
        : steps[index].copy;
    $('tour-hint').innerHTML =
      index < 0
        ? `${icon('clock')} 约 2 分钟 · 可跳过`
        : `${icon(steps[index].icon)} ${steps[index].hint}`;
    $('tour-next').textContent =
      index < 0 ? '认识工作台' : index === steps.length - 1 ? '完成' : '下一步';
    $('tour-back').hidden = index < 0;
    $('tour-examples').hidden = localStorage.getItem('photostudio.showExamples')==='false' || (index >= 0 && index !== steps.length - 1);
    $('tour-examples').textContent=index===steps.length-1?'完成并体验示例':'直接体验示例';
    $('tour-art').hidden = index >= 0;
    $('tour-models').classList.toggle('hidden',steps[index]?.key!=='选区模型');
    $('tour-progress').innerHTML = steps
      .map(
        (s, i) =>
          `<button data-step="${i}" aria-label="第 ${i + 1} 步：${s.key}" ${index === i ? 'aria-current="step"' : ''} class="${i < index ? 'complete' : ''}"><span>${i < index ? '✓' : i + 1}</span><b>${s.key}</b></button>`,
      )
      .join('');
    target = index >= 0 ? await steps[index].target() : null;
    if (!active || token !== revision) return;
    target?.classList.add('tour-target');
    await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
    if (!active || token !== revision) return;
    position();
    card.dataset.currentStep = String(index);
    card.setAttribute('aria-busy', 'false');
    enter($('tour-content'), 8);
    $('tour-next').focus();
  }
  function start() {
    if (active) return;
    previous = document.activeElement;
    snapshot = onStart?.();
    index = -1;
    active = true;
    rect = null;
    layer.classList.remove('hidden');
    document.body.classList.add('tour-open');
    enter(card, 10);
    render();
  }
  $('tour-next').onclick = () => {
    if (index === steps.length - 1) end('complete');
    else {
      index++;
      render();
    }
  };
  $('tour-back').onclick = () => {
    index--;
    render();
  };
  $('tour-skip').onclick = () => end();
  $('tour-examples').onclick = () => end('examples');
  $('tour-progress').onclick = (e) => {
    const b = e.target.closest('[data-step]');
    if (b) {
      index = Number(b.dataset.step);
      render();
    }
  };
  // Keep all keyboard input in the guide; global task shortcuts must not submit work.
  document.addEventListener(
    'keydown',
    (e) => {
      if (!active) return;
      if (e.key === 'Escape') {
        // Interactive controls own Esc while practising a gesture or value edit.
        if (steps[index]?.interactive && target?.contains(e.target)) return;
        e.preventDefault();
        e.stopImmediatePropagation();
        end();
        return;
      }
      if (e.key === 'Tab') {
        const focusable = [...card.querySelectorAll('button:not([disabled]),input:not([disabled]),a[href]'),...(steps[index]?.interactive&&target ? [target,...target.querySelectorAll('button:not([disabled]),input:not([disabled]),select:not([disabled]),canvas[tabindex]')] : [])].filter(
            (el) => el.getClientRects().length && el.matches('button,input,select,canvas[tabindex],a[href]'),
          ),
          first = focusable[0],
          last = focusable.at(-1);
        if (
          e.shiftKey &&
          (document.activeElement === first || !focusable.includes(document.activeElement))
        ) {
          e.preventDefault();
          last.focus();
        } else if (
          !e.shiftKey &&
          (document.activeElement === last || !focusable.includes(document.activeElement))
        ) {
          e.preventDefault();
          first.focus();
        }
      }
      const interactive=steps[index]?.interactive&&target?.contains(e.target);
      if(!interactive||((e.metaKey||e.ctrlKey)&&e.key==='Enter')){if(interactive)e.preventDefault();e.stopImmediatePropagation();}
    },
    true,
  );
  document.addEventListener('focusin', (e) => {
    if (active && !card.contains(e.target) && !(steps[index]?.interactive&&target?.contains(e.target))) $('tour-next').focus();
  });
  addEventListener('resize', () => position(true));
  let pendingPosition;
  const schedulePosition=()=>{if(!active)return;cancelAnimationFrame(pendingPosition);pendingPosition=requestAnimationFrame(()=>position(true));};
  document.addEventListener('scroll',schedulePosition,true);
  new MutationObserver(schedulePosition).observe($('photo-editor'),{childList:true});
  new ResizeObserver(schedulePosition).observe(card);
  $('guide-button').onclick = start;
  if (!localStorage.getItem('photostudio.onboarded')) start();
  return { start, end };
}
