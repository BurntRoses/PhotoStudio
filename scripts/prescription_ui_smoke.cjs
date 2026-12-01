// Real prescription components and interruption/focus behavior in the product.
const {runAcceptance}=require('./browser_acceptance.cjs');
const {chooseOption,chooseStage}=require('./browser_helpers.cjs');
const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const fs=require('node:fs/promises');
const path=require('node:path');

async function main([base,output]) {
  assert(['127.0.0.1','localhost'].includes(new URL(base).hostname));
  const browser=await chromium.launch(),page=await browser.newPage({viewport:{width:1440,height:900}});
  const errors=[],checks=[];page.on('pageerror',e=>errors.push(e.message));
  await fs.mkdir(output,{recursive:true});
  const markerAligned=group=>page.waitForFunction(group=>{
    const root=document.querySelector(group),selected=root.querySelector('button:is([aria-current=step],[aria-selected=true],.active)'),marker=root.querySelector('.ps-selection-indicator,.rt-SegmentedControlIndicator');
    if(!selected||!marker)return false;
    const a=selected.getBoundingClientRect(),b=marker.getBoundingClientRect();
    return Math.abs(a.x-b.x)<1&&Math.abs(a.width-b.width)<1&&Math.abs(a.y-b.y)<1;
  },group);
  try {
    await page.goto(base);await page.waitForSelector('html[data-ready=true]');
    if(await page.locator('#tour-skip').isVisible())await page.locator('#tour-skip').click();
    await page.locator('#new-task').click();
    assert.equal(await page.locator('.rt-Card[data-processing]').count(),26);
    for(const viewport of [{width:1024,height:768},{width:1440,height:900},{width:1920,height:1080}]) {
      await page.setViewportSize(viewport);
      const cards=await page.locator('[data-processing]').evaluateAll(cards=>cards.map(el=>({height:el.getBoundingClientRect().height,width:el.getBoundingClientRect().width,overflow:el.scrollWidth>el.clientWidth})));
      assert.ok(cards.every(card=>card.height===68&&!card.overflow));
      assert.ok(Math.max(...cards.map(c=>c.width))-Math.min(...cards.map(c=>c.width))<1);
      assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    }
    await page.setViewportSize({width:1440,height:900});
    await page.keyboard.press('Tab');
    await page.locator('[data-processing=focus]').focus();
    const cardFocus=await page.locator('[data-processing=focus]').evaluate(el=>({self:getComputedStyle(el).outlineStyle,parent:getComputedStyle(el.parentElement).outlineStyle}));
    assert.deepEqual(cardFocus,{self:'none',parent:'none'});
    assert.equal(await page.locator('[data-processing=focus]').evaluate(el=>getComputedStyle(el).backgroundColor),await page.evaluate(()=>getComputedStyle(document.documentElement).getPropertyValue('--focus-bg').trim()).then(hex=>{const n=parseInt(hex.slice(1),16);return `rgb(${n>>16}, ${(n>>8)&255}, ${n&255})`;}));
    await page.screenshot({path:path.join(output,'processing-directory.png')});
    for(const selector of ['#processing-search','[data-processing=focus]']){
      const control=page.locator(selector);await control.focus();
      assert.ok(await control.evaluate(el=>[el,el.parentElement].every(node=>getComputedStyle(node).outlineStyle==='none')));
      assert.ok(await control.evaluate(el=>['::before','::after'].every(p=>getComputedStyle(el,p).outlineStyle==='none')));
    }
    await page.locator('#processing-search').fill('三维');assert.equal(await page.locator('[data-processing]').count(),1);
    await page.locator('#processing-search').fill('');await page.locator('[data-processing=focus]').click();
    checks.push('actual Radix Card catalog: 26 modes, search, equal 68px rows and stable desktop columns');
    const buffer=await fs.readFile(path.join(__dirname,'../apps/studio-web/assets/examples/lily-focus-thumb.jpg'));
    await page.locator('#file-input').setInputFiles([0,1,2,3].map(i=>({name:`focus-${i}.jpg`,mimeType:'image/jpeg',buffer})));
    await page.waitForFunction(()=>document.querySelectorAll('.thumb').length===4);
    await chooseStage(page,'settings');await page.locator('#tab-settings details summary').first().click();await chooseOption(page,'#resolution','1600');
    const shell=await page.evaluate(()=>({canvasTop:document.querySelector('.canvas-wrap').getBoundingClientRect().top,
      borders:[...document.querySelectorAll('.topbar,.doc-head,.dock-right,.run-bar,.sequence-toolbar,.filmstrip')].map(el=>{
        const s=getComputedStyle(el);return [s.borderTopWidth,s.borderRightWidth,s.borderBottomWidth,s.borderLeftWidth];
      })}));
    assert.equal(shell.canvasTop,100);assert.ok(shell.borders.flat().every(width=>width==='0px'));
    checks.push('one application row and one canvas toolbar; structural surfaces have no decorative borders');
    const source=page.locator('#resolution'),trigger=page.locator('#resolution + .ps-select-host .rt-SelectTrigger');
    assert.equal(await source.inputValue(),'1600');
    await trigger.click();await page.keyboard.press('Home');await page.keyboard.press('Escape');
    assert.equal(await source.inputValue(),'1600');await page.waitForFunction(()=>document.querySelector('#resolution + .ps-select-host button')===document.activeElement);
    await trigger.click();
    await page.locator('#inspector>.panel-body').evaluate(el=>{el.scrollTop+=20;});
    assert.ok(await page.getByRole('listbox').isVisible());await page.keyboard.press('Escape');
    await source.evaluate(el=>{el.disabled=true;});await page.waitForFunction(()=>document.querySelector('#resolution + .ps-select-host button').disabled);
    await source.evaluate(el=>{el.disabled=false;el.value='3200';el.dispatchEvent(new Event('change',{bubbles:true}));});
    await page.waitForFunction(()=>document.querySelector('#resolution + .ps-select-host button').value==='3200' || document.querySelector('#resolution + .ps-select-host button').textContent.includes('3200'));
    checks.push('real Radix Select: native values, disabled state, keyboard selection, Escape and focus return');
    for(let i=0;i<5;i++) {await chooseStage(page,'inputs');await chooseStage(page,'settings');}
    await page.locator('#workflow-stage-menu').focus();await page.keyboard.press('Enter');
    assert.equal(await page.locator('.stage-menu [aria-current=step]').count(),1);
    await page.waitForFunction(()=>[...document.querySelector('.stage-menu').getAnimations()].every(a=>a.playState==='finished'));
    await page.screenshot({path:path.join(output,'stage-menu.png')});
    await page.keyboard.press('Escape');
    await page.waitForFunction(()=>document.activeElement.id==='workflow-stage-menu');
    checks.push('actual Radix stage menu: keyboard opening, current checkmark, dismissal and focus return');
    assert.equal(await page.locator('#information-toggle').getAttribute('aria-expanded'),'false');
    await page.locator('#information-toggle').click();
    for(const tab of ['details','histogram','details'])await page.locator(`[data-info-tab=${tab}]`).click();
    await markerAligned('.ps-information-segments');
    await page.locator('[data-info-tab=histogram]').click();
    await page.keyboard.press('ArrowRight');
    await page.waitForFunction(()=>document.activeElement?.dataset.infoTab==='details');
    assert.equal(await page.locator('[data-info-tab=details]').evaluate(el=>getComputedStyle(el).outlineStyle),'none');
    await page.keyboard.press('Space');
    await page.waitForFunction(()=>document.querySelector('[data-info-tab=details]').getAttribute('aria-checked')==='true');
    assert.ok(await page.locator('#photo-information').isVisible());
    await page.locator('[data-info-tab=histogram]').click();
    const state=await page.evaluate(()=>{
      document.activeElement.blur();
      return [...document.querySelectorAll('.task-tab.active,[data-stage][aria-current=step],.view-switch .active,.histogram-channels [aria-pressed=true],.thumb.active,.library-scope.active')].map(el=>{
        const s=getComputedStyle(el);return {name:el.className,bottom:s.borderBottomWidth,left:s.borderLeftWidth,shadow:s.boxShadow};
      });
    });
    assert.ok(state.every(s=>s.bottom==='0px'&&s.left==='0px'&&s.shadow==='none'),JSON.stringify(state));
    checks.push('original Radix segmented control: arrow-key focus, Space selection and filled indicator; native selected surfaces have no directional border or shadow ring');
    checks.push('repeated stage changes retain the actual checkpoint; information opens on demand and uses the original segmented indicator');
    const field=page.locator('#algorithm-params input[type=number]').first();await field.focus();
    const focus=await field.evaluate(el=>{
      const input=getComputedStyle(el),parent=getComputedStyle(el.closest('.parameter-number'));
      return {input:input.outlineStyle,wrapper:parent.outlineStyle};
    });
    assert.deepEqual(focus,{input:'none',wrapper:'none'});
    assert.notEqual(await field.evaluate(el=>getComputedStyle(el.closest('.parameter-number')).backgroundColor),await field.evaluate(el=>getComputedStyle(el).backgroundColor));
    await trigger.focus();await page.keyboard.press('Tab');await page.keyboard.press('Shift+Tab');
    assert.equal(await trigger.evaluate(el=>getComputedStyle(el).outlineStyle),'none');
    assert.equal(await trigger.evaluate(el=>getComputedStyle(el.parentElement).outlineStyle),'none');
    for(const selector of ['#workflow-stage-menu','#settings-button','#library-tab','.task-tab.active']){
      const control=page.locator(selector);await control.focus();
      assert.equal(await control.evaluate(el=>getComputedStyle(el).outlineStyle),'none');
      assert.equal(await control.evaluate(el=>getComputedStyle(el).boxShadow),'none');
    }
    const disclosureSummary=page.locator('.processing-options>summary');await disclosureSummary.focus();
    await page.waitForSelector('.processing-options .disclosure-chevron');
    assert.equal(await disclosureSummary.evaluate(el=>getComputedStyle(el,'::before').content),'none');
    assert.equal(await disclosureSummary.locator('.disclosure-chevron').evaluate(el=>el.getBoundingClientRect().width),16);
    assert.equal(await disclosureSummary.evaluate(el=>getComputedStyle(el).outlineStyle),'none');
    checks.push('native tabs, toolbar, catalog, segmented controls, disclosure, number and select focus retain feedback without any ring');
    await page.locator('#settings-button').click();await chooseOption(page,'#theme-select','light');
    const modalWidth=(await page.locator('[data-panel=settings]').boundingBox()).width;
    await page.locator('[data-panel=settings]>.fixed-panel-head button').click();
    await page.waitForTimeout(50);
    const ghost=page.locator('.motion-ghost.modal-panel');
    if(await ghost.count())assert.ok((await ghost.boundingBox()).width>=modalWidth*.96,'exit keeps the panel scale near its original size');
    await page.waitForFunction(()=>!document.querySelector('.motion-ghost'));
    await page.screenshot({path:path.join(output,'light.png')});
    await page.locator('#settings-button').click();await chooseOption(page,'#theme-select','dark');
    await page.locator('[data-panel=settings]>.fixed-panel-head button').click();
    await page.emulateMedia({reducedMotion:'reduce'});
    await chooseStage(page,'inputs');
    await chooseStage(page,'settings');
    await trigger.click();
    assert.equal(await page.locator('.select-listbox').evaluate(el=>getComputedStyle(el).animationName),'none');
    assert.equal(await page.locator('[aria-selected=true][role=option]').count(),1);
    await page.screenshot({path:path.join(output,'radix-menu.png')});await page.keyboard.press('Escape');
    checks.push('stable panel exit scale; light/dark mapping and reduced motion retain readable selected state');
    await page.emulateMedia({reducedMotion:'no-preference'});
    const summary=page.locator('#tab-settings details>summary').first();
    await summary.click();await summary.click();await summary.click();
    await page.waitForFunction(()=>!document.querySelector('#tab-settings [data-disclosure]'));
    assert.equal(await summary.evaluate(el=>el.parentElement.style.height),'');
    checks.push('reversible Motion disclosure releases temporary height after rapid toggles');
    await page.locator('#jobs-tab').click();
    assert.equal(await page.locator('.jobs-views .rt-SegmentedControlItem').count(),2);
    await page.locator('[data-jobs-view=runs]').focus();await page.keyboard.press('ArrowRight');
    await page.waitForFunction(()=>document.activeElement?.dataset.jobsView==='drafts');await page.keyboard.press('Space');
    await page.waitForFunction(()=>document.querySelector('[data-jobs-view=drafts]').getAttribute('aria-checked')==='true');
    assert.equal(await page.locator('#saved-tasks').isVisible(),true);
    assert.equal(await page.locator('#recent-jobs').isVisible(),false);
    await page.keyboard.press('ArrowLeft');
    await page.waitForFunction(()=>document.activeElement?.dataset.jobsView==='runs');await page.keyboard.press('Space');
    await page.waitForFunction(()=>document.querySelector('[data-jobs-view=runs]').getAttribute('aria-checked')==='true');
    await page.locator('#job-search').fill('no-matching-photostudio-record');
    await page.locator('#recent-jobs').getByText('没有符合条件的运行记录').waitFor();
    await page.locator('#job-search').fill('');
    for(const width of [1024,1440]){
      await page.setViewportSize({width,height:900});
      assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
      await page.waitForFunction(()=>getComputedStyle(document.querySelector('.jobs-page')).opacity==='1');
      await page.screenshot({path:path.join(output,`jobs-${width}.png`)});
    }
    await page.locator('#jobs-back').click();
    assert.equal(await page.locator('#workflow-stage-menu').isVisible(),true);
    checks.push('task-center original segmented control: keyboard view switching, search, desktop toolbar and return to the current task');
    assert.deepEqual(errors,[]);
    await fs.writeFile(path.join(output,'prescription-report.json'),JSON.stringify({result:'PASS',checks,errors},null,2));
    console.log(JSON.stringify({result:'PASS',checks,errors}));
  }catch(error){await page.screenshot({path:path.join(output,'failure.png')});throw error;}
  finally{await browser.close();}
}
runAcceptance(main).catch(error=>{console.error(error);process.exitCode=1;});
