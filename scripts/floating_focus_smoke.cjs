// Exercise pointer/keyboard intent and popup lifecycle in an isolated loopback UI.
const {runAcceptance}=require('./browser_acceptance.cjs');
const {chooseOption}=require('./browser_helpers.cjs');
const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const fs=require('node:fs/promises');
const path=require('node:path');
async function main([base,output]){
 assert(['127.0.0.1','localhost'].includes(new URL(base).hostname));await fs.mkdir(output,{recursive:true});
 const browser=await chromium.launch(),page=await browser.newPage({viewport:{width:1440,height:900}}),errors=[],checks=[];
 page.on('pageerror',e=>errors.push(e.message));
 const check=label=>{checks.push(label);console.log('PASS '+label);};
 const quiet=async()=>{await page.mouse.move(4,4);await page.waitForTimeout(600);assert.equal(await page.locator('#action-hint').isVisible(),false);};
 try{
  await page.goto(base);await page.waitForSelector('html[data-ready=true]');if(await page.locator('#tour-skip').isVisible())await page.locator('#tour-skip').click();
  await page.locator('#examples-button').click();const trigger=page.locator('.sample-info-trigger').first();await trigger.waitFor();
  for(let i=0;i<4;i++){
   await trigger.click();await page.locator('.sample-info-close').waitFor();await quiet();
   assert.equal(await page.locator('.sample-info-close').evaluate(el=>el===document.activeElement),true);
   if(i%2)await page.keyboard.press('Escape');else await page.locator('.sample-info-close').click();
   await page.waitForSelector('.sample-info-popover',{state:'hidden'});await quiet();
  }
  check('opening samples and returning focus after close/Escape never raises an unsolicited close-button hint');
  await trigger.click();const close=page.locator('.sample-info-close');await close.hover();await page.locator('#action-hint:not(.hidden)').waitFor();
  assert.equal(await page.locator('#action-hint').textContent(),'关闭样片信息');
  await page.mouse.move(4,4);await page.waitForTimeout(50);assert.equal(await page.locator('#action-hint').isVisible(),false);
  await page.keyboard.press('Tab');await page.keyboard.press('Shift+Tab');
  await page.waitForFunction(()=>document.activeElement.classList.contains('sample-info-close'));
  await page.locator('#action-hint:not(.hidden)').waitFor();
  await close.evaluate(el=>el.blur());await page.waitForTimeout(30);assert.equal(await page.locator('#action-hint').isVisible(),false);
  check('deliberate hover and Tab focus show hints, pointer departure and focus loss remove them');
  await page.keyboard.press('Escape');await trigger.click();await page.locator('.sample-info-close').hover();
  await page.locator('[data-library-scope=trash]').click();await quiet();
  assert.equal(await page.locator('.sample-info-popover').count(),0);
  assert.equal(await page.locator('[aria-describedby~=action-hint]').count(),0);
  check('leaving a sample with a pending tooltip removes its timer, popup and description');
  await page.locator('#settings-button').click();await quiet();
  const select=page.locator('#theme-select + .ps-select-host button');await select.hover();await page.locator('#action-hint:not(.hidden)').waitFor();
  await select.click();await quiet();assert(await page.getByRole('listbox').isVisible());
  await page.keyboard.press('Escape');await quiet();
  await chooseOption(page,'#theme-select','light');await quiet();
  await page.keyboard.press('Escape');await quiet();
  check('dialog/select automatic focus and focus return do not revive a dismissed tooltip');
  await page.locator('#examples-button').click();await trigger.click();await page.mouse.move(4,4);
  await page.locator('#sample-method-filter').evaluate(el=>el.value='focus');
  await page.locator('#sample-method-filter').dispatchEvent('change');await quiet();
  assert.equal(await page.locator('.sample-info-popover').count(),0);
  check('changing the visible sample set dismisses detail layers anchored to hidden cards');
  await page.locator('[data-library-scope=all]').click();
  await page.locator('#asset-format-host button').click();await page.locator('.format-menu').waitFor();
  await page.keyboard.press('Control+t');await page.locator('#processing-page').waitFor({state:'visible'});
  await page.waitForSelector('.format-menu',{state:'hidden'});await quiet();
  await page.locator('[data-processing=focus]').click();
  await page.locator('#workflow-stage-menu').click();await page.locator('.stage-menu').waitFor();
  await page.keyboard.press('Control+t');await page.locator('#processing-page').waitFor({state:'visible'});
  await page.waitForSelector('.stage-menu',{state:'hidden'});await quiet();
  check('keyboard navigation closes format and stage portals before changing workspaces');
  assert.deepEqual(errors,[]);await page.screenshot({path:path.join(output,'floating-focus.png')});
  await fs.writeFile(path.join(output,'floating-focus-report.json'),JSON.stringify({result:'PASS',checks,errors},null,2));
 }catch(e){await page.screenshot({path:path.join(output,'failure.png')});throw e;}finally{await browser.close();}
}
if(require.main===module)runAcceptance(main).catch(e=>{console.error(e);process.exitCode=1;});module.exports={main};
