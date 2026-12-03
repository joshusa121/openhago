// CASES supplied from the fictional cases.json, no identities entered.
await openTab('https://www.comwel.or.kr/comwel/paym/insu/chek3.jsp');
const guide = await snapshot(page);
console.log(guide.tree);
console.log('GUIDE ' + JSON.stringify({source:'comwel',tree:guide.tree}));
for (const c of CASES) {
  await page.getByRole('textbox', {name:'보수총액', exact:true}).fill(String(c.employment_base));
  console.log((await snapshot(page)).diff);
  await page.getByRole('link', {name:'고용보험료 계산하기', exact:true}).click();
  const result = await snapshot(page);
  console.log(result.diff);
  console.log('OBSERVATION ' + JSON.stringify({employee:c.employee, source:'comwel', input:c.employment_base, tree:result.tree}));
}
