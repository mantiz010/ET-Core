const fs=require('fs'),assert=require('assert'),path=require('path');
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const html=fs.readFileSync(path.resolve(__dirname,'../../homeassistant/custom_components/etcore/www/etcore.html'),'utf8');
function fixture(){
 const host=document.createElement('home-assistant');document.documentElement.append(host);
 host.hass={auth:{accessToken:'fixture-only',expired:false},user:{is_admin:true},states:{},themes:{darkMode:false},connection:{subscribeEvents:async()=>()=>{},sendMessagePromise:async m=>m.type==='etcore/diag'?{hubs:[{entry_id:'fixture',encrypted:true,devices:[],events:[]}]}:[]},callService:()=>{throw Error('Unexpected live control')}};
}
const plan=()=>({plan_id:'fixture-plan',phase:'review',created:1,target:{device_id:'bench',firmware:'old',hardware:{board_id:'reviewed-bench'}},target_version:'new',image:{size:512,sha256:'a'.repeat(64)},backup_sha256:'b'.repeat(64),progress:0});
(async()=>{
 const browser=await chromium.launch({headless:true});
 for(const width of [412,1280]){
 const page=await browser.newPage({viewport:{width,height:900}}),errors=[],calls=[];let ready=false,current=null;
 page.on('pageerror',e=>errors.push(e.message));
 await page.route('**/*',async route=>{
  const req=route.request(),url=new URL(req.url());
  if(url.origin!=='http://fixture.invalid')throw Error('Real network access attempted');
  if(url.pathname==='/')return route.fulfill({contentType:'text/html',body:html.replace('<head>','<head><script>('+fixture.toString()+')();</script>')});
  if(!url.pathname.startsWith('/etcore/api/ota'))return route.abort();
  calls.push({path:url.pathname,method:req.method()});let response;
  if(req.method()==='GET')response={devices:[{id:'bench',ready,reason:ready?'Hardware metadata available':'Missing hardware metadata'}],plans:current?{[current.plan_id]:current}:{},busy:false};
  else if(url.pathname.endsWith('/prepare')){assert(req.postDataBuffer().includes(Buffer.from('name="backup"')));current=plan();response=current;}
  else if(url.pathname.endsWith('/upload')){const data=req.postDataJSON();assert.equal(data.confirm,true);assert.equal(data.confirm_sha256,'a'.repeat(64));assert.equal(data.password,'fixture-password');current.phase='succeeded';current.progress=100;current.verification='authenticated_reboot_and_version';response={accepted:true};}
  else if(url.pathname.endsWith('/cancel')){current.phase='cancelled';response={cancelled:true};}
  else throw Error('Unexpected endpoint');
  await route.fulfill({contentType:'application/json',body:JSON.stringify(response)});
 });
 await page.goto('http://fixture.invalid/');await page.locator('[data-tab="health"]').click();await page.locator('#ota-open').click();
 await page.waitForFunction(()=>document.querySelector('#ota-eligibility').textContent.includes('Missing'));
 assert(await page.locator('#ota-prepare').isDisabled());assert(!calls.some(c=>c.method==='POST'));
 ready=true;await page.waitForFunction(()=>document.querySelector('#ota-eligibility').textContent.includes('available'));
 for(const key of ['image','manifest','backup','receipt'])await page.locator('#ota-'+key).setInputFiles({name:key+'.bin',mimeType:'application/octet-stream',buffer:Buffer.from('fixture')});
 await page.locator('#ota-prepare').click();await page.waitForFunction(()=>document.querySelector('#ota-review').textContent.includes('reviewed-bench'));
 assert(await page.locator('#ota-upload').isDisabled());await page.locator('#ota-confirm').check();assert(await page.locator('#ota-upload').isDisabled());
 await page.locator('#ota-password').fill('fixture-password');assert(await page.locator('#ota-upload').isEnabled());
 assert.equal(calls.filter(c=>c.path.endsWith('/upload')).length,0);
 assert(!(await page.locator('#ota-dialog').evaluate(e=>e.scrollWidth>e.clientWidth+1)));
 await page.screenshot({path:'/tmp/etcore-ota-review-'+width+'.png'});
 await page.locator('#ota-upload').click();await page.waitForFunction(()=>document.querySelector('#ota-review').textContent.includes('succeeded'));
 assert.equal(await page.locator('#ota-password').inputValue(),'');assert.equal(calls.filter(c=>c.path.endsWith('/upload')).length,1);
 await page.locator('#ota-close').click();await page.locator('#ota-open').click();assert(await page.locator('#ota-upload').isDisabled());
 await page.locator('#ota-prepare').click();await page.waitForFunction(()=>!document.querySelector('#ota-confirmation').classList.contains('hidden'));await page.locator('#ota-cancel').click();
 await page.waitForFunction(()=>document.querySelector('#ota-message').textContent.includes('cancelled'));
 assert.equal(calls.filter(c=>c.path.endsWith('/upload')).length,1);assert.deepEqual(errors,[]);
 await page.close();console.log(width+': missing metadata, review, confirmation, password clearing, outcome and cancellation passed');
 }
 await browser.close();
})().catch(e=>{console.error(e);process.exit(1)});
