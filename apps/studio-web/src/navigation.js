// Workflow order is presentation only; saved method IDs and engine semantics stay stable.
export const MODULE_GROUPS = [
  {name:'基础',icon:'settings',ids:['develop','photo_cull','frame_select']},
  {name:'照片合成',icon:'layers',ids:['hdr_fusion','focus','denoise','precision_average']},
  {name:'影像增强',icon:'wave',ids:['clahe','deblur','super_resolution']},
  {name:'星空与天文',icon:'focus',ids:['max','astro_stack','moon','astro_stretch','channel_align']},
  {name:'时间与运动',icon:'clock',ids:['average','median','motion_trail','min','timeslice','gradient_blend','timelapse','deflicker']},
  {name:'全景与空间',icon:'cube',ids:['panorama','spin360','colmap3d']},
];
export const moduleGroup=id=>MODULE_GROUPS.find(g=>g.ids.includes(id));
export const moduleIcon=id=>`tool-${id}`;
export function orderedModules(catalog){
  const order=MODULE_GROUPS.flatMap(g=>g.ids);
  return [...catalog].sort((a,b)=>(order.indexOf(a.id)<0?999:order.indexOf(a.id))-(order.indexOf(b.id)<0?999:order.indexOf(b.id)));
}
