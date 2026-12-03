// CASES supplied from examples/payroll/official-comparison/cases.json.
await openTab('https://www.4insure.or.kr/pbiz/ntcn/inscSmlCalcView.do');
console.log((await snapshot(page, {interactive:true})).tree);
for (const tabName of ['국민연금', '건강보험', '고용보험', '전체']) {
  await page.getByRole('link', {name:tabName, exact:true}).click();
  const guide = await snapshot(page);
  console.log(guide.diff);
  console.log('GUIDE ' + JSON.stringify({tab:tabName,tree:guide.tree}));
}
for (const c of CASES) {
  await page.getByRole('textbox', {name:'월 급여 입력', exact:true}).fill(String(c.wage));
  console.log((await snapshot(page)).diff);
  await page.getByRole('button', {name:'계산', exact:true}).click();
  const result = await snapshot(page);
  console.log(result.diff);
  console.log('OBSERVATION ' + JSON.stringify({employee:c.employee, source:'4insure-all', input:c.wage, tree:result.tree}));
}
await page.getByRole('link', {name:'국민연금', exact:true}).click();
console.log((await snapshot(page)).diff);
for (const c of CASES.filter(c => c.pension_base !== c.wage)) {
  await page.getByRole('textbox', {name:'월 급여 입력', exact:true}).fill(String(c.pension_base));
  console.log((await snapshot(page)).diff);
  await page.getByRole('button', {name:'계산', exact:true}).click();
  const result = await snapshot(page);
  console.log(result.diff);
  console.log('OBSERVATION ' + JSON.stringify({employee:c.employee, source:'4insure-pension', input:c.pension_base, tree:result.tree}));
}
