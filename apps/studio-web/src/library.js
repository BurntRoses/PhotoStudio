import { endpoints } from './api.js';
import { $, escapeHTML, icon, toast, askName } from './controls.js';
import {recordChange,pendingChange,finishHistory,taskHistory} from './history.js';
import { formatBytes, metadataRows, renderAssetGrid, updateMarkup, updateText, updateAttribute, updateAssetSelection } from './library-view.js';
import { enter } from './motion.js';
import { mountFormatFilter } from './vendor/prescription-ui.js';
export { formatBytes, metadataRows } from './library-view.js';
export class Library {
  constructor(workspace, { changed, createTask, appendTask, importFiles }) {
    this.workspace = workspace;
    this.historyOwner=workspace.library;
    this.changed = changed;
    this.createTask = createTask;
    this.appendTask = appendTask;
    this.importFiles = importFiles;
    this.query = {
      q: '',
      format: '',
      collection: '',
      trash: false,
      sort: 'newest',
      offset: 0,
      limit: 60,
      ...workspace.library.query,
    };
    this.selected = new Set();
    this.items = [];
    this.collections = [];
    this.generation = 0;
    $('collections').onclick = e => {
      const button = e.target.closest('[data-collection]');
      if (button) this.scope(button.dataset.collection);
    };
    $('library-undo').onclick=()=>this.undo();$('library-redo').onclick=()=>this.undo(true);this.historyControls();
    $('asset-search').value = this.query.q;
    this.query.direction ||= ['oldest','name'].includes(this.query.sort)?'asc':'desc';
    if(this.query.sort==='oldest')this.query.sort='newest';
    $('asset-sort').value = this.query.sort;
    let debounce;
    const refresh = () => {
      this.query.offset = 0;
      this.selected.clear();
      this.refresh();
    };
    $('asset-search').oninput = (e) => {
      if(this.workspace.library.section==='examples'){
        this.sampleSearch=e.target.value;document.dispatchEvent(new Event('studio-sample-search'));return;
      }
      this.query.q = e.target.value;
      clearTimeout(debounce);
      debounce = setTimeout(refresh, 180);
    };
    this.formatFilter=mountFormatFilter($('asset-format-host'),values=>{
      this.query.format=values.join(',');this.formatFilter.render(values);refresh();
    });
    this.formatFilter.render(this.query.format.split(',').filter(Boolean));
    $('asset-sort').onchange = (e) => {
      this.query.sort = e.target.value;
      refresh();
    };
    this.sortDirection=()=>{
      const descending=this.query.direction==='desc',button=$('asset-sort-direction');
      button.setAttribute('aria-pressed',String(descending));button.setAttribute('aria-label',descending?'降序':'升序');
      button.title=descending?'降序':'升序';button.classList.toggle('ascending',!descending);
    };
    this.sortDirection();
    $('asset-sort-direction').onclick=()=>{this.query.direction=this.query.direction==='asc'?'desc':'asc';this.sortDirection();refresh();};
    document
      .querySelectorAll('[data-library-scope]')
      .forEach((b) => (b.onclick = () => this.scope(b.dataset.libraryScope)));
    $('asset-previous').onclick = () => {
      this.query.offset = Math.max(0, this.query.offset - 60);
      this.refresh();
    };
    $('asset-next').onclick = () => {
      this.query.offset += 60;
      this.refresh();
    };
    $('select-assets').onchange = (e) => {
      for (const a of this.items)
        if (e.target.checked) this.selected.add(a.id);
        else this.selected.delete(a.id);
      this.selection();
    };
    $('asset-grid').onclick = (e) => {
      if (this.loading) return;
      const card = e.target.closest('[data-asset-id]');
      if (!card) return;
      const id = card.dataset.assetId;
      if (e.target.matches('input')) {
        e.target.checked ? this.selected.add(id) : this.selected.delete(id);
      } else {
        if (e.shiftKey && this.anchor) {
          const start = this.items.findIndex((a) => a.id === this.anchor),
            end = this.items.findIndex((a) => a.id === id);
          if (start >= 0)
            for (const a of this.items.slice(Math.min(start, end), Math.max(start, end) + 1))
              this.selected.add(a.id);
          else {
            this.selected.clear();
            this.selected.add(id);
          }
        } else if (e.metaKey || e.ctrlKey) {
          this.selected.has(id) ? this.selected.delete(id) : this.selected.add(id);
        } else {
          this.selected.clear();
          this.selected.add(id);
        }
        this.anchor = id;
      }
      this.selection();
      this.detail(id);
    };
    $('asset-grid').ondblclick = (e) => {
      const card = e.target.closest('[data-asset-id]');
      if (card && !this.query.trash) this.createTask([card.dataset.assetId]);
    };
    $('create-from-assets').onclick = () => this.createTask([...this.selected]);
    $('add-to-task').onchange = async (e) => {
      const id = e.target.value;
      e.target.value = '';
      if (id) await this.appendTask(id, [...this.selected]);
    };
    $('add-to-collection').onchange = async (e) => {
      const id = e.target.value;
      e.target.value = '';
      if (!id) return;
      await this.safe(async () => {
        await endpoints.collectionMembers(id, [...this.selected]);
        toast('已加入集合');
        await this.refresh();
      });
    };
    $('remove-from-collection').onclick = () =>
      this.safe(async () => {
        const ids = [...this.selected],
          collection = this.query.collection;
        await endpoints.collectionMembers(collection, ids, true);
        this.selected.clear();
        await this.refresh();
        toast(
          '已移出集合',
          () =>
            this.safe(async () => {
              await endpoints.collectionMembers(collection, ids);
              await this.refresh();
            }),
          '撤销',
        );
      });
    $('trash-assets').onclick = () => this.trash(true);
    $('restore-assets').onclick = () => this.trash(false);
    $('new-collection').onclick = () =>
      this.safe(async () => {
        const name = await askName('新建集合');
        if (!name) return;
        const c = await endpoints.createCollection(name);
        this.scope(c.id);
      });
    $('rename-collection').onclick = () =>
      this.safe(async () => {
        const c = this.collections.find((c) => c.id === this.query.collection),
          name = await askName('重命名集合', c?.name);
        if (name) {
          await endpoints.renameCollection(c.id, name);
          await this.refresh();
        }
      });
    $('delete-collection').onclick = () =>
      this.safe(async () => {
        await endpoints.deleteCollection(this.query.collection);
        await this.scope('all');
        toast('集合已删除，素材仍在素材库中');
      });
    $('library-import').onclick = () => $('file-input').click();
    const details=document.querySelector('.asset-details'),detailsButton=$('asset-details-button');
    this.setDetailsOpen=(open,restore=false)=>{
      details.classList.toggle('details-open',open);updateAttribute(detailsButton,'aria-expanded',open);
      if(open)$('close-asset-detail').focus({preventScroll:true});
      else if(restore&&!detailsButton.disabled)detailsButton.focus({preventScroll:true});
    };
    detailsButton.onclick=()=>this.setDetailsOpen(!details.classList.contains('details-open'));
    $('close-asset-detail').onclick=()=>this.setDetailsOpen(false,true);
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape'&&!e.defaultPrevented&&details.classList.contains('details-open')){
        this.setDetailsOpen(false,true);e.preventDefault();
      }
    });
    $('thumbnail-size').value = workspace.library.size || 158;
    $('thumbnail-size').oninput = (e) => {
      workspace.library.size = e.target.value;
      this.view();
    };
    $('grid-view').onclick = () => {
      workspace.library.view = 'grid';
      this.view();
    };
    $('list-view').onclick = () => {
      workspace.library.view = 'list';
      this.view();
    };
    this.view();
    this.renderSection();
    const drop = $('library-page');
    drop.ondragover = (e) => {
      if (e.dataTransfer.types.includes('Files')) {
        e.preventDefault();
        drop.classList.add('dragging');
      }
    };
    drop.ondragleave = (e) => {
      if (!drop.contains(e.relatedTarget)) drop.classList.remove('dragging');
    };
    drop.ondrop = (e) => {
      e.preventDefault();
      drop.classList.remove('dragging');
      this.importFiles([...e.dataTransfer.files]);
    };
  }
  async safe(action) {
    try {
      await action();
    } catch (e) {
      toast(e.message);
    }
  }
  view() {
    const size=$('thumbnail-size');size.style.setProperty('--range-fill',`${100*(Number(size.value)-Number(size.min))/(Number(size.max)-Number(size.min))}%`);
    const list = this.workspace.library.view === 'list';
    $('asset-grid').classList.toggle('asset-list', list);
    $('asset-grid').style.setProperty('--thumb-size', `${this.workspace.library.size || 158}px`);
    $('example-cards').classList.toggle('example-list',list);
    $('example-cards').style.setProperty('--sample-size',`${Number(this.workspace.library.size||158)*2}px`);
    $('grid-view').setAttribute('aria-pressed', String(!list));
    $('list-view').setAttribute('aria-pressed', String(list));
    this.changed();
  }
  async scope(id) {
    if(id==='examples'){
      this.workspace.library.section='examples';
      $('asset-search').value=this.sampleSearch||'';
      this.setDetailsOpen(false);
      this.renderSection();this.changed();return;
    }
    this.workspace.library.section='assets';
    this.setDetailsOpen(false);
    $('asset-search').value=this.query.q;
    this.query.collection = ['all', 'trash'].includes(id) ? '' : id;
    this.query.trash = id === 'trash';
    this.query.offset = 0;
    this.selected.clear();
    this.renderSection();
    await this.refresh();
  }
  renderSection(){
    const examples=this.workspace.library.section==='examples',next=examples?'examples-page':'library-assets';
    const changed=$(next).classList.contains('hidden');
    $('examples-page').classList.toggle('hidden',!examples);
    $('library-assets').classList.toggle('hidden',examples);
    $('library-title').toggleAttribute('data-user-content',!examples&&!!this.query.collection);
    updateText($('library-title'),examples?'示例照片':this.query.trash?'回收站':this.collections.find(c=>c.id===this.query.collection)?.name||'全部素材');
    $('rename-collection').classList.toggle('hidden',examples||!this.query.collection);
    $('delete-collection').classList.toggle('hidden',examples||!this.query.collection);
    if(!examples)updateText($('asset-summary'),`${this.total||0} 项素材`);
    document.querySelector('.library-select-all').classList.toggle('hidden',examples);
    document.querySelector('.library-pagination').classList.toggle('hidden',examples);
    $('asset-format-host').classList.toggle('hidden',examples);
    $('asset-sort').classList.toggle('hidden',examples);
    $('asset-sort-direction').classList.toggle('hidden',examples);
    $('sample-method-filter').classList.toggle('hidden',!examples);
    $('refresh-examples').classList.toggle('hidden',!examples);
    $('asset-search').placeholder=examples?'搜索示例':'搜索文件名';
    document.querySelectorAll('[data-library-scope],[data-collection]').forEach(button=>{
      const id=button.dataset.libraryScope;
      const selected=id==='examples'?examples:!examples&&(id?!this.query.collection&&(id==='trash')===this.query.trash:button.dataset.collection===this.query.collection);
      button.classList.toggle('active',selected);
      if(selected)updateAttribute(button,'aria-current','page');else button.removeAttribute('aria-current');
    });
    if(changed){document.dispatchEvent(new Event('studio-overlay'));enter($(next),3);document.dispatchEvent(new Event('studio-library-section'));}
  }
  async refresh() {
    const generation = ++this.generation;
    this.refreshController?.abort();
    const controller = new AbortController();
    this.refreshController = controller;
    this.loading = true;
    $('select-assets').disabled = true;
    $('asset-grid').setAttribute('aria-busy', 'true');
    this.selection();
    this.workspace.library.query = this.query;
    this.changed();
    try {
      const [data, collections] = await Promise.all([
        endpoints.assets(this.query, { signal: controller.signal }),
        endpoints.collections({ signal: controller.signal }),
      ]);
      if (generation !== this.generation) return;
      this.collections = collections.items;
      this.items = data.items;
      this.total = data.total;
      if (this.query.offset && this.query.offset >= data.total) {
        this.query.offset = Math.max(0, Math.floor((data.total - 1) / 60) * 60);
        return this.refresh();
      }
      updateMarkup($('collections'), collections.items
        .map(
          (c) =>
            `<button class="library-scope ${this.query.collection === c.id ? 'active' : ''}" data-collection="${c.id}">${icon('layers')}<span data-user-content>${escapeHTML(c.name)}</span><small>${c.count}</small></button>`,
        )
        .join(''));
      this.renderSection();
      $('trash-explanation').classList.toggle('hidden',!this.query.trash);
      if (!this.query.trash && !this.query.collection && !this.query.q && !this.query.format)
        updateText($('library-total'),data.total);
      renderAssetGrid($('asset-grid'), this.items);
      $('library-empty').classList.toggle('hidden', !!data.total);
      updateText($('library-empty').querySelector('h2'),this.query.trash
        ? '回收站为空'
        : this.query.q || this.query.collection || this.query.format
          ? '没有符合条件的素材'
          : '添加第一组照片');
      $('asset-previous').disabled = !this.query.offset;
      $('asset-next').disabled = this.query.offset + 60 >= data.total;
      updateText($('asset-page'),`${Math.floor(this.query.offset / 60) + 1} / ${Math.max(1, Math.ceil(data.total / 60))}`);
      this.loading = false;
      $('select-assets').disabled = false;
      $('asset-grid').setAttribute('aria-busy', 'false');
      $('asset-scroll').scrollTop = 0;
      this.selection();
      this.taskOptions();
    } catch (e) {
      if (generation === this.generation) {
        this.loading = false;
        $('select-assets').disabled = false;
        $('asset-grid').setAttribute('aria-busy', 'false');
        this.selection();
        if(this.workspace.library.section!=='examples')updateText($('asset-summary'),e.message);
        toast(e.message);
      }
    } finally {
      if (this.refreshController === controller) this.refreshController = null;
    }
  }
  taskOptions() {
    const value = $('add-to-task');
    updateMarkup(value,
      '<option value="">添加到任务…</option>' +
      this.workspace.tasks
        .filter((t) => !t.closed)
        .map((t) => `<option data-user-content value="${t.id}">${escapeHTML(t.name)}</option>`)
        .join(''));
  }
  selection() {
    const count = this.selected.size;
    document.querySelector('.asset-actions').classList.toggle('has-selection',count>0);
    for (const card of $('asset-grid').children) {
      const active = this.selected.has(card.dataset.assetId);
      updateAssetSelection(card,active);
    }
    const detailsButton=$('asset-details-button');
    if(detailsButton.disabled!==!count)detailsButton.disabled=!count;
    if(!count)this.setDetailsOpen(false);
    updateText($('selection-count'),count ? `已选择 ${count} 项` : '未选择素材');
    const pageCount = this.items.filter((i) => this.selected.has(i.id)).length;
    $('select-assets').checked = !!this.items.length && pageCount === this.items.length;
    $('select-assets').indeterminate = pageCount > 0 && pageCount < this.items.length;
    for (const id of [
      'create-from-assets',
      'add-to-task',
      'add-to-collection',
      'trash-assets',
      'restore-assets',
      'remove-from-collection',
    ]){
      const control=$(id),disabled=!count||this.loading;
      if(control.disabled!==disabled)control.disabled=disabled;
    }
    for (const id of ['create-from-assets', 'add-to-task', 'add-to-collection', 'trash-assets'])
      $(id).classList.toggle('hidden', this.query.trash);
    $('restore-assets').classList.toggle('hidden', !this.query.trash);
    $('remove-from-collection').classList.toggle(
      'hidden',
      !this.query.collection || this.query.trash,
    );
    updateMarkup($('add-to-collection'),
      '<option value="">加入集合…</option>' +
      this.collections
        .map((c) => `<option data-user-content value="${c.id}">${escapeHTML(c.name)}</option>`)
        .join(''));
  }
  async detail(id) {
    const generation = (this.detailGeneration = (this.detailGeneration || 0) + 1);
    $('asset-detail').innerHTML = '<p class="soft">正在读取照片信息…</p>';
    try {
      const a = await endpoints.asset(id);
      if (generation !== this.detailGeneration) return;
      $('asset-detail').innerHTML =
        `<img class="detail-preview" src="${endpoints.assetPreview(id)}" alt=""><dl>${metadataRows(a)}</dl>` +
        (a.attribution
          ? `<div class="asset-credit">${escapeHTML(a.attribution.title)}<br>${escapeHTML(a.attribution.author)} · <a href="${escapeHTML(a.attribution.license_url)}" target="_blank" rel="noopener">${escapeHTML(a.attribution.license)}</a><br><a href="${escapeHTML(a.attribution.source)}" target="_blank" rel="noopener">查看原始来源</a></div>`
          : '');
    } catch (e) {
      if (generation === this.detailGeneration) $('asset-detail').textContent = e.message;
    }
  }
  async trash(trashed) {
    await this.safe(async () => {
      const ids = [...this.selected];
      await endpoints.trashAssets(ids, trashed);
      recordChange(this.historyOwner,'trash',{ids,trashed:!trashed},{ids,trashed},'图库回收站');
      const entry=pendingChange(this.historyOwner);this.historyControls();
      this.selected.clear();
      await this.refresh();
      toast(
        trashed ? '已移到回收站' : '已恢复素材',
        () =>
          pendingChange(this.historyOwner)===entry?this.undo():toast('请使用撤销逐步恢复'),
        '撤销',
      );
    });
  }
  historyControls(){const history=taskHistory(this.historyOwner);$('library-undo').disabled=this.historyBusy||!history.past.length;$('library-redo').disabled=this.historyBusy||!history.future.length;}
  async undo(redo=false){
    const entry=pendingChange(this.historyOwner,redo);if(!entry||this.historyBusy)return;
    this.historyBusy=true;this.historyControls();
    try{const value=redo?entry.after:entry.before;await endpoints.trashAssets(value.ids,value.trashed);finishHistory(this.historyOwner,entry,redo);this.selected.clear();await this.refresh();this.changed();}
    catch(e){toast(e.message);}finally{this.historyBusy=false;this.historyControls();}
  }
}
