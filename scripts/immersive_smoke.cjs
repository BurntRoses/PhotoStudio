#!/usr/bin/env node
// Real UI and engine checkpoints. Repeated licensed thumbnail inputs test UI, not image quality.
const {runAcceptance}=require('./browser_acceptance.cjs');
const {chooseOption,chooseStage}=require('./browser_helpers.cjs');
const {chromium}=require('playwright');
const fs=require('node:fs/promises');
const path=require('node:path');
const assert=require('node:assert/strict');

async function main([base,output]){
  assert(['127.0.0.1','localhost'].includes(new URL(base).hostname));
  const root=path.resolve(output);assert(!root.startsWith(path.resolve(__dirname,'..')+path.sep));
  await fs.mkdir(root,{recursive:true});
  const browser=await chromium.launch({headless:true});
  const page=await browser.newPage({viewport:{width:1440,height:900},acceptDownloads:true});
  const errors=[],bad=[],posts=[],checks=[];
  page.on('pageerror',e=>errors.push(e.message));
  page.on('response',r=>{if(r.status()>=400)bad.push(`${r.status()} ${r.url()}`);});
  page.on('request',r=>{if(r.method()==='POST')posts.push(new URL(r.url()).pathname);});
  const ready=()=>page.waitForSelector('html[data-ready=true]');
  const label=text=>page.waitForFunction(text=>{const b=document.querySelector('#process-button');return b.textContent.includes(text)&&!b.disabled;},text);
  const primary=page.locator('#process-button');
  const check=text=>{checks.push(text);console.log('PASS '+text);};
  const saved=()=>page.waitForFunction(()=>document.querySelector('#save-status').textContent==='工作区已保存');
  const mode=async id=>{await page.locator('#workflow-method').click();await page.locator(`[data-processing=${id}]`).click();await page.waitForFunction(()=>document.querySelectorAll('.thumb').length===4);await label('检查处理参数');await primary.click();};
  const processCheck=async(name,review)=>{
    await label(review?'打开候选检查':'查看结果与导出');
    assert.equal(await page.locator('body').getAttribute('data-workflow-stage'),'process');
    assert.match(await page.locator('#workflow-progress-message').innerText(),review?/等待人工检查/:/计算已完成/);
    await page.waitForSelector('.process-step');
    assert.equal(await page.locator('#inspector > .panel-body').evaluate(node=>node.scrollTop),0);
    assert.ok(await page.locator('.process-step-label').evaluateAll(nodes=>nodes.every(node=>getComputedStyle(node).textOverflow!=='ellipsis')));
    await page.locator('#workflow-process-log summary').click();
    await page.waitForFunction(()=>document.querySelector('#workflow-process-log details').open&&!document.querySelector('#workflow-process-log details').style.height);
    await page.screenshot({path:path.join(root,name+'-process.png')});
  };
  try{
    await page.goto(base);await ready();if(await page.locator('#tour-skip').isVisible())await page.locator('#tour-skip').click();
    await page.locator('#new-task').click();assert.equal(await page.locator('[data-processing]').count(),26);
    assert.match(await page.locator('[data-processing=colmap3d]').innerText(),/12 张起/);
    await page.locator('[data-processing=focus]').click();
    const buffer=await fs.readFile(path.join(__dirname,'../apps/studio-web/assets/examples/lily-focus-thumb.jpg'));
    await page.locator('#file-input').setInputFiles([0,1,2,3].map(i=>({name:`lily-${i}.jpg`,mimeType:'image/jpeg',buffer})));
    await page.waitForFunction(()=>document.querySelectorAll('.thumb').length===4);await label('检查处理参数');
    await primary.dblclick();await label('检查并对齐');assert.equal(posts.filter(p=>p==='/api/reviews').length,0);
    await primary.click();await label('确认对齐');
    await page.locator('[data-prep-replay]').click();await page.locator('#review-replay').click();assert.equal(await page.locator('#review-replay').innerText(),'暂停回放');await page.locator('#review-replay').click();
    await primary.click();await label('生成裁切预览');
    const box=await page.locator('#review-image').boundingBox();await page.mouse.move(box.x+box.width*.1,box.y+box.height*.1);await page.mouse.down();await page.mouse.move(box.x+box.width*.9,box.y+box.height*.9);await page.mouse.up();
    assert.ok(Number(await page.locator('[data-prep-crop="0"]').inputValue())>0);
    await primary.click();await label('确认裁切');
    await chooseStage(page,'align');await label('继续查看裁切');const before=posts.length;await primary.click();await label('确认裁切');assert.equal(posts.length,before);
    await primary.click();await label('生成候选');await chooseStage(page,'crop');assert.equal(await page.locator('[data-prep-crop]').count(),0);await label('继续检查参数');await primary.click();
    await primary.click();await processCheck('focus-candidate',true);
    await page.locator('[data-process-stage=align]').click();await label('继续查看裁切');
    await chooseStage(page,'process');await label('打开候选检查');await primary.click();await label('确认候选');
    await chooseStage(page,'settings');const smooth=page.locator('[data-param=focus_smooth]');const original=await smooth.inputValue();await smooth.fill('4');await smooth.dispatchEvent('change');await chooseStage(page,'inspect');await label('设置已改变');
    await primary.click();await smooth.fill(original);await smooth.dispatchEvent('change');await chooseStage(page,'inspect');await label('确认候选');
    await page.locator('#candidate-review summary').filter({hasText:'局部来源修正'}).click();await page.locator('[data-add-patch]').click();await page.locator('[data-region]').fill('16, 16, 64, 64');await page.locator('[data-region]').dispatchEvent('input');
    await page.screenshot({path:path.join(root,'candidate.png')});await primary.click();await processCheck('focus-final',false);
    assert.equal(await page.locator('#process-run option').count(),2);
    const finalRun=await page.locator('#process-run').inputValue();
    await page.locator('[data-process-run]').click();await label('打开候选检查');assert.match(await page.locator('#workflow-phase').innerText(),/准备焦点候选/);
    await chooseOption(page,'#process-run',finalRun);await label('查看结果与导出');await primary.click();await label('导出照片');
    check('real alignment, replay, drawn crop, checkpoint revisit, stale parameters and focus patch confirmation');
    for(const size of [{width:1024,height:768},{width:1280,height:800},{width:1440,height:900},{width:1920,height:1080}]){
      await page.setViewportSize(size);
      const rect=await primary.boundingBox();assert.ok(rect&&rect.x>=0&&rect.y+rect.height<=size.height);
      assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
      assert.equal(await page.locator('.run-bar #process-button').count(),1);
    }
    await page.setViewportSize({width:1440,height:900});await page.locator('#workflow-focus').click();assert.equal(await page.locator('#dock-right').isVisible(),false);await page.locator('#workflow-focus').click();await saved();
    await page.reload();await ready();await label('导出照片');assert.equal(await page.locator('#dock-right').isVisible(),true);
    await page.screenshot({path:path.join(root,'desktop.png')});
    const download=page.waitForEvent('download');await primary.click();assert.equal((await download).suggestedFilename(),'focus_stack.png');
    check('single reachable desktop command, focus exit, saved refresh and image download');
    await mode('timelapse');await label('生成候选');await primary.click();await processCheck('video-candidate',true);assert.match(await page.locator('#workflow-phase').innerText(),/准备视频工作帧/);await primary.click();await label('确认工作帧');assert.equal(await page.locator('[data-keep]').count(),4);
    await page.locator('[data-order]').fill('4, 2, 1');await page.locator('[data-order]').dispatchEvent('input');await page.locator('[data-fps]').fill('12');await page.locator('[data-fps]').dispatchEvent('input');
    await page.locator('#inspector > .panel-body').evaluate(node=>{node.scrollTop=node.scrollHeight;});
    assert.ok(await page.locator('#inspector > .panel-body').evaluate(node=>node.scrollTop)>0);
    await primary.click();await processCheck('video-final',false);assert.match(await page.locator('#workflow-phase').innerText(),/编码已确认/);await primary.click();await label('导出视频');
    assert.equal(await page.locator('#result-video').isVisible(),true);assert.equal(await page.locator('[data-view=compare]').isDisabled(),true);
    check('video frame selection, ordering, fps and native video result');
    await mode('spin360');await label('生成候选');await primary.click();await label('打开候选检查');await primary.click();await label('确认帧序');assert.equal(await page.locator('[data-keep]').count(),4);await page.locator('[data-observe="1"]').click();assert.equal(await page.locator('#review-canvas').isVisible(),true);await primary.click();await label('查看结果与导出');await primary.click();await label('导出旋转序列');
    assert.equal(await page.locator('#result-html').isVisible(),true);await page.screenshot({path:path.join(root,'turntable.png')});
    check('turntable frozen-frame inspection and interactive viewer');
    await mode('photo_cull');await label('生成候选');await primary.click();await label('打开候选检查');await primary.click();await label('确认选片');await page.locator('[data-order]').fill('1, 3');await page.locator('[data-order]').dispatchEvent('input');await primary.click();await label('查看结果与导出');await primary.click();await label('导出保留照片');
    assert.equal(await page.locator('[data-selected-frame]').count(),2);assert.equal(await page.locator('#selection-result').isVisible(),true);
    const originals=page.waitForEvent('download');await primary.click();assert.equal((await originals).suggestedFilename(),'selected_photos.zip');
    check('manual culling selection and original-file export');
    const jobs=(await(await page.request.get(base+'/api/jobs?limit=30')).json()).items;
    const selection=jobs.find(j=>j.method==='selection_confirm'&&j.status==='finished');
    const fresh=await browser.newPage({viewport:{width:1280,height:800}});fresh.on('pageerror',e=>errors.push(e.message));
    await fresh.goto(base);await fresh.waitForSelector('html[data-ready=true]');if(await fresh.locator('#tour-skip').isVisible())await fresh.locator('#tour-skip').click();await fresh.locator('#jobs-tab').click();await fresh.locator(`[data-job-id="${selection.id}"]`).click();
    await fresh.waitForFunction(()=>document.querySelector('#process-button').textContent.includes('查看结果与导出'));await fresh.locator('#process-button').click();await fresh.waitForFunction(()=>document.querySelector('#process-button').textContent==='导出保留照片');assert.equal(await fresh.locator('[data-selected-frame]').count(),2);await fresh.close();
    check('task center restores a confirmed output in a fresh browser workspace');
    await page.locator('#new-task').click();await page.locator('[data-processing=colmap3d]').click();
    await page.locator('#file-input').setInputFiles(Array.from({length:12},(_,i)=>({name:`view-${i}.jpg`,mimeType:'image/jpeg',buffer})));
    await page.waitForFunction(()=>document.querySelectorAll('.thumb').length===12);await label('检查处理参数');await primary.click();await label('生成候选');await primary.click();await processCheck('3d-candidate',true);assert.match(await page.locator('#workflow-phase').innerText(),/准备三维视角/);assert.doesNotMatch(await page.locator('#workflow-process-steps').innerText(),/生成稀疏点云/);await primary.click();await label('确认视角');
    await page.locator('#workflow-stage-menu').click();
    assert.equal(await page.locator('.stage-menu [data-stage=align]').count(),0);
    await page.keyboard.press('Escape');await page.locator('.stage-menu').waitFor({state:'hidden'});
    assert.equal(await page.locator('[data-keep]').count(),12);
    const system=await(await page.request.get(base+'/api/system')).json();
    if(!system.colmap){
      await primary.click();await label('按原设置重试');assert.match(await page.locator('#workflow-progress-message').innerText(),/COLMAP/);
      await page.screenshot({path:path.join(root,'3d-failed-process.png')});
      await primary.click();await label('按原设置重试');
      await chooseStage(page,'inspect');await label('确认视角');
      check('3D preparation preserves source views; missing COLMAP failure, retry and candidate revisit');
    }
    await page.emulateMedia({reducedMotion:'reduce'});await page.locator('#settings-button').click();await chooseOption(page,'#theme-select','light');assert.equal(await page.locator('html').getAttribute('data-theme'),'light');await chooseOption(page,'#theme-select','dark');await page.keyboard.press('Escape');
    assert.deepEqual(errors,[]);assert.deepEqual(bad,[]);
    await fs.writeFile(path.join(root,'immersive-report.json'),JSON.stringify({result:'PASS',browser:browser.version(),checks,errors,bad},null,2));
  }catch(e){await page.screenshot({path:path.join(root,'failure.png')});throw e;}finally{await browser.close();}
}
runAcceptance(main).catch(e=>{console.error(e);process.exitCode=1;});
