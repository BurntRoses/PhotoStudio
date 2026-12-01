import { $ } from './controls.js';
import { enter } from './motion.js';
import {openTaskMenu} from './task-menu.js';

// Keep tab nodes and their focus stable as background jobs update.
export class TabStrip {
  constructor(activate) {
    this.root = $('task-tabs'); this.more = $('task-overflow'); this.activate = activate;
    this.more.onclick = () => this.menu ? this.closeMenu() : this.openMenu();
    this.resize = new ResizeObserver(() => this.fit()); this.resize.observe(this.root);
  }
  render(tasks, active, markup) {
    this.tasks = tasks; this.active = active;
    const existing = new Map([...this.root.children].map(el => [el.dataset.task, el]));
    tasks.forEach((task, i) => {
      let el = existing.get(task.id);
      if (!el) { el = document.createElement('div'); el.dataset.task = task.id; el.draggable = true; }
      existing.delete(task.id);
      const content = markup(task);
      if (el._content !== content) {
        const focused = el.contains(document.activeElement) ? document.activeElement.dataset : null;
        el.innerHTML = content; el._content = content;
        if (focused) el.querySelector(focused.close ? '[data-close]' : focused.taskMenu ? '[data-task-menu]' : '[data-activate]')?.focus({preventScroll:true});
      }
      el.className = `task-tab${task.id === active ? ' active' : ''}`;
      if (this.root.children[i] !== el) this.root.insertBefore(el, this.root.children[i] || null);
      if (!el._motionSeen) { el._motionSeen = true; enter(el, 3, { delay: Math.min(i, 4) * 18 }); }
    });
    existing.forEach(el => el.remove()); this.fit();
    const key=JSON.stringify(tasks.map(task=>[task.id,task.name]));
    if(this.menu&&key!==this.menuKey)this.closeMenu();
  }
  fit() {
    if(!this.tasks)return;
    const capacity = Math.max(1, Math.floor(this.root.clientWidth / 136));
    let start = Math.max(0, Math.min(this.start || 0, this.tasks.length - capacity));
    const selected = this.tasks.findIndex(t => t.id === this.active);
    if(selected >= 0 && selected < start) start = selected;
    if(selected >= start + capacity) start = selected - capacity + 1;
    this.start = start;
    [...this.root.children].forEach((el,i) => el.classList.toggle('hidden', i < start || i >= start + capacity));
    this.more.classList.toggle('hidden', this.tasks.length <= capacity);
    this.more.setAttribute('aria-label', `所有任务，${this.tasks.length} 个`);
    this.more.title = `所有任务（${this.tasks.length}）`;
  }
  closeMenu() { this.menu?.(); this.menu = null; this.more.setAttribute('aria-expanded','false'); }
  openMenu() {
    this.closeMenu();
    this.menuKey=JSON.stringify(this.tasks.map(task=>[task.id,task.name]));
    this.menu=openTaskMenu(this.more,this.tasks.map(task=>[task.name,()=>{
      this.activate(task.id);this.root.querySelector(`[data-activate="${task.id}"]`)?.focus({preventScroll:true});
    },{id:task.id,checked:task.id===this.active,user:true}]),{
      className:'tab-overflow-menu',align:'end',onClose:()=>{this.menu=null;},
    });
  }
}
