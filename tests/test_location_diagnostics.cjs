const assert = require('node:assert/strict');
const fs = require('node:fs');
const source = fs.readFileSync('app/browser.py', 'utf8');
const method = source.split('    def location_diagnostics(self):')[1].split('    def screenshot(self):')[0];
const script = method.split('return self.script("""')[1].split('""", expected)')[0];
const execute = new Function('location', 'navigator', `return function(){${script}}.call(null, arguments[2]);`);
async function probe(position, error, expected=[40.5,-74.25,20], origin='https://student.iclicker.com') {
  return execute({origin}, {geolocation:{getCurrentPosition(ok, fail, options) {
    assert.equal(options.maximumAge,0);
    assert.equal(options.timeout,5000);
    if(error) fail({code:error}); else ok({coords:position});
  }}}, expected);
}
(async()=>{
  assert.deepEqual(await probe({latitude:40.5,longitude:-74.25,accuracy:20}), {state:'available',override_matches:true,accuracy_m:20});
  assert.equal((await probe({latitude:0,longitude:0,accuracy:20})).override_matches,false);
  assert.equal((await probe({},1)).state,'permission_denied');
  assert.equal((await probe({},2)).state,'position_unavailable');
  assert.equal((await probe({},3)).state,'timeout');
  assert.equal((await probe({},null,null,'https://login.example')).state,'wrong_origin');
  console.log('Location API readback: match, mismatch, denied, unavailable, timeout and origin checks passed.');
})().catch(error=>{console.error(error);process.exitCode=1;});
