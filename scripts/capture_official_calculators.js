// Run with Aside CLI: aside repl --file <generated-script.js>.
// CASES is supplied from the fictional cases.json by the capture command.
// Only UI actions and accessibility snapshots; no private calculation APIs.
await openTab('https://hometax.go.kr/websquare/websquare.html?w2xPath=/ui/pp/index_pp.xml&menuCd=index3');
console.log((await snapshot(page, {interactive:true})).tree);
await page.getByRole('textbox', {name:'검색어를 입력하세요!'}).fill('근로소득 간이세액표');
console.log((await snapshot(page, {interactive:true})).diff);
await page.getByRole('button', {name:'검색', exact:true}).click();
console.log((await snapshot(page, {interactive:true})).diff);
await sleep(2000); // Search results load after the search shell.
const searchSnapshot = await snapshot(page, {interactive:true});
console.log(searchSnapshot.diff);
const menuRef = searchSnapshot.tree.match(/link "세금신고 원천세 신고 > 근로 소득 간이 세액표" \[ref=([^\]]+)\]/)[1];
await page.locator(menuRef).click();
console.log((await snapshot(page)).diff);
for (const c of CASES) {
  console.log('CASE_INPUT ' + JSON.stringify(c));
  await page.getByRole('textbox', {name:'월 급여액', exact:true}).fill(String(c.wage));
  console.log((await snapshot(page, {interactive:true})).diff);
  await page.getByRole('combobox', {name:'전체 공제대상 가족 수 (본인 포함)', exact:true}).selectOption(String(c.family));
  console.log((await snapshot(page, {interactive:true})).diff);
  await page.getByRole('combobox', {name:'전체 공제대상 가족 중 8세 이상 20세 이하 자녀 수', exact:true}).selectOption(String(c.children));
  console.log((await snapshot(page, {interactive:true})).diff);
  await page.getByRole('button', {name:'조회', exact:true}).click();
  console.log('RESULT ' + c.employee);
  const result = await snapshot(page);
  console.log(result.diff);
  console.log('OBSERVATION ' + JSON.stringify({employee:c.employee, source:'hometax', input:c, tree:result.tree}));
}
