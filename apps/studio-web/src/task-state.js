import { switchTaskTool } from './tool-state.js';
import { editState } from './edit-state.js';
// Explicit save checkpoints exclude runs: closing a draft never cancels work.
const keys=['name','autoNamed','methodId','drafts','items','skyMask'];
function documentItems(items){return items?.map(({rating,flag,tags,...item})=>item)??null;}
// Reading dirty state needs only a view. Clone at the save boundary, where the
// checkpoint must remain independent of later edits.
function documentState(task) {
  const state = Object.fromEntries(keys.map(key => [key, task[key] ?? null]));
  state.items = documentItems(task.items);
  state.recipe = task.edit?.recipe || null;
  return state;
}
export function documentSnapshot(task){return structuredClone(documentState(task));}
export function saveCheckpoint(task, explicit=true){task.savedCheckpoint=documentSnapshot(task);if(explicit){task.explicitSaved=true;task.savedAt=new Date().toISOString();}}
export const retainedTask = task => !task.tourPractice && (task.explicitSaved === true || task.runs?.length > 0);
export function closeDocument(workspace, task, discard=false) {
  if(discard)task.history={past:[],future:[]};
  if(discard && task.explicitSaved) restoreCheckpoint(task);
  else if(discard && task.runs?.length) {
    const run=task.runs.at(-1), snapshot=run.snapshot;
    if(snapshot){
      task.name=snapshot.taskName;task.methodId=snapshot.toolMethod||snapshot.method;
      task.items=structuredClone(snapshot.items);task.drafts={[task.methodId]:structuredClone(snapshot.settings)};
      task.skyMask=snapshot.settings.astro_options?.sky_mask||null;
      task.batchKey=null;task.preflightKey=null;task.preflight=null;task.checkToken=null;
      task.toolViews={};delete task.edit;
      if(snapshot.settings.edit_recipe)editState(task).recipe=structuredClone(snapshot.settings.edit_recipe);
      task.result=run.info?.result?{data:run.info.result,runId:run.id,snapshot,name:run.info.name}:null;
      task.view=task.result?'result':'original';task.selected=0;
    }
    saveCheckpoint(task,false);
  }
  if(retainedTask(task))workspace.close(task.id);else workspace.remove(task.id);
}
export function hasDraftChanges(task) {
  const saved = { ...task.savedCheckpoint };
  if (saved.items) saved.items = documentItems(saved.items);
  return JSON.stringify(documentState(task)) !== JSON.stringify(saved);
}
export function restoreCheckpoint(task){
  if(!task.savedCheckpoint)return;
  task.history={past:[],future:[]};
  const annotations=new Map(task.items.map(i=>[i.assetId,{rating:i.rating,flag:i.flag,tags:i.tags}]));
  const saved=structuredClone(task.savedCheckpoint);
  if(saved.methodId!==task.methodId)switchTaskTool(task,saved.methodId);
  for(const key of keys)task[key]=saved[key];
  task.items=task.items.map(i=>({...i,...annotations.get(i.assetId)}));
  if(task.edit){if(saved.recipe)task.edit.recipe=saved.recipe;else delete task.edit; if(task.edit){task.edit.past=[];task.edit.future=[];task.edit.revision++;}}
}
export function sequenceMatches(item,filter='all',query=''){
  const match={all:true,picked:item.flag==='pick',unflagged:!item.flag,rejected:item.flag==='reject',rated:(item.rating||0)>=3,included:item.included!==false,excluded:item.included===false};
  return !!match[filter]&&[item.name,...(item.tags||[])].join(' ').toLocaleLowerCase().includes(query.toLocaleLowerCase());
}
