// Optional UI acceptance test. Install Playwright separately, then launch against a test server.
const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const path=require('node:path');
(async()=>{
 const browser=await chromium.launch({channel:process.env.BROWSER_CHANNEL||'msedge',headless:true});
 try{
   const page=await browser.newPage({viewport:{width:1366,height:940}});
   const errors=[];
   page.setDefaultTimeout(6000);
   page.on('pageerror',e=>errors.push(String(e)));
   await page.goto(process.env.TEST_URL||'http://127.0.0.1:8766');
   const click=async s=>page.locator(s).first().click();
   const see=async text=>page.getByText(text,{exact:false}).first().waitFor();
   const check=async s=>assert.equal(await page.locator(s).count()>0,true,s);
   await see('CAL-01');
   if(process.env.PREVIEW)await page.screenshot({path:path.join(process.env.PREVIEW,'workbench.png'),fullPage:true});
   await check('[data-index="5"] .regressed');
   await click('#detail details summary');
   await click('[data-ver="v2"]');await check('#detail .diagnosis.pass');
   await click('[data-level="reply"]');await page.waitForSelector('#detail .diagnosis.unknown');
   await click('[data-level="state"]');await page.waitForSelector('#detail .diagnosis.pass');
   await page.selectOption('#filter','regressed');await check('#detail .diagnosis.fail');
   await page.setViewportSize({width:390,height:844});
   assert.equal(await page.evaluate(()=>document.body.scrollWidth<=innerWidth),true);
   await page.setViewportSize({width:1366,height:940});
   await click('[data-page="cases"]'); await click('[data-suite="sql"]');await see('SQL-04');
   await click('[data-index="3"]');await check('#detail .diagnosis.fail');
   const [download]=await Promise.all([page.waitForEvent('download'),click('[data-do="export"]')]);
   const report=JSON.parse(require('node:fs').readFileSync(await download.path(),'utf8'));
   assert.equal(report.suite,'sql');assert.equal(report.stats.v2.passed,4);
   await click('[data-do="new"]');await page.selectOption('#which','support');await click('#setup .primary');await see('SUP-01');
   await click('[data-do="rerun"]');await page.waitForSelector('#dialog:not([open])',{state:'attached'});
   await click('[data-page="history"]');await see('最近 100 次实验');
   await click('[data-run]');await see('SUP-01');
   await click('[data-do="new"]');await page.selectOption('#which','http');
   await click('#setup .primary');await page.locator('#list').getByText('HTTP-01',{exact:false}).first().waitFor();
   assert.match(await page.locator('.metrics').innerText(),/66.7%/);
   assert.match(await page.locator('.metrics').innerText(),/100%/);
   if(process.env.REPLAY){
     await click('[data-do="new"]');await page.selectOption('#which','replay');
     await page.locator('#replay-file').setInputFiles(path.resolve(__dirname,'../examples/replay.json'));
     await page.waitForFunction(()=>document.querySelector('#replay-text').value.includes('outputs'));
     await click('#setup .primary');await page.locator('.eyebrow').filter({hasText:'导入记录'}).waitFor();
     await check('#list .case-row.sel');
   }
   assert.deepEqual(errors,[]);
   console.log('Verified calendar, evidence filters, mobile, SQL, export, support, history, HTTP and optional replay');
 }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
