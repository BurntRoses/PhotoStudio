import { TaskDocuments } from './tasks.js';
import { normalizeToolResult } from './tool-state.js';
import {migrateHistory} from './history.js';
const transientKeys = new Set(['preflight', 'submitting', 'busy', 'checking', 'checkToken', 'previewRevision', 'historyBusy']);
// Serializable document state. Async work always retains its owning task object.
export const freshSettings = (method, schema = []) => ({
  max_edge: method?.id === 'precision_average' ? 0 : 3200,
  fps: 24,
  auto_align: method?.default_registration === true,
  auto_crop: method?.default_registration === true,
  size_match: method?.supports_size_matching !== false && method?.id !== 'precision_average',
  parameters: Object.fromEntries(schema.map((s) => [s.key, s.default])),
});
export class Workspace extends TaskDocuments {
  constructor(saved = {}) {
    super();
    this.version = 5;
    this.serverId = saved.serverId || null;
    this.tasks = (saved.tasks || []).filter(t=>!t.tourPractice);
    for (const t of this.tasks) {
      // Older versions recorded baseline checkpoints as saves. Preserve real
      // documents on migration, but never recreate empty abandoned tabs.
      t.explicitSaved ??= !!(t.savedAt && t.savedCheckpoint?.items?.length);
      t.autoNamed ??= /^任务 \d+$/.test(t.name);
      migrateHistory(t);
    }
    this.tasks = this.tasks.filter(t=>!t.closed || t.explicitSaved || t.runs?.length);
    this.tasks.forEach(normalizeToolResult);
    this.active = saved.active || 'library';
    this.layout = saved.layout || {};
    this.library = saved.library || {};
    this.navigation = saved.navigation || {collapsed:false,groups:{}};
    this.sequence = saved.sequence || this.tasks.length;
    if (!['library','jobs'].includes(this.active) && !this.tasks.some((t) => t.id === this.active && !t.closed))
      this.active = 'library';
  }
  serialize() {
    return JSON.parse(
      JSON.stringify(this, (key, value) =>
        transientKeys.has(key)
          ? undefined
          : value,
      ),
    );
  }
}
let database;
async function db() {
  if (database) return database;
  database = new Promise((resolve, reject) => {
    const r = indexedDB.open('photostudio-workspace', 1);
    r.onupgradeneeded = () => r.result.createObjectStore('state');
    r.onsuccess = () => {
      r.result.onversionchange=()=>{r.result.close();database=null;};
      resolve(r.result);
    };
    r.onerror = () => reject(r.error);
  }).catch(error => { database = null; throw error; });
  return database;
}
export const workspaceKey = (serverId) => serverId ? `workspace:${serverId}` : 'workspace';

// Preserve foreign documents in their original key. A legacy document migrates
// only after the server confirms its asset, batch and run references.
export async function bindWorkspace(saved, serverId, validateLegacy = async () => false) {
  if (!serverId) return new Workspace(saved);
  const matches = saved?.serverId === serverId;
  const legacy = saved && !saved.serverId && await validateLegacy(saved);
  const workspace = new Workspace(matches || legacy ? saved : {});
  workspace.serverId = serverId;
  return workspace;
}
export async function loadWorkspace(serverId, validateLegacy) {
  const d = await db();
  const read = (key) => new Promise((resolve, reject) => {
    const r = d.transaction('state').objectStore('state').get(key);
    r.onsuccess = () => resolve(r.result);
    r.onerror = () => reject(r.error);
  });
  const saved = await read(workspaceKey(serverId));
  return bindWorkspace(saved ?? (serverId ? await read('workspace') : undefined), serverId, validateLegacy);
}
let timer,
  revision = 0,
  pending = Promise.resolve();
async function writeSnapshot(snapshot) {
  const d = await db();
  await new Promise((resolve, reject) => {
    const tx = d.transaction('state', 'readwrite');
    tx.objectStore('state').put(snapshot, workspaceKey(snapshot.serverId));
    tx.oncomplete = resolve;
    tx.onerror = () => reject(tx.error);
    tx.onabort = () => reject(tx.error || new Error('保存中断'));
  });
}
export function saveWorkspace(workspace, onError = () => {}, onSaved = () => {}) {
  const currentRevision = ++revision;
  clearTimeout(timer);
  timer = setTimeout(() => {
    const snapshot = workspace.serialize();
    pending = pending
      .catch(() => {})
      .then(() => writeSnapshot(snapshot))
      .then(() => {
        if (currentRevision === revision) onSaved();
      })
      .catch(onError);
  }, 180);
}

// Close/save actions wait for a committed IndexedDB transaction.
export async function flushWorkspace(workspace){
  clearTimeout(timer);revision++;
  const snapshot=workspace.serialize();
  pending=pending.catch(()=>{}).then(()=>writeSnapshot(snapshot));
  return pending;
}
