// Compare settled desktop frames against a source snapshot, using identical API
// responses and the same licensed local photo. Animations run at normal speed.
const {runAcceptance}=require('./browser_acceptance.cjs');
const {chromium}=require('playwright');
const {chooseOption,chooseStage}=require('./browser_helpers.cjs');
const assert=require('node:assert/strict');
const fs=require('node:fs/promises');
const path=require('node:path');
async function main([base,output,baselineDir]){
  assert(baselineDir);assert(['127.0.0.1','localhost'].includes(new URL(base).hostname));
  await fs.mkdir(output,{recursive:true});
  const browser=await chromium.launch(),responses=new Map(),report={result:'PASS',scenes:[],errors:[]};
  try{
    const request=await browser.newContext();
    const imported=await request.request.post(base+'/api/assets/import',{multipart:{files:{name:'performance-lily.jpg',mimeType:'image/jpeg',
      buffer:await fs.readFile(path.join(__dirname,'../apps/studio-web/assets/examples/lily-focus-thumb.jpg'))}}});
    assert(imported.ok(),await imported.text());const asset=(await imported.json()).items[0];await request.close();
    for(const mode of ['baseline','optimized']){
      const context=await browser.newContext({viewport:{width:1440,height:960}}),page=await context.newPage();
      await context.addInitScript(()=>{
        if(location.origin==='null')return;
        localStorage.setItem('photostudio.onboarded','1');localStorage.setItem('photostudio.theme','dark');
        localStorage.setItem('photostudio.language','zh-CN');
      });
      if(mode==='baseline')await page.route('**/studio-assets/src/**',async route=>{
        const relative=new URL(route.request().url()).pathname.split('/studio-assets/src/')[1];
        await route.fulfill({body:await fs.readFile(path.join(baselineDir,relative)),contentType:relative.endsWith('.css')?'text/css':'text/javascript'});
      });
      await page.route('**/api/**',async route=>{
        const req=route.request(),url=new URL(req.url());
        if(req.method()!=='GET'||url.pathname.includes('events'))return route.continue();
        if(url.pathname==='/api/assets')return route.fulfill({json:{items:url.searchParams.get('trash')==='true'?[]:[asset],total:1}});
        if(url.pathname==='/api/collections')return route.fulfill({json:{items:[]}});
        if(url.pathname==='/api/jobs')return route.fulfill({json:{items:[],total:0}});
        const key=url.pathname+url.search;
        if(!responses.has(key)){
          const response=await route.fetch();responses.set(key,{status:response.status(),headers:response.headers(),body:await response.body()});
        }
        return route.fulfill(responses.get(key));
      });
      page.on('pageerror',error=>report.errors.push(mode+': '+error.message));
      const settle=async()=>{
        await page.mouse.move(4,4);await page.waitForTimeout(550);
        await page.waitForFunction(()=>!document.getAnimations().some(animation=>animation.playState==='running'&&animation.effect?.getTiming().iterations!==Infinity));
        await page.evaluate(()=>document.fonts.ready);
      };
      const shot=async name=>{await settle();await page.screenshot({path:path.join(output,mode+'-'+name+'.png')});if(mode==='optimized')report.scenes.push(name);};
      await page.goto(base);await page.waitForSelector('html[data-ready=true]');await page.locator('.asset-card').first().waitFor();
      await shot('library-grid');
      await page.locator('.asset-card input').first().check();await page.locator('#asset-details-button').click();await shot('library-details');
      await page.locator('#close-asset-detail').click();await page.locator('#list-view').click();await shot('library-list');
      await page.locator('#examples-button').click();await page.locator('.sample-info-trigger').first().waitFor();await shot('samples');
      await page.locator('.sample-info-trigger').first().click();await page.locator('.sample-info-popover').waitFor();await shot('sample-info');
      await page.keyboard.press('Escape');await page.locator('#new-task').click();await page.locator('[data-processing=focus]').click();
      await chooseStage(page,'settings');await shot('processing-settings');
      await page.locator('#jobs-tab').click();await shot('tasks');
      await page.locator('#settings-button').click();await chooseOption(page,'#theme-select','light');
      await page.locator('#theme-select + .ps-select-host button').click();await page.getByRole('listbox').waitFor();await shot('select-light');
      await context.close();
    }
    assert.deepEqual(report.errors,[]);
    await fs.writeFile(path.join(output,'visual-report.json'),JSON.stringify(report,null,2));console.log(JSON.stringify(report));
  }finally{await browser.close();}
}
if(require.main===module)runAcceptance(main).catch(error=>{console.error(error);process.exitCode=1;});
module.exports={main};
