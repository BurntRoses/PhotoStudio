export function compatibleExampleMethods(item, methods, recipes = []) {
  const related={focus:['frame_select','photo_cull'],hdr_fusion:['frame_select','photo_cull'],
    denoise:['frame_select','photo_cull'],timelapse:['deflicker','timeslice','gradient_blend','average'],
    max:['timelapse','timeslice','gradient_blend'],motion_trail:['median','timelapse','timeslice'],
    spin360:['photo_cull'],colmap3d:['spin360','photo_cull']};
  const ids=new Set([item.method,...(item.kind==='photo'?['develop','clahe','deblur']:related[item.method]||[]),
    ...recipes.filter(r=>r.pack_id===item.id).map(r=>r.method)]);
  return [...ids].map(id=>{
    const method=methods.find(m=>m.id===id),recipe=recipes.find(r=>r.pack_id===item.id&&r.method===id);
    return {id,title:method?.title||id,recipe,requirements:recipe?.requirements||(id===item.method?item.requirements:[])||[]};
  }).filter(m=>!methods.length||methods.some(candidate=>candidate.id===m.id));
}
export function normalizeExamples(photos, packs, methods = [], recipes = []) {
  return [
    ...packs.map(p => ({...p, kind:'sequence', count:p.files.length, bytes:p.original_bytes, downloaded:!!p.installed, available:!!p.installed && (p.requirements||[]).every(r=>r.available)})),
    ...photos.map(p => ({...p, kind:'photo', count:1, downloaded:true, available:true})),
  ].map(p => ({...p, methodTitle:methods.find(m=>m.id===p.method)?.title || p.method,
    methodOptions:compatibleExampleMethods(p,methods,recipes)}));
}
export function exampleStats(items) {
  const stats={total:items.length,available:0,photos:0,sequences:0};
  for(const item of items){if(item.available)stats.available++;if(item.kind==='photo')stats.photos++;else if(item.kind==='sequence')stats.sequences++;}
  return stats;
}
export function exampleMatches(item, {query = '', method = '', translate = text => text} = {}) {
  if (method && !item.methodOptions.some(option => option.id === method)) return false;
  const needle = query.trim().toLocaleLowerCase();
  if (!needle) return true;
  const labels = [item.title, item.description, ...item.methodOptions.map(option => option.title)].filter(Boolean);
  return labels.flatMap(label => [label, translate(label)]).join(' ').toLocaleLowerCase().includes(needle);
}
export function exampleResultView(run, result) {
  return run.experience === 'example' && result?.outputs?.some(o=>/\.(png|jpe?g|tiff?)$/i.test(o.name)) ? 'compare' : 'result';
}
