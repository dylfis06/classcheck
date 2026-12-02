const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
(async()=>{
  const elements=new Map(),calls=[];
  function element(id){if(!elements.has(id))elements.set(id,{value:'',dataset:{},hidden:true,textContent:'',disabled:false,setAttribute(){},replaceChildren(...children){this.children=children;}});return elements.get(id);}
  const state={classes:[{id:'test',name:'Test',enabled:true}],browser:{state:'signed_in',message:'Signed in',manual_control:false,width:1100,height:850}};
  const context=vm.createContext({document:{hidden:false,getElementById:element,querySelectorAll:()=>[]},window:{location:{href:''}},setInterval(){},Option:function(text,value){return {text,value};},URL,
    fetch:async(path,options)=>{
      if(path==='/api/state')return {ok:true,json:async()=>state};
      if(path==='/api/browser/screen')return {ok:false};
      const data=JSON.parse(options.body);calls.push(data);
      if(data.action==='take_control')state.browser.manual_control=true;
      if(data.action==='release')state.browser.manual_control=false;
      return {ok:true,json:async()=>data.action==='run_test'?{ok:false,message:'Test failed: see Activity.'}:{ok:true}};
    }});
  vm.runInContext(fs.readFileSync('app/browser.js','utf8'),context);
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(element('take-control').textContent,'Take manual control');
  await element('take-control').onclick();
  assert.equal(element('take-control').textContent,'Stop manual control');
  assert.equal(element('run-test').disabled,true);
  assert.equal(element('manual-join').disabled,false);
  await element('manual-join').onclick();
  assert.equal(calls.at(-1).action,'manual_join');
  await element('check-location').onclick();
  assert.equal(calls.at(-1).action,'check_location');
  await element('take-control').onclick();
  assert.equal(element('take-control').textContent,'Take manual control');
  assert.equal(context.window.location.href,'');
  assert.equal(element('run-test').disabled,false);
  assert.equal(element('manual-join').disabled,true);
  await element('retry-warnings').onclick();
  assert.equal(calls.at(-1).action,'retry_warnings');
  await element('run-test').onclick();
  assert.equal(calls.at(-1).action,'run_test');assert.equal(calls.at(-1).class_id,'test');
  assert.equal(element('browser-error').textContent,'Test failed: see Activity.');
  assert.equal(element('browser-error').hidden,false);
  console.log('Manual toggle, stop-in-place, test selection and failure-report UI checks passed.');
})().catch(error=>{console.error(error);process.exitCode=1;});
