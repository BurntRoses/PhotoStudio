import {recordChange,pendingChange,finishHistory} from './history.js';
export const freshRecipe = () => ({version:1,adjustments:{},curves:{},masks:[],format:'tiff',input_encoding:'srgb'});
export function editState(task) {
  return task.edit ??= {recipe:freshRecipe(),past:[],future:[],revision:0};
}
export function editSnapshot(task) {return structuredClone(editState(task).recipe);}
export function commitEdit(task,before) {
  const state=editState(task);
  if(!before)return false;
  if(JSON.stringify(before)===JSON.stringify(state.recipe))return false;
  recordChange(task,'recipe',before,state.recipe,'照片调整');
  state.past=[];state.future=[];state.revision++;return true;
}
export function undoEdit(task,redo=false) {
  const entry=pendingChange(task,redo);if(!entry||entry.kind!=='recipe')return false;
  const state=editState(task);if(!redo)entry.after=editSnapshot(task);state.recipe=structuredClone(redo?entry.after:entry.before);state.revision++;finishHistory(task,entry,redo);return true;
}
