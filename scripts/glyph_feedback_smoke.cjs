const {runAcceptance}=require('./browser_acceptance.cjs');
const {chooseOption}=require('./browser_helpers.cjs');
const {chromium}=require('playwright');
const assert=require('node:assert/strict');const fs=require('node:fs/promises');const path=require('node:path');
async function main([base,output]){
 assert(['localhost','127.0.0.1'].includes(new URL(base).hostname));await fs.mkdir(output,{recursive:true});
 const b=await chromium.launch(),p=await b.newPage({viewport:{width:1440,height:900}}),errors=[],checks=[];p.on('pageerror',e=>errors.push(e.message));
 const check=x=>{checks.push(x);console.log('PASS '+x);};
 const flat=async el=>{assert.equal(await el.evaluate(e=>getComputedStyle(e).backgroundColor),'rgba(0, 0, 0, 0)');assert.equal(await el.evaluate(e=>getComputedStyle(e).boxShadow),'none');};
 const settle=()=>p.waitForFunction(()=>!document.getAnimations().some(a=>a.playState==='running'&&a.effect?.getTiming().iterations!==Infinity));
 try{
  await p.goto(base);await p.waitForSelector('html[data-ready=true]');if(await p.locator('#tour-skip').isVisible())await p.locator('#tour-skip').click();await p.locator('#examples-button').click();
  const info=p.locator('.sample-info-trigger').first();await info.waitFor();await settle();
  for(const theme of ['dark','light']){
   await p.locator('#settings-button').click();await chooseOption(p,'#theme-select',theme);await p.keyboard.press('Escape');await settle();
   const bounds=await info.boundingBox(),idle=await info.evaluate(e=>getComputedStyle(e).color);
   await info.hover();await flat(info);await p.mouse.down();await flat(info);assert.equal(await info.getAttribute('data-press'),'true');assert.deepEqual(await info.boundingBox(),bounds);await p.mouse.up();
   await p.locator('.sample-info-popover').waitFor();await p.mouse.move(4,4);await p.waitForFunction(()=>!document.querySelector('.sample-info-trigger[data-press]'));await settle();
   await flat(info);assert.equal(await info.getAttribute('aria-expanded'),'true');
   assert.equal(await info.evaluate(e=>getComputedStyle(e).getPropertyValue('--info-disc-fill').trim()),'currentColor');
   assert.notEqual(await info.evaluate(e=>getComputedStyle(e).color),idle);
   await p.waitForTimeout(520);assert.equal(await p.locator('#action-hint').isVisible(),false);
   await p.screenshot({path:path.join(output,`glyph-sample-${theme}.png`)});
   await p.locator('.sample-info-close').hover();await flat(p.locator('.sample-info-close'));await p.keyboard.press('Escape');
   await p.waitForFunction(()=>document.activeElement?.classList.contains('sample-info-trigger'));await flat(info);
   assert.notEqual(await info.evaluate(e=>getComputedStyle(e).getPropertyValue('--info-disc-fill').trim()),'currentColor');
  }
  check('sample details use the existing filled info glyph in dark/light, with no rectangular hover/press/open/focus surface or layout change');
  await p.emulateMedia({reducedMotion:'reduce'});await info.hover();await p.mouse.down();await flat(info);assert.equal(await info.locator('svg').evaluate(e=>e.style.transform),'');await p.mouse.up();await p.keyboard.press('Escape');await p.emulateMedia({reducedMotion:'no-preference'});
  check('reduced motion retains glyph color feedback and suppresses spatial press');
  const bytes=await fs.readFile(path.join(__dirname,'../apps/studio-web/assets/examples/lily-focus-thumb.jpg'));
  const response=await p.request.post(base+'/api/assets/import',{multipart:{files:{name:'glyph-lily.jpg',mimeType:'image/jpeg',buffer:bytes}}});assert(response.ok());
  await p.locator('[data-library-scope=all]').click();await p.locator('.asset-open').first().click();const details=p.locator('#asset-details-button');await details.click();await settle();await flat(details);
  assert.equal(await details.getAttribute('aria-expanded'),'true');assert.equal(await details.evaluate(e=>getComputedStyle(e).getPropertyValue('--info-disc-fill').trim()),'currentColor');
  assert(await p.locator('#asset-details').evaluate(e=>e.classList.contains('details-open')));
  await p.keyboard.press('Escape');assert.equal(await details.getAttribute('aria-expanded'),'false');assert.equal(await details.evaluate(e=>document.activeElement===e),true);await flat(details);
  await details.click();await p.locator('#close-asset-detail').click();assert.equal(await details.getAttribute('aria-expanded'),'false');
  check('library details synchronize intrinsic selected glyph, expanded state, close and Escape focus return');
  assert.notEqual(await p.locator('.asset-card.selected').first().evaluate(e=>getComputedStyle(e).backgroundColor),'rgba(0, 0, 0, 0)');
  await p.locator('#create-from-assets').click();await p.locator('[data-processing=develop]').click();await p.waitForSelector('.thumb');
  const information=p.locator('#information-toggle');if(await information.getAttribute('aria-expanded')!=='true')await information.click();await flat(information);assert.equal(await information.getAttribute('aria-expanded'),'true');assert.equal(await information.evaluate(e=>getComputedStyle(e).getPropertyValue('--info-disc-fill').trim()),'currentColor');
  await p.locator('#sequence-rating button').nth(2).click();const star=p.locator('#sequence-rating button.filled').first();await flat(star);assert.notEqual(await star.locator('svg').evaluate(e=>getComputedStyle(e).fill),'none');
  const flag=p.locator('[data-flag=pick]');await flag.click();await p.waitForFunction(()=>document.querySelector('[data-flag=pick]').getAttribute('aria-pressed')==='true');await flat(flag);assert.notEqual(await flag.locator('svg').evaluate(e=>getComputedStyle(e).fill),'none');
  check('image information, stars and flags express selected state in the glyph while selected photo surfaces remain visible');
  await p.locator('#view-switch button').first().hover();await p.mouse.down();assert.equal(await p.locator('#view-switch button').first().getAttribute('data-press'),'true');await p.mouse.up();await settle();
  assert.notEqual(await p.locator('#view-switch .ps-selection-indicator').evaluate(e=>getComputedStyle(e).backgroundColor),'rgba(0, 0, 0, 0)');
  check('comparison segments retain their surface selection and press feedback');
  assert.deepEqual(errors,[]);await fs.writeFile(path.join(output,'glyph-feedback-report.json'),JSON.stringify({result:'PASS',checks,errors},null,2));
 }catch(e){await p.screenshot({path:path.join(output,'failure.png')});throw e;}finally{await b.close();}
}
if(require.main===module)runAcceptance(main).catch(e=>{console.error(e);process.exitCode=1;});module.exports={main};
