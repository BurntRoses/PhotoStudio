// Exercise the visible listbox while the native select remains the value owner.
async function chooseOption(page, selector, value) {
  const select = page.locator(selector);
  const index = await select.evaluate((el, value) =>
    [...el.options].filter(option => !option.disabled && !option.parentElement.disabled)
      .findIndex(option => option.value === value), value);
  if (index < 0) throw new Error(`Missing option ${value} in ${selector}`);
  const closed = select.locator('xpath=ancestor::details[not(@open)]');
  while (await closed.count()) await closed.first().locator(':scope > summary').click();
  const trigger = select.locator('xpath=following-sibling::*[1]').locator('.select-trigger');
  await trigger.click();
  const menu = page.getByRole('listbox');
  await menu.waitFor({state:'visible'});
  await page.keyboard.press('Home');
  const focused = i => page.waitForFunction(i => [...document.querySelectorAll('.select-listbox [role=option]:not([data-disabled])')][i] === document.activeElement, i);
  await focused(0);
  for (let i = 0; i < index; i++) { await page.keyboard.press('ArrowDown'); await focused(i + 1); }
  await page.keyboard.press('Enter');
  await menu.waitFor({state:'hidden'});
}
async function chooseMethod(page, id) {
  if(!await page.locator('#processing-page').isVisible())await page.locator('#workflow-method').click();
  if(await page.locator('#processing-advanced-label').isVisible())await page.locator('#processing-current').check();
  await page.locator(`[data-processing="${id}"]`).click();
  if (await page.locator('#switch-tool-dialog').isVisible())
    await page.locator('#switch-tool-current').click();
  await page.waitForFunction(id => document.querySelector('#mobile-module').value === id, id);
}
async function chooseStage(page, id) {
  await page.locator('#workflow-stage-menu').click();
  await page.locator(`.stage-menu [data-stage="${id}"]`).click();
  await page.locator('.stage-menu').waitFor({state:'hidden'});
  await page.waitForFunction(id => document.body.dataset.workflowStage === id, id);
}
module.exports = { chooseOption, chooseMethod, chooseStage };
