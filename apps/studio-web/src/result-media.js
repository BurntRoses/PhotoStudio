// Explicit output roles take priority; legacy engine outputs retain a named fallback.
export function resultMedia(data, methodId, viewerName) {
  if(data?.selection_confirmation)return {kind:'selection'};
  const outputs=data?.outputs||[],name=o=>o.name||'',role=r=>outputs.find(o=>o.role===r);
  const selected=methodId==='colmap3d'&&outputs.find(o=>name(o)===viewerName&&/\.html$/i.test(name(o)));
  const html=selected||role('interactive')||outputs.find(o=>name(o)==='viewer_mesh_3d.html')||outputs.find(o=>/viewer\.html$/i.test(name(o)))||outputs.find(o=>/\.html$/i.test(name(o)));
  const video=role('video')||outputs.find(o=>/\.mp4$/i.test(name(o)));
  const photos=outputs.filter(o=>/\.(png|jpe?g|webp)$/i.test(name(o)));
  const image=photos.find(o=>o.role==='primary')||photos.find(o=>/^(result|display_preview|fusion|focus_stack|denoised|panorama|rgb_aligned|moon_stack|local_contrast|deblurred|timeslice|time_gradient|motion_composite)\./i.test(name(o)))||photos.find(o=>/candidate\./i.test(name(o)))||photos.find(o=>/^(hdr_preview|video_contact_sheet|reconstruction_contact_sheet|selection_contact_sheet|contact_sheet|after_overlay)\./i.test(name(o)))||photos.find(o=>o.role!=='diagnostic'&&!/(reference|map|mask|coverage|support|heat|difference|gain|source|confidence|rejection)/i.test(name(o)))||photos[0];
  if(html&&['spin360','colmap3d'].includes(methodId))return {kind:'html',primary:html,image,interactive:methodId};
  if(video)return {kind:'video',primary:video,image};
  if(html)return {kind:'html',primary:html,image};
  return {kind:image?'image':'none',primary:image,image};
}
export function outputGroup(output) {
  if(output.role==='primary')return '成品与数据';
  if(output.role==='diagnostic'||/(map|mask|coverage|support|sources?|confidence|weight|gate|gain|difference|activity|occupancy|accepted_count|available_count)/i.test(output.name)&&!/\.(json|csv|txt|log)$/i.test(output.name))return '预览与诊断';
  if(output.role==='primary'||/\.(mp4|ply|fits|tiff?|html)$/i.test(output.name)||/^(result|fusion|focus_stack|denoised|panorama|moon_stack|rgb_aligned|local_contrast|deblurred)\./i.test(output.name)||/^(selected_(photos|frames)|complete_result|frames)\.zip$/i.test(output.name))return '成品与数据';
  if(/\.(json|csv|txt|log)$/i.test(output.name))return '记录与报告';
  return '预览与诊断';
}
export function exportOutput(data, methodId){
  const outputs=data?.outputs||[];
  return outputs.find(o=>o.role==='primary')||outputs.find(o=>/complete_result\.zip$/i.test(o.name))||
    outputs.find(o=>/\.(tiff?|mp4|ply)$/i.test(o.name)&&outputGroup(o)==='成品与数据')||
    outputs.find(o=>/^selected_(photos|frames)\.zip$/i.test(o.name))||resultMedia(data,methodId).primary||outputs[0];
}
