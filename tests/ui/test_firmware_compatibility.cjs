const fs=require('fs'),vm=require('vm'),assert=require('assert');
const html=fs.readFileSync(require('path').resolve(__dirname,'../../homeassistant/custom_components/etcore/www/etcore.html'),'utf8');
const code=html.split('// BEGIN FIRMWARE COMPATIBILITY')[1].split('// END FIRMWARE COMPATIBILITY')[0];
const context={};vm.createContext(context);vm.runInContext(code,context);const check=context.firmwareEvidence;
let cases=0;
for(const [version,expected] of [['0.4.3','older'],['0.4.7','older'],['0.4.10','older'],['0.5.0','match'],['0.5.1','newer'],['0.10.0','newer'],['1.0.0','newer'],[undefined,'unknown'],['','unknown'],['0.5.0-dev','unknown'],['banana','unknown'],[4,'unknown'],['0.05.0','unknown'],['99999999999999999999.0.0','unknown']]){
 assert.equal(check({hello:{lib:version},online:true}).comparison,expected);cases++;
}
for(const ota of [undefined,{},null,{ready:'true'},{ready:1},[]]){
 assert.equal(check({hello:{ota},firmware_status:{ota_ready:false},online:true}).ota,'Not reported');cases++;
}
assert.equal(check({hello:{ota:{ready:false}},online:true}).ota,'Reported not ready');cases++;
assert.equal(check({hello:{ota:{ready:true}},online:true}).ota,'Reported ready');cases++;
assert.equal(check({hello:{ota:{ready:true}},online:false}).ota,'Last report: reported ready');cases++;
assert.equal(check({hello:{lib:'0.4.7'},gateway_id:'gateway'}).comparison,'child');cases++;
assert.equal(check({hello:{lib:'0.4.7'},online:false}).connection,'Offline — last reported versions');cases++;
assert.equal(check({hello:{lib:'0.4.3',fw:'application-20'},online:true}).firmware,'application-20');cases++;
assert(!html.includes('u > 1e5'));cases++;
console.log(cases+' compatibility cases passed');
