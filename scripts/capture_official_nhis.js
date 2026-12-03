// CASES supplied from the fictional cases.json.
// NHIS incorrectly hides the result region from its accessibility tree.
// The detail toggle and amounts were first visually verified (nhis-F06.png).
// Read rendered body text only after opening that detail region, never JS state.
for (const c of CASES) {
  await openTab('https://www.nhis.or.kr/nhis/minwon/retrieveJobCalcView.do');
  console.log((await snapshot(page, {interactive:true})).tree);
  await page.getByRole('textbox', {name:'보수월액(월)', exact:true}).fill(String(c.health_base));
  console.log((await snapshot(page)).diff);
  await page.getByRole('button', {name:'계산하기', exact:true}).click();
  console.log((await snapshot(page)).diff);
  // 1440x900 default viewport, screenshot-observed detail toggle.
  await page.mouse.click(720, 677);
  const result = await snapshot(page);
  console.log(result.diff);
  const body = await page.locator('body').innerText();
  console.log('OBSERVATION ' + JSON.stringify({employee:c.employee, source:'nhis', input:c.health_base, tree:result.tree, visible_body:body}));
  await closeTab(page);
}
