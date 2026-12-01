const {runAcceptance}=require('./browser_acceptance.cjs');
const path=require('node:path');
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const fs=require('node:fs/promises');
async function main([base,output]){
 assert(['localhost','127.0.0.1'].includes(new URL(base).hostname));
 const browser=await chromium.launch(),page=await browser.newPage({viewport:{width:1440,height:900}}),errors=[];
 page.on('pageerror',e=>errors.push(e.message));
 await page.goto(base);await page.waitForSelector('html[data-ready=true]');
 if(await page.locator('#tour-skip').isVisible())await page.locator('#tour-skip').click();
 await page.locator('#new-task').click();
 const ids=await page.locator('[data-processing]').evaluateAll(items=>items.map(el=>el.dataset.processing));
 assert.equal(ids.length,26);
 const results=[];
 for(const id of ids){
  const button=page.locator(`[data-processing="${id}"]`),icon=button.locator('svg.icon').first();
  await page.mouse.move(0,0);await button.scrollIntoViewIfNeeded();const before=await button.boundingBox();await button.hover();
  await page.waitForFunction(id=>!!document.querySelector(`[data-processing="${id}"] svg[data-icon-motion]`),id);
  const frame=await icon.evaluate(async el=>{await new Promise(r=>setTimeout(r,90));return {kind:el.dataset.iconMotion,paths:el.querySelectorAll('g path').length,active:[...el.querySelectorAll('g path')].some(p=>getComputedStyle(p).transform!=='none'||Number(getComputedStyle(p).opacity)<.99||getComputedStyle(p).strokeDasharray!=='none')}});
  assert(frame.active,id);assert.equal(frame.kind,'inspect');assert.deepEqual(await button.boundingBox(),before,id);
  await page.waitForFunction(id=>!document.querySelector(`[data-processing="${id}"] svg[data-icon-motion]`),id);
  assert.equal(await icon.locator('g').count(),0);assert.equal(await icon.locator('use').evaluate(el=>el.style.opacity),'');
  results.push({id,...frame});
 }
 const focus=page.locator('[data-processing=focus]');await focus.hover();await page.mouse.down();
 await page.waitForFunction(()=>document.querySelector('[data-processing=focus] svg').dataset.iconMotion==='activate');
 await page.mouse.move(0,0);await page.mouse.up();await page.waitForFunction(()=>!document.querySelector('[data-processing=focus] svg').hasAttribute('data-icon-motion'));
 await page.keyboard.press('Tab');await focus.focus();await page.waitForFunction(()=>document.querySelector('[data-processing=focus] svg').dataset.iconMotion==='inspect');
 await page.emulateMedia({reducedMotion:'reduce'});await page.waitForFunction(()=>!document.querySelector('[data-icon-motion]'));await page.mouse.move(0,0);await focus.hover();assert.equal(await page.locator('[data-icon-motion]').count(),0);
 await page.emulateMedia({reducedMotion:'no-preference'});await page.mouse.move(0,0);await focus.hover();await page.waitForFunction(()=>document.querySelector('[data-processing=focus] svg').hasAttribute('data-icon-motion'));
 await page.evaluate(()=>document.dispatchEvent(new Event('studio-overlay')));assert.equal(await page.locator('[data-icon-motion]').count(),0);
 assert.deepEqual(errors,[]);
 await fs.mkdir(output,{recursive:true});await fs.writeFile(path.join(output,'method-icons-report.json'),JSON.stringify({result:'PASS',results,checks:['26 semantic glyph tracks animate original paths in fixed buttons','all temporary geometry and opacity restored','activation and keyboard focus','reduced motion cancels and suppresses spatial tracks','overlay interruptions restore glyphs'],errors},null,2));
 console.log('PASS 26 method glyphs; geometry, pointer/focus/press, interruption and reduced motion');await browser.close();
}
runAcceptance(main).catch(e=>{console.error(e);process.exit(1)});
