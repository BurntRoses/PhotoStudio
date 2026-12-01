import {EN} from './locales/en.js';

let language='zh-CN';
const originals=new WeakMap();
// User content and engine diagnostics are never used as translation keys.
const protectedContent='[data-user-content],input,textarea,pre,.task-tab-name,.thumb-name,.thumb-tags,.asset-name,.metadata-row dd,.asset-credit,.example-credit,.saved-task b,.history-item span,.sample-provenance p,#close-task-copy,#bottom-summary';
const attributes=['title','aria-label','placeholder','data-help','alt'];
const dynamic=[
  [/^格式 · (\d+)$/,(_,n)=>`Formats · ${n}`],
  [/^(\d+) 组$/,(_,n)=>`${n} sets`],
  [/^(.+)的处理方式$/,(_,name)=>`Processing for ${name}`],
  [/^需要 (.+)$/,(_,name)=>`Requires ${name}`],
  [/^获取 (.+)$/,(_,name)=>`Get ${name}`],
  [/^(下载不超过|下载|安装后) ([\d.]+ [MG]iB)$/,(_,label,size)=>`${{'下载不超过':'Download up to','下载':'Download','安装后':'Installed'}[label]} ${size}`],
  [/^(展开照片|校验照片) (\d+) \/ (\d+)$/,(_,label,n,total)=>`${label==='展开照片'?'Extracting':'Verifying'} ${n} / ${total}`],
  [/^(\d+) 星$/,(_,n)=>`${n} ${n==='1'?'star':'stars'}`],
  [/^(\d+) 星（(\d+)），再次点击清除$/,(_,n,k)=>`${n} ${n==='1'?'star':'stars'} (${k}); click again to clear`],
  [/^(\d+) 张参与$/,(_,n)=>`${n} included`],
  [/^(\d+) 张参与处理$/,(_,n)=>`${n} included`],
  [/^(\d+) 张 · 检查通过$/,(_,n)=>`${n} photos · Ready`],
  [/^(\d+) 项素材$/,(_,n)=>`${n} ${n==='1'?'asset':'assets'}`],
  [/^已选择 (\d+) 项$/,(_,n)=>`${n} selected`],
  [/^第 (\d+) 项$/,(_,n)=>`Item ${n}`],
  [/^(\d+) 项随设置启用$/,(_,n)=>`${n} conditional options`],
  [/^所有任务，(\d+) 个$/,(_,n)=>`All tasks, ${n}`],
  [/^所有任务（(\d+)）$/,(_,n)=>`All tasks (${n})`],
  [/^阴影 ([\d.]+)% · 高光 ([\d.]+)%$/,(_,s,h)=>`Shadows ${s}% · Highlights ${h}%`],
  [/^(\d+) 个运行中 · (\d+) 个已完成$/,(_,a,b)=>`${a} active · ${b} completed`],
  [/^控制点 (\d+)$/,(_,n)=>`Point ${n}`],
  [/^可体验 (\d+) \/ (\d+) 组$/,(_,a,b)=>`${a} / ${b} available`],
  [/^(全部|单张|序列) (\d+)$/,(_,type,n)=>`${{全部:'All',单张:'Single',序列:'Sequences'}[type]} ${n}`],
  [/^选择 (.+)$/,(_,name)=>`Select ${name}`],
  [/^查看 (.+)$/,(_,name)=>`View ${name}`],
  [/^标记 (.+)$/,(_,name)=>`Flag ${name}`],
  [/^关闭 (.+)$/,(_,name)=>`Close ${name}`],
  [/^(.+)的选项$/,(_,name)=>`Options for ${name}`],
  [/^(.+) 校准角色$/,(_,name)=>`${name} calibration role`],
  [/^(.+) · 已排除$/,(_,name)=>`${name} · Excluded`],
  [/^(\d+) 核$/,(_,n)=>`${n} cores`],
  [/^(\d+) 张$/,(_,n)=>`${n} ${n==='1'?'photo':'photos'}`],
  [/^(\d+) 次运行$/,(_,n)=>`${n} runs`],
  [/^适应 · (.+)$/,(_,n)=>`Fit · ${n}`],
  [/^范围 (.+)，步长 (.+)$/,(_,range,step)=>`Range ${range}; step ${step}`],
  [/^内存 (.+)$/,(_,n)=>`Memory ${n}`],
  [/^可用磁盘 (.+)$/,(_,n)=>`Free disk ${n}`],
  [/^磁盘需 (.+)$/,(_,n)=>`Disk required ${n}`],
  [/^处理 (\d+) 位浮点$/,(_,n)=>`Processing ${n}-bit float`],
  [/^输出 (\d+) 位$/,(_,n)=>`Output ${n}-bit`],
  [/^解码 (\d+) 帧 · ([\d.]+) MiB；高位深 (\d+) 帧。$/,(_,frames,memory,high)=>`Decoded ${frames} frames · ${memory} MiB; high precision ${high} frames.`],
  [/^(\d+) \/ (\d+) 组可体验$/,(_,a,b)=>`${a} / ${b} available`],
  [/^可体验 (\d+)$/,(_,n)=>`Available ${n}`],
  [/^(\d+) 张序列$/,(_,n)=>`${n}-frame sequence`],
  [/^正在准备「(.+)」$/,(_,name)=>`Preparing “${name}”`],
  [/^(.+) 已完成$/,(_,name)=>`${name} completed`],
  [/^已添加到「(.+)」$/,(_,name)=>`Added to “${name}”`],
  [/^关闭(.+)$/,(_,name)=>`Close ${translate(name,'en')}`],
  [/^(\d+) 个文件$/,(_,n)=>`${n} files`],
  [/^([\d.]+) 秒$/,(_,n)=>`${n} s`],
];
export const getLanguage=()=>language;
export function translate(text,locale=language){
  if(locale!=='en'||typeof text!=='string')return text;
  const trim=text.trim(),space=text.match(/^\s*/)[0],end=text.match(/\s*$/)[0];
  if(EN[trim])return space+EN[trim]+end;
  const ranged=trim.match(/^(.*?) 范围 (.+)，推荐 (.+)。$/);
  if(ranged)return `${translate(ranged[1],locale)} Range ${ranged[2]}; default ${ranged[3]}.`;
  const slider=trim.match(/^(.*)滑块$/);if(slider&&EN[slider[1]])return `${EN[slider[1]]} slider`;
  const shortcut=trim.match(/^(.*?)（((?:⌘|Ctrl).*?)）$/);if(shortcut)return `${translate(shortcut[1],locale)} (${shortcut[2]})`;
  const number=trim.match(/^(.*?) · #(\d+)$/);if(number&&EN[number[1]])return `${EN[number[1]]} · #${number[2]}`;
  for(const [pattern,replace] of dynamic)if(pattern.test(trim))return space+trim.replace(pattern,replace)+end;
  if(trim.includes(' · '))return trim.split(' · ').map(s=>translate(s,locale)).join(' · ');
  return text;
}
function localizeNode(node,keys=attributes){
  const element=node.nodeType===3?node.parentElement:node;
  if(!element||element.closest('script,style,svg,template,[data-no-i18n]'))return;
  const isText=node.nodeType===3;
  if(isText&&element.closest(protectedContent))return;
  if(!isText&&element.closest('[data-user-content],[data-no-i18n]'))return;
  const state=originals.get(node)||{};
  const update=(key,value,write)=>{
    if(!value)return;
    const previous=state[key];
    if(previous?.locale===language&&value===previous.output)return;
    const source=previous&&value===previous.output?previous.source:value;
    const output=translate(source);
    state[key]={source,output,locale:language};if(value!==output)write(output);
  };
  if(isText)update('text',node.nodeValue,value=>node.nodeValue=value);
  else for(const key of keys)update(key,node.getAttribute(key),value=>node.setAttribute(key,value));
  originals.set(node,state);
}
function localizeTree(root){
  const skip = 'script,style,svg,template,[data-no-i18n],[data-user-content]';
  if ((root.nodeType === 1 ? root : root.parentElement)?.closest(skip)) return;
  localizeNode(root);
  if(root.nodeType===3)return;
  const walker=document.createTreeWalker(root,NodeFilter.SHOW_ELEMENT|NodeFilter.SHOW_TEXT, {
    acceptNode: node => node.nodeType === 1 && node.matches(skip) ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT,
  });
  while(walker.nextNode())localizeNode(walker.currentNode);
}
export function setLanguage(value){
  language=value==='en'?'en':'zh-CN';
  try{localStorage.setItem('photostudio.language',language);}catch{}
  document.documentElement.lang=language;
  const select=document.getElementById('language-select');if(select)select.value=language;
  localizeTree(document.body);
  document.title=language==='en'?'PhotoStudio · Photographic processing toolbox':'PhotoStudio · 摄影后处理工具箱';
  document.dispatchEvent(new CustomEvent('studio-language',{detail:language}));
}
export function setupLanguage(){
  let saved;try{saved=localStorage.getItem('photostudio.language');}catch{}
  setLanguage(saved);
  document.getElementById('language-select').onchange=e=>setLanguage(e.target.value);
  let scheduled=false;const trees=new Set(),leaves=new Map();
  new MutationObserver(records=>{
    for(const r of records){
      if(r.type==='childList'){
        r.addedNodes.forEach(n=>{if(n.nodeType===1||n.nodeType===3)trees.add(n);});
      }else{
        const key=r.type==='characterData'?'text':r.attributeName;
        const value=key==='text'?r.target.nodeValue:r.target.getAttribute(key),previous=originals.get(r.target)?.[key];
        // Ignore the observer echo of our own translation, while language
        // changes still revisit each original source through localizeTree.
        if(previous?.locale===language&&value===previous.output)continue;
        if(!leaves.has(r.target))leaves.set(r.target,new Set());
        leaves.get(r.target).add(key);
      }
    }
    if(!trees.size&&!leaves.size)return;
    if(scheduled)return;scheduled=true;
    queueMicrotask(()=>{
      scheduled=false;
      const covered=node=>{
        for(let parent=node.parentNode;parent;parent=parent.parentNode)if(trees.has(parent))return true;
        return false;
      };
      const roots=[];
      for(const node of trees)if(node.isConnected&&!covered(node))roots.push(node);
      for(const node of roots)localizeTree(node);
      // Attribute/text mutations concern one node, never its entire subtree.
      for(const [node,keys] of leaves)if(node.isConnected&&!trees.has(node)&&!covered(node))localizeNode(node,keys);
      trees.clear();leaves.clear();
    });
  }).observe(document.body,{subtree:true,childList:true,characterData:true,attributes:true,attributeFilter:attributes});
}
