const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
const body=fs.readFileSync('app/browser.py','utf8').match(/result = self\.script\(controls \+ r"""([\s\S]*?)""", include_join\)/)[1];
const source="const joins=[],ready=[],leaves=[];const visible=e=>e&&e.getClientRects().length&&getComputedStyle(e).visibility!=='hidden';"+body;
function snapshot(message){const node={innerText:message,disabled:false,getClientRects:()=>[{}],getAttribute:()=>null};return vm.runInNewContext(`(function(){${source}})()`,{location:{href:'https://student.iclicker.com/#/class/example'},innerWidth:1100,innerHeight:850,getComputedStyle:()=>({visibility:'visible'}),document:{querySelector:()=>null,querySelectorAll:selector=>selector==='h2'||selector.includes('.session-status')?[node]:[]}});}
assert.equal(snapshot('Your instructor has ended the class.').sessionEnded,true);
assert.equal(snapshot('Class has ended.').sessionEnded,true);
assert.equal(snapshot('Your instructor has not started the class.').sessionEnded,true);
assert.equal(snapshot('When your class has ended, return to Courses.').sessionEnded,false);
assert.equal(snapshot("You're checked in!").checkedIn,true);
assert.equal(snapshot("You're checked in!").sessionEnded,false);
console.log('Explicit session-end detection and checked-in marker checks passed.');
