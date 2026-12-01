// Compare localization and tooltip work with the same connected DOM and inputs.
const {runAcceptance}=require('./browser_acceptance.cjs');
const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const fs=require('node:fs/promises');
const path=require('node:path');

async function main([base,output,baselineDir]){
  assert(['127.0.0.1','localhost'].includes(new URL(base).hostname));
  await fs.mkdir(output,{recursive:true});
  const browser=await chromium.launch(),results={};
  try{
    for(const mode of baselineDir?['baseline','optimized']:['optimized']){
      const page=await browser.newPage({viewport:{width:1440,height:900}}),errors=[];
      page.on('pageerror',error=>errors.push(error.message));
      if(mode==='baseline')await page.route('**/studio-assets/src/**',async route=>{
        const relative=new URL(route.request().url()).pathname.split('/studio-assets/src/')[1];
        await route.fulfill({body:await fs.readFile(path.join(baselineDir,relative)),contentType:'text/javascript'});
      });
      await page.route('**/__observer-performance',route=>route.fulfill({contentType:'text/html',body:`
        <!doctype html><html><head><style>.hidden{display:none}#hint-wrap{margin:20px}
        #unrelated{height:80px;overflow:hidden}.action-hint{position:fixed}</style></head><body>
        <select id="language-select"><option value="zh-CN">中文</option><option value="en">English</option></select>
        <div id="help-bubble" class="hidden"></div><div id="hint-wrap"><button id="hint-owner" title="查看照片">Info</button></div>
        <section id="unrelated"></section><div id="dynamic"></div></body></html>`}));
      await page.goto(base+'/__observer-performance');
      await page.evaluate(async()=>{
        const i18n=await import('/studio-assets/src/i18n.js');
        const help=await import('/studio-assets/src/help.js');
        const section=document.querySelector('#unrelated');
        section.innerHTML=Array.from({length:600},()=>'<div><span title="关闭">关闭</span><span>处理</span></div>').join('');
        i18n.setupLanguage();help.setupHelp();i18n.setLanguage('en');window.i18n=i18n;
        const createWalker=document.createTreeWalker.bind(document);
        window.visits=0;
        document.createTreeWalker=(...args)=>{
          const walker=createWalker(...args),next=walker.nextNode.bind(walker);
          walker.nextNode=()=>{const node=next();if(node)window.visits++;return node;};return walker;
        };
        const rects=Element.prototype.getClientRects;
        window.geometryReads=0;
        Element.prototype.getClientRects=function(...args){if(this.id==='hint-owner')window.geometryReads++;return rects.apply(this,args);};
      });
      await page.waitForTimeout(80);
      const localization=await page.evaluate(async()=>{
        const section=document.querySelector('#unrelated'),times=[];window.visits=0;
        const channel=new MessageChannel();
        const settled=()=>new Promise(resolve=>{channel.port1.onmessage=resolve;channel.port2.postMessage(null);});
        for(let i=0;i<25;i++){
          const start=performance.now();section.setAttribute('aria-label',`查看 ${i}`);
          await settled();times.push(performance.now()-start);
        }
        channel.port1.close();channel.port2.close();
        times.sort((a,b)=>a-b);
        return {descendantVisits:window.visits,medianMs:times[12],p95Ms:times[23],label:section.getAttribute('aria-label')};
      });
      assert.equal(localization.label,'View 24');
      // New subtrees, direct text mutations, attribute-only writes and original
      // sources must all survive language round trips; user content stays exact.
      await page.evaluate(()=>{
        document.querySelector('#dynamic').innerHTML='<div id="new-parent" aria-label="查看照片"><span id="new-text">关闭</span><span data-user-content>关闭</span><input placeholder="搜索素材"></div>';
        document.querySelector('#new-parent').setAttribute('title','处理');
      });
      await page.waitForTimeout(40);
      assert.equal(await page.locator('#new-text').textContent(),'Off');
      assert.equal(await page.locator('#new-parent').getAttribute('title'),'Processing');
      assert.equal(await page.locator('[data-user-content]').textContent(),'关闭');
      await page.locator('#new-text').evaluate(el=>el.firstChild.nodeValue='取消');await page.waitForTimeout(30);
      assert.equal(await page.locator('#new-text').textContent(),'Cancel');
      await page.evaluate(()=>window.i18n.setLanguage('zh-CN'));await page.waitForTimeout(30);
      assert.equal(await page.locator('#new-text').textContent(),'取消');
      assert.equal(await page.locator('#new-parent').getAttribute('title'),'处理');
      await page.evaluate(()=>window.i18n.setLanguage('en'));await page.waitForTimeout(30);
      assert.equal(await page.locator('#new-text').textContent(),'Cancel');
      const idlePointerMutations=await page.evaluate(()=>{
        const observer=new MutationObserver(()=>{});observer.observe(document.querySelector('#action-hint'),{attributes:true});
        for(let i=0;i<50;i++)document.body.dispatchEvent(new PointerEvent('pointermove',{bubbles:true,pointerType:'mouse'}));
        const mutations=observer.takeRecords().length;observer.disconnect();return mutations;
      });
      await page.locator('#hint-owner').hover();await page.locator('#action-hint:not(.hidden)').waitFor();await page.waitForTimeout(250);
      const tooltip=await page.evaluate(async()=>{
        window.geometryReads=0;
        for(let i=0;i<30;i++){
          document.querySelector('#unrelated').firstElementChild.classList.toggle('updated');
          await new Promise(resolve=>setTimeout(resolve,0));
        }
        return {unrelatedGeometryReads:window.geometryReads,visible:!document.querySelector('#action-hint').classList.contains('hidden')};
      });
      assert(tooltip.visible);
      await page.locator('#hint-wrap').evaluate(el=>el.hidden=true);
      await page.waitForFunction(()=>document.querySelector('#action-hint').classList.contains('hidden'));
      assert.equal(await page.locator('#hint-owner').getAttribute('aria-describedby'),null);
      await page.locator('#hint-wrap').evaluate(el=>el.hidden=false);
      await page.mouse.move(4,4);await page.locator('#hint-owner').hover();await page.locator('#action-hint:not(.hidden)').waitFor();
      await page.locator('#hint-wrap').evaluate(el=>el.remove());
      await page.waitForFunction(()=>document.querySelector('#action-hint').classList.contains('hidden'));
      assert.deepEqual(errors,[]);
      if(mode==='optimized'){
        assert.equal(localization.descendantVisits,0);
        assert.equal(tooltip.unrelatedGeometryReads,0);
        assert.equal(idlePointerMutations,0);
      }
      results[mode]={localization,tooltip,idlePointerMutations,checks:['dynamic subtree and direct writes','protected content','language round trip','unrelated mutation retains hint','hidden ancestor and removed anchor dismiss hint'],errors};
      await page.close();
    }
    await fs.writeFile(path.join(output,'observer-performance-report.json'),JSON.stringify({result:'PASS',results},null,2));
    console.log(JSON.stringify({result:'PASS',results}));
  }finally{await browser.close();}
}
if(require.main===module)runAcceptance(main).catch(error=>{console.error(error);process.exitCode=1;});
module.exports={main};
