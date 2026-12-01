// Task-center commands against a disposable loopback workspace.
const { runAcceptance } = require('./browser_acceptance.cjs');
const { chooseOption } = require('./browser_helpers.cjs');
const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const path = require('node:path');

async function main([base, output]) {
  assert(['127.0.0.1', 'localhost'].includes(new URL(base).hostname));
  await fs.mkdir(output, { recursive: true });
  const browser = await chromium.launch(), page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  const errors = [], checks = []; page.on('pageerror', error => errors.push(error.message));
  const request = page.context().request, check = label => { checks.push(label); console.log('PASS ' + label); };
  const post = async (route, data) => {
    const response = await request.post(base + route, { data });
    assert.ok(response.ok(), await response.text()); return response.json();
  };
  const ready = () => page.waitForSelector('html[data-ready=true]');
  const settled = () => page.waitForFunction(() => !document.getAnimations().some(a => a.playState === 'running' && a.effect?.getTiming().iterations !== Infinity));
  try {
    const sample = await post('/api/examples/portrait/import');
    const batch = await post('/api/assets/batches', { asset_ids: [sample.item.id] });
    const created = await post('/api/run', { batch_id: batch.batch_id, method: 'clahe', auto_align: false, auto_crop: false, max_edge: 800, task_name: '任务中心验收' });
    const job = created.job_id;
    for (let attempt = 0; attempt < 200; attempt++) {
      const state = await (await request.get(base + '/api/jobs/' + job)).json();
      if (['finished', 'failed'].includes(state.status)) { assert.equal(state.status, 'finished'); break; }
      await new Promise(resolve => setTimeout(resolve, 40));
    }
    const probe = async () => {
      const tab=await browser.newPage({viewport:{width:1440,height:900}});
      await tab.goto(base);await tab.waitForSelector('html[data-ready=true]');
      if(await tab.locator('#tour-skip').isVisible())await tab.locator('#tour-skip').click();
      await tab.locator('#jobs-tab').click();await tab.locator(`[data-job-id="${job}"]`).waitFor();
      return tab;
    };
    let tab=await probe();
    await tab.route('**/api/jobs/'+job,async route=>{await new Promise(resolve=>setTimeout(resolve,220));await route.continue();});
    await tab.locator(`[data-job-id="${job}"]`).dblclick();
    await tab.waitForSelector('.task-tab.active');await tab.waitForTimeout(450);
    assert.equal(await tab.locator('.task-tab').count(),1);await tab.close();
    tab=await probe();
    await tab.route('**/api/jobs/'+job,async route=>{await new Promise(resolve=>setTimeout(resolve,350));await route.continue();});
    const restored=tab.waitForResponse(response=>new URL(response.url()).pathname==='/api/import/'+batch.batch_id);
    await tab.locator(`[data-job-id="${job}"]`).click();await tab.locator('#library-tab').click();
    await restored;await tab.waitForTimeout(100);
    assert.equal(await tab.locator('#library-page').isVisible(),true);assert.equal(await tab.locator('#task-page').isVisible(),false);await tab.close();
    check('rapid record opening shares one restore and late data retains the newer navigation');
    tab=await probe();
    await tab.route('**/api/import/'+batch.batch_id,route=>route.fulfill({status:404,json:{detail:'素材已不可用'}}));
    await tab.locator(`[data-job-id="${job}"]`).click();
    await tab.waitForFunction(()=>document.querySelector('#toast').textContent.includes('无法恢复任务'));
    assert.equal(await tab.locator('.task-tab').count(),0);
    await tab.reload();await tab.waitForSelector('html[data-ready=true]');
    assert.equal(await tab.locator('.task-tab').count(),0);await tab.close();
    check('failed restoration leaves no empty or persisted ghost task');
    const removedDuringRestore=(await post('/api/jobs/'+job+'/retry')).job_id;
    for(let attempt=0;attempt<200;attempt++){
      const state=await(await request.get(base+'/api/jobs/'+removedDuringRestore)).json();
      if(!['queued','running'].includes(state.status))break;
      await new Promise(resolve=>setTimeout(resolve,30));
    }
    tab=await probe();
    await tab.route('**/api/import/'+batch.batch_id,async route=>{await new Promise(resolve=>setTimeout(resolve,700));await route.continue();});
    const removedRow=tab.locator(`.history-row[data-history-id="${removedDuringRestore}"]`);
    await removedRow.locator('.history-item').click();
    await removedRow.locator('[data-run-menu]').click();
    await tab.getByRole('menuitem',{name:'删除记录',exact:true}).click();
    await tab.locator('#task-delete-dialog [data-delete-confirm]').click();
    await removedRow.waitFor({state:'detached'});await tab.waitForTimeout(800);
    assert.equal(await tab.locator('.task-tab').count(),0);await tab.close();
    check('deleting a record cancels its in-flight restoration without recreating a stale task');
    const landscape=await post('/api/examples/landscape/import');
    const mismatch=await post('/api/assets/batches',{asset_ids:[sample.item.id,landscape.item.id]});
    const failedReview=(await post('/api/reviews',{batch_id:mismatch.batch_id,method:'focus',max_edge:600,algorithm:'none',size_match:true})).job_id;
    let failure;
    for(let attempt=0;attempt<200;attempt++){
      failure=await(await request.get(base+'/api/jobs/'+failedReview)).json();
      if(!['queued','running'].includes(failure.status))break;
      await new Promise(resolve=>setTimeout(resolve,30));
    }
    assert.equal(failure.status,'failed');
    tab=await probe();
    let retryCount=0;
    await tab.route('**/api/jobs/'+failedReview,async route=>{await new Promise(resolve=>setTimeout(resolve,180));await route.continue();});
    await tab.route('**/api/jobs/'+failedReview+'/retry',async route=>{retryCount++;await new Promise(resolve=>setTimeout(resolve,180));await route.continue();});
    const retried=tab.waitForResponse(response=>new URL(response.url()).pathname===`/api/jobs/${failedReview}/retry`);
    await tab.locator(`[data-retry-job="${failedReview}"]`).dblclick();
    const retryResponse=await retried;assert.ok(retryResponse.ok());
    const reviewId=(await retryResponse.json()).job_id;
    await tab.waitForTimeout(400);assert.equal(retryCount,1);assert.equal(await tab.locator('.task-tab').count(),1);
    assert.equal((await(await request.get(base+'/api/jobs/'+reviewId)).json()).method,'review_registration');
    await tab.locator('#jobs-tab').click();await tab.locator(`[data-job-id="${reviewId}"]`).click();
    assert.equal(await tab.locator('.task-tab').count(),1);await tab.close();
    check('failed geometry reviews retry once through the review route and reopen their existing task');
    await page.goto(base); await ready();
    if (await page.locator('#tour-skip').isVisible()) await page.locator('#tour-skip').click();
    await page.locator('#jobs-tab').click();
    await chooseOption(page, '#job-filter', 'finished'); await settled();
    let row = page.locator(`.history-row[data-history-id="${job}"]`);
    const open = row.locator('.history-item'); await open.waitFor();
    await page.route('**/api/jobs?limit=200',route=>route.fulfill({status:503,json:{detail:'临时读取失败'}}));
    await page.locator('#refresh-history').click();await page.locator('.jobs-error').waitFor();
    assert.equal(await row.isVisible(),true);
    await page.unroute('**/api/jobs?limit=200');await page.locator('#refresh-history').click();
    await page.locator('.jobs-error').waitFor({state:'detached'});assert.equal(await row.count(),1);
    check('history refresh failure retains rows and a successful retry clears the error');
    const position = await open.boundingBox(); await open.focus(); await settled();
    const focused = await open.boundingBox(); assert.equal(focused.x, position.x); assert.equal(focused.width, position.width);
    await open.hover(); await page.mouse.down();
    await page.waitForFunction(id => document.querySelector(`[data-job-id="${id}"]`).dataset.press === 'true', job);
    const pressed = await open.boundingBox(); assert.equal(pressed.x, position.x); assert.equal(pressed.width, position.width);
    await page.mouse.move(4, 4); await page.mouse.up(); await settled();
    check('running-record focus and press retain the original row position and width');

    let opened = 0;
    await page.route('**/api/jobs/' + job + '/open-folder', async route => { opened++; await route.fulfill({ json: { opened: job } }); });
    await row.locator('[data-run-menu]').click();
    await page.getByRole('menuitem', { name: '打开文件夹', exact: true }).click();
    await page.waitForFunction(() => document.querySelector('#toast').textContent.includes('已打开文件夹'));
    assert.equal(opened, 1);
    check('the real Radix run menu dispatches the job-scoped folder command');

    await open.click(); await page.waitForSelector('.task-tab.active');
    const taskId = await page.locator('.task-tab.active').getAttribute('data-task');
    await page.keyboard.press('Control+s');
    await page.waitForFunction(() => document.querySelector('#toast').textContent.includes('任务已保存'));
    const server=(await (await request.get(base+'/api/system')).json()).workspace_id;
    await page.evaluate(({server,job})=>localStorage.setItem(`photostudio.lastJob.${server}`,job),{server,job});
    await page.locator('#jobs-tab').click(); await page.locator('[data-jobs-view=drafts]').click();
    const saved = page.locator(`.saved-task[data-saved-id="${taskId}"]`); await saved.waitFor();
    await saved.locator('[data-saved-menu]').click();
    await page.getByRole('menuitem', { name: '删除任务', exact: true }).click();
    await page.locator('#task-delete-dialog [data-delete-cancel]').click(); assert.equal(await saved.count(), 1);
    await saved.locator('[data-saved-menu]').click();
    await page.getByRole('menuitem', { name: '删除任务', exact: true }).click();
    await page.locator('#task-delete-dialog [data-delete-confirm]').click(); await saved.waitFor({ state: 'detached' });
    assert.equal((await request.get(base + '/api/jobs/' + job)).status(), 200);
    await page.reload(); await ready(); await page.locator('#jobs-tab').click(); await page.locator('[data-jobs-view=drafts]').click();
    assert.equal(await page.locator(`.saved-task[data-saved-id="${taskId}"]`).count(), 0);
    check('saved-task deletion supports cancel, persists after reload and retains the engine record');

    await page.locator('[data-jobs-view=runs]').click(); await chooseOption(page, '#job-filter', 'finished');
    row = page.locator(`.history-row[data-history-id="${job}"]`); await row.waitFor();
    await row.locator('[data-run-menu]').click(); await page.getByRole('menuitem', { name: '删除记录', exact: true }).click();
    await page.locator('#task-delete-dialog [data-delete-confirm]').click(); await row.waitFor({ state: 'detached' });
    assert.equal((await request.get(base + '/api/jobs/' + job)).status(), 404);
    assert.equal((await request.get(base + '/api/assets/' + sample.item.id)).status(), 200);
    await page.reload(); await ready(); await page.locator('#jobs-tab').click();
    assert.equal(await page.locator(`[data-job-id="${job}"]`).count(), 0);
    check('run deletion removes its generated record across reload while retaining source photos');
    await page.screenshot({ path: path.join(output, 'task-center.png') });
    assert.deepEqual(errors, []);
    await fs.writeFile(path.join(output, 'task-center-report.json'), JSON.stringify({ result: 'PASS', checks, errors }, null, 2));
  } catch (error) { await page.screenshot({ path: path.join(output, 'failure.png') }); throw error; }
  finally { await browser.close(); }
}
if (require.main === module) runAcceptance(main).catch(error => { console.error(error); process.exitCode = 1; });
module.exports = { main };
