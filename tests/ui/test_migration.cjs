const fs=require('fs'),assert=require('assert'),path=require('path');
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const html=fs.readFileSync(path.resolve(__dirname,'../../homeassistant/custom_components/etcore/www/etcore.html'),'utf8');
const fixture=()=>{
 window.requests=[];window.records={};
 const host=document.createElement('home-assistant');document.documentElement.append(host);
 host.hass={user:{is_admin:true},states:{},themes:{darkMode:false},connection:{subscribeEvents:async()=>()=>{},sendMessagePromise:async msg=>{
  window.requests.push(msg);
  if(msg.type==='etcore/diag')return {hubs:[{port:25000,encrypted:true,event_n:1,events:[],devices:[],rx_count:0}]};
  if(msg.type==='config/entity_registry/list')return [{entity_id:'sensor.source',platform:'mqtt'},{entity_id:'sensor.target',platform:'etcore'}];
  if(msg.type==='etcore/migration'){
   if(msg.action==='list')return structuredClone(window.records);
   if(msg.action==='prepare'){const record={plan:{original:msg.original,candidate:msg.candidate},phase:'review'};window.records.fixture=record;return {plan_id:'fixture',record};}
   if(!msg.confirm)throw Error('Missing confirmation');
   window.records.fixture.phase=msg.action==='apply'?'applied':'rolled_back';return structuredClone(window.records.fixture);
  }
  return [];
 }},callService:()=>{throw Error('Unexpected hardware service call')}};
};
(async()=>{
 const browser=await chromium.launch({headless:true});const page=await browser.newPage();const errors=[];page.on('pageerror',e=>errors.push(e.message));
 await page.route('**/*',route=>route.request().url()==='http://fixture.invalid/'?route.fulfill({contentType:'text/html',body:html.replace('<head>','<head><script>('+fixture.toString()+')();</script>')}):route.abort());
 await page.goto('http://fixture.invalid/');await page.locator('#migrate-open').click();
 assert(await page.locator('#migration-dialog').evaluate(e=>e.open));assert(await page.locator('#migration-apply').isDisabled());
 assert(!(await page.evaluate(()=>requests)).some(m=>m.type==='etcore/migration'&&['apply','rollback'].includes(m.action)));
 await page.locator('#migration-prepare').click();await page.waitForFunction(()=>document.querySelector('#migration-review').textContent.includes('sensor.source'));
 assert(await page.locator('#migration-apply').isDisabled());await page.locator('#migration-confirm').check();assert(await page.locator('#migration-apply').isEnabled());
 await page.locator('#migration-apply').click();await page.waitForFunction(()=>records.fixture.phase==='applied');
 assert(await page.locator('#migration-rollback').isDisabled());await page.locator('#migration-confirm').check();await page.locator('#migration-rollback').click();await page.waitForFunction(()=>records.fixture.phase==='rolled_back');
 assert.deepEqual(errors,[]);await browser.close();console.log('Offline browser: read-only opening, plan review, explicit apply and rollback passed.');
})().catch(e=>{console.error(e);process.exit(1)});
