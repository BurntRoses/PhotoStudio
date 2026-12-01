import { $,escapeHTML,toast } from './controls.js';
const size=n=>`${(n/1024**2).toFixed(0)} MiB`;
const active=item=>['queued','downloading'].includes(item.download.status);
export function setupModelSettings(){
  const root=document.createElement('details');root.className='settings-group model-settings';
  root.innerHTML='<summary>选区识别</summary><div class="model-device soft tiny"></div><div class="model-downloads"></div><div class="model-tests"></div>';
  document.querySelector('.settings-body').append(root);
  let timer,busy=false,data,inviteRoot,quiet=localStorage.getItem('photostudio.models.quiet')!=='false',backendValue=localStorage.getItem('photostudio.models.backend')||'cpu',wasDownloading=false;
  async function action(url,method='POST',body){
    try{const r=await fetch(url,{method,headers:{'Content-Type':'application/json'},...(body?{body:JSON.stringify(body)}:{})});const d=await r.json();if(!r.ok)throw new Error(typeof d.detail==='string'?d.detail:'操作未完成');await refresh();return true;}
    catch(e){toast(e.message);return false;}
  }
  function paintInvite(){
    if(!inviteRoot||!data)return;
    if(!inviteRoot.children.length){
      inviteRoot.innerHTML='<p class="model-invite-size"></p><p class="model-invite-device soft"></p><div class="model-invite-actions"><label><input type="checkbox">静默后台下载</label><button class="primary model-install-all">下载模型</button></div><p class="model-invite-progress soft" role="status"></p>';
      const check=inviteRoot.querySelector('input');check.checked=quiet;check.onchange=()=>{quiet=check.checked;localStorage.setItem('photostudio.models.quiet',String(quiet));};
      inviteRoot.querySelector('button').onclick=async()=>{const button=inviteRoot.querySelector('button');button.disabled=true;for(const item of data.items.filter(i=>!i.installed&&!active(i)))await action(`/api/models/${item.id}/install`);await refresh();};
    }
    const d=data.device,downloading=data.items.some(active),installed=data.items.every(i=>i.installed);
    inviteRoot.querySelector('.model-invite-size').textContent=`Grounding DINO tiny + SAM 2.1 tiny · ${size(d.download_bytes)} · Apache 2.0`;
    inviteRoot.querySelector('.model-invite-device').textContent=`${d.system} ${d.architecture} · 内存 ${(d.memory_bytes/1024**3).toFixed(0)} GB · 磁盘需 ${size(d.required_disk_bytes)}${d.runtime_installed?'':' · 需安装 models 运行时'}`;
    const button=inviteRoot.querySelector('button');button.textContent=installed?'已安装':downloading?'后台下载中':'下载模型';button.disabled=installed||downloading||!d.supported;
    inviteRoot.querySelector('.model-invite-progress').textContent=downloading?'关闭教程后继续下载，可从设置暂停。':installed?'模型已就绪。':'稍后可在设置中下载。';
  }
  async function refresh(){
    clearTimeout(timer);if(busy)return;busy=true;
    try{const response=await fetch('/api/models');if(!response.ok)throw new Error('模型状态暂不可用');data=await response.json();const d=data.device;
      root.querySelector('.model-device').textContent=`${d.system} ${d.architecture} · 内存 ${(d.memory_bytes/1024**3).toFixed(0)} GB · 可用磁盘 ${(d.disk_free_bytes/1024**3).toFixed(1)} GB · ${d.status}`;
      const list=root.querySelector('.model-downloads');
      for(const item of data.items){
        let row=list.querySelector(`[data-model="${item.id}"]`);
        if(!row){row=document.createElement('div');row.className='model-download';row.dataset.model=item.id;row.innerHTML='<p></p><a target="_blank" rel="noopener">Apache 2.0 · 许可</a><small></small><progress></progress><button></button>';list.append(row);}
        row.querySelector('p').textContent=`${item.id==='sam2'?'SAM 2.1 tiny':'Grounding DINO tiny'} · ${size(item.files.reduce((a,f)=>a+f.bytes,0))}`;
        row.querySelector('a').href=item.license_url;
        row.querySelector('small').textContent=item.installed?'已校验':item.download.error||({queued:'等待下载',downloading:`${size(item.download.received)} / ${size(item.download.total)}`,cancelled:'已暂停，可续传',failed:'下载失败'}[item.download.status]||'未安装');
        const progress=row.querySelector('progress');progress.hidden=!active(item);progress.max=item.download.total||1;progress.value=item.download.received||0;
        const button=row.querySelector('button');button.textContent=active(item)?'暂停':item.installed?'卸载':'下载 / 续传';button.disabled=!active(item)&&!item.installed&&!d.supported;
        button.onclick=()=>action(`/api/models/${item.id}${active(item)?'/cancel':item.installed?'':'/install'}`,item.installed&&!active(item)?'DELETE':'POST');
      }
      const tests=root.querySelector('.model-tests');
      if(!tests.children.length){tests.innerHTML='<select aria-label="识别运行后端"></select><button>自检与测速</button><div class="model-test-results"></div>';tests.querySelector('select').onchange=e=>{backendValue=e.target.value;localStorage.setItem('photostudio.models.backend',backendValue);};tests.querySelector('button').onclick=async()=>{tests.querySelector('button').disabled=true;await action('/api/models/self-test','POST',{backend:backendValue});};}
      const backend=tests.querySelector('select');if([...backend.options].map(o=>o.value).join()!==d.backends.join()){backend.replaceChildren(...d.backends.map(n=>new Option(n.toUpperCase(),n)));backendValue=d.backends.includes(backendValue)?backendValue:'cpu';backend.value=backendValue;localStorage.setItem('photostudio.models.backend',backendValue);}
      tests.querySelector('button').disabled=!d.runtime_installed||!data.items.every(i=>i.installed);
      tests.querySelector('.model-test-results').innerHTML=Object.values(data.self_tests).map(value=>`<p class="soft tiny">${escapeHTML(value.backend.toUpperCase())} · ${value.passed?'通过':'未通过'} · ${value.seconds} 秒 · ${value.preview_edge}px</p>`).join('');
      const downloading=data.items.some(active),status=$('model-download-status');
      const failed=data.items.some(i=>i.download.status==='failed');
      status.classList.toggle('hidden',!downloading&&!failed);status.textContent=downloading?`模型 ${size(data.items.reduce((a,i)=>a+(i.installed?i.files.reduce((b,f)=>b+f.bytes,0):i.download.received||0),0))} / ${size(d.download_bytes)}`:failed?'模型下载中断 · 续传':'';
      status.title=failed?'打开设置继续下载':'后台下载 · 点击查看';
      status.onclick=()=>$('settings-button').click();
      if(wasDownloading&&!downloading&&!quiet)toast(data.items.every(i=>i.installed)?'选区模型已就绪':'模型下载已停止',()=>$('settings-button').click());
      wasDownloading=downloading;paintInvite();timer=setTimeout(refresh,downloading?1500:30000);
    }catch(e){root.querySelector('.model-device').textContent=e.message;timer=setTimeout(refresh,15000);}finally{busy=false;}
  }
  $('settings-button').addEventListener('click',refresh);refresh();
  return {invite(element){inviteRoot=element;paintInvite();refresh();}};
}
