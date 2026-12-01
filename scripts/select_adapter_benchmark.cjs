// Real Radix adapter calls on a fixed DOM workload; no processing API writes.
const {chromium}=require('playwright');
const fs=require('node:fs/promises');
const path=require('node:path');
const assert=require('node:assert/strict');
const crypto=require('node:crypto');

async function main(){
  const [base='http://127.0.0.1:8766',output,baseline]=process.argv.slice(2);
  assert(['localhost','127.0.0.1'].includes(new URL(base).hostname));
  assert(output,'Provide an output directory outside the repository');
  const root=path.resolve(__dirname,'..'),destination=path.resolve(output);
  assert(!destination.startsWith(root+path.sep));await fs.mkdir(destination,{recursive:true});
  const current=path.join(root,'apps/studio-web/src/select-menu.js');
  const sources=baseline?[['baseline',await fs.readFile(baseline,'utf8')],['current',await fs.readFile(current,'utf8')]]:[['current',await fs.readFile(current,'utf8')]];
  const fixture=`<!doctype html><html data-theme="dark"><head><meta charset="utf-8"><link rel="stylesheet" href="/studio-assets/src/vendor/prescription-ui.css"><link rel="stylesheet" href="/studio-assets/src/tokens.css"><link rel="stylesheet" href="/studio-assets/src/components.css"><style>body{display:block;padding:24px;background:var(--bg)}#fields{display:grid;grid-template-columns:repeat(4,1fr);gap:12px}label{display:flex;flex-direction:column;gap:6px;font:13px var(--font)}.native-select-source{position:absolute;width:0;height:0;opacity:0;pointer-events:none}#noise{display:none}</style></head><body class="professional-workbench"><main id="fields"></main><div id="noise"></div><script type="module">for(let i=0;i<16;i++){const label=document.createElement('label');label.innerHTML='<span>处理选项 '+i+'</span><select id="choice-'+i+'"><optgroup label="常用">'+Array.from({length:12},(_,n)=>'<option value="'+n+'">处理方式 '+n+'</option>').join('')+'</optgroup></select>';document.querySelector('#fields').append(label);}const {setupSelectMenus}=await import('/studio-assets/src/select-menu.js?bench');setupSelectMenus();document.documentElement.dataset.ready='true';</script></body></html>`;
  const browser=await chromium.launch(),report={browser:browser.version(),repetitions:3,variants:{}};
  try{
    for(const [name,source] of sources){
      report.variants[name]=[];
      for(let repetition=0;repetition<3;repetition++){
        const context=await browser.newContext({viewport:{width:1280,height:800}}),page=await context.newPage(),errors=[];
        page.on('pageerror',error=>errors.push(error.message));
        await page.addInitScript(()=>{
          window.adapterCounts={measureText:0,labelClones:0,selectStyles:0,selectScans:0,renders:0};
          const measure=CanvasRenderingContext2D.prototype.measureText;
          CanvasRenderingContext2D.prototype.measureText=function(...args){adapterCounts.measureText++;return measure.apply(this,args);};
          const clone=Node.prototype.cloneNode;
          Node.prototype.cloneNode=function(...args){if(this instanceof HTMLLabelElement)adapterCounts.labelClones++;return clone.apply(this,args);};
          const style=window.getComputedStyle;
          window.getComputedStyle=function(node,...args){if(node instanceof HTMLSelectElement)adapterCounts.selectStyles++;return style.call(this,node,...args);};
          for(const prototype of [Element.prototype,Document.prototype]){const scan=prototype.querySelectorAll;prototype.querySelectorAll=function(selector){if(selector==='select')adapterCounts.selectScans++;return scan.call(this,selector);};}
        });
        await page.route('**/__select_adapter_benchmark',route=>route.fulfill({contentType:'text/html',body:fixture}));
        await page.route('**/studio-assets/src/select-menu.js?bench',route=>route.fulfill({contentType:'text/javascript',body:source.replace("import { mountSelect } from './vendor/prescription-ui.js';",`import {mountSelect as originalMountSelect} from './vendor/prescription-ui.js';
const mountSelect=(...args)=>{const component=originalMountSelect(...args);return {...component,render(model){window.adapterCounts.renders++;return component.render(model);}};};`)}));
        await page.goto(base+'/__select_adapter_benchmark');await page.waitForSelector('html[data-ready=true]');
        const phases=await page.evaluate(async()=>{
          const selects=[...document.querySelectorAll('#fields select')],phases=[];
          const phase=async(name,work)=>{const before={...adapterCounts},start=performance.now();await work();await new Promise(resolve=>setTimeout(resolve,0));phases.push({name,ms:performance.now()-start,counts:Object.fromEntries(Object.keys(before).map(key=>[key,adapterCounts[key]-before[key]]))});};
          await phase('repeat same values',()=>{for(let n=0;n<40;n++)for(const select of selects){select.value=select.value;select.dispatchEvent(new Event('change',{bubbles:true}));}});
          await phase('change values',()=>{for(let n=0;n<12;n++)for(const select of selects)select.value=String(n);});
          await phase('unrelated attributes',async()=>{for(let n=0;n<12;n++){for(const select of selects)select.dataset.unrelated=String(n);await Promise.resolve();}});
          await phase('theme changes',async()=>{for(let n=0;n<6;n++){document.documentElement.dataset.theme=n%2?'dark':'light';await new Promise(resolve=>setTimeout(resolve,0));}});
          await phase('unrelated leaf insertions',()=>{const fragment=document.createDocumentFragment();for(let n=0;n<300;n++)fragment.append(document.createElement('span'));document.querySelector('#noise').append(fragment);});
          await phase('option, caption and font invalidation',async()=>{
            selects[0].style.fontFamily='monospace';selects[0].options[2].textContent='更长的处理方式';selects[0].options[3].disabled=true;
            selects[0].querySelector('optgroup').label='处理类型';selects[0].value='2';selects[0].setAttribute('aria-label','处理类型选择');
            selects[1].parentElement.querySelector('span').textContent='更新后的标签';selects[1].value='2';
            document.dispatchEvent(new Event('studio-language'));await new Promise(resolve=>setTimeout(resolve,50));
          });
          return phases;
        });
        const state=await page.locator('#fields').evaluate(root=>[...root.querySelectorAll('select')].map(select=>({value:select.value,caption:select.nextElementSibling.querySelector('button').textContent,label:select.nextElementSibling.querySelector('button').getAttribute('aria-label'),width:select.nextElementSibling.querySelector('button').style.getPropertyValue('--select-content-width')})));
        assert.deepEqual(errors,[]);const png=await page.locator('#fields').screenshot();
        if(repetition===0)await fs.writeFile(path.join(destination,name+'.png'),png);
        const first=page.locator('#choice-0 + .ps-select-host button');await first.click();
        await page.getByRole('listbox').waitFor();
        assert.equal(await page.locator('.select-listbox .rt-SelectLabel').textContent(),'处理类型');
        assert.equal(await page.locator('.select-listbox .rt-SelectItem[data-disabled]').filter({hasText:/^处理方式 3$/}).count(),1);
        await page.keyboard.press('ArrowDown');
        await page.waitForFunction(()=>document.activeElement?.textContent==='处理方式 4');await page.keyboard.press('Enter');
        await page.getByRole('listbox').waitFor({state:'hidden'});assert.equal(await page.locator('#choice-0').inputValue(),'4');
        assert.equal(await first.getAttribute('aria-label'),'处理类型选择');
        report.variants[name].push({phases,state,screenshotSHA256:crypto.createHash('sha256').update(png).digest('hex'),errors});
        await context.close();
      }
    }
    if(baseline)for(let n=0;n<3;n++){
      assert.deepEqual(report.variants.current[n].state,report.variants.baseline[n].state);
      assert.equal(report.variants.current[n].screenshotSHA256,report.variants.baseline[n].screenshotSHA256);
    }
    report.result='PASS';await fs.writeFile(path.join(destination,'select-adapter-report.json'),JSON.stringify(report,null,2));
    for(const [name,runs] of Object.entries(report.variants)){
      const summary=runs[0].phases.map((phase,i)=>({...phase,ms:[...runs.map(run=>run.phases[i].ms)].sort((a,b)=>a-b)[1]}));
      console.log(name,JSON.stringify(summary));
    }
    console.log('PASS: final control labels, values, widths and screenshot pixels match');
  }finally{await browser.close();}
}
main().catch(error=>{console.error(error);process.exitCode=1;});
