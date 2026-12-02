// Optional real-browser check: CHROME_BINARY may select the target Chromium.
// Uses only a temporary profile and a localhost page; never opens iClicker.
const assert=require('node:assert/strict');
const fs=require('node:fs/promises');
const os=require('node:os');
const path=require('node:path');
const http=require('node:http');
const {spawn}=require('node:child_process');
const {once}=require('node:events');
const delay=ms=>new Promise(resolve=>setTimeout(resolve,ms));
(async()=>{
  const profile=await fs.mkdtemp(path.join(os.tmpdir(),'classcheck-location-'));
  const server=http.createServer((req,res)=>res.end('<h1>Isolated location fixture</h1>'));
  server.listen(0,'127.0.0.1');await once(server,'listening');
  const origin=`http://127.0.0.1:${server.address().port}`;
  let chrome,ws;
  try {
    chrome=spawn(process.env.CHROME_BINARY||'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',[
      '--headless=new','--no-first-run','--no-default-browser-check','--disable-background-networking',
      '--remote-debugging-port=0',`--user-data-dir=${profile}`,'about:blank'
    ],{windowsHide:true,stdio:'ignore'});
    chrome.on('error',()=>{});
    let port;
    for(let i=0;i<100;i++){
      try {port=Number((await fs.readFile(path.join(profile,'DevToolsActivePort'),'utf8')).split('\n')[0]);break;}catch{}
      await delay(100);
    }
    assert.ok(port,'Chrome did not start; set CHROME_BINARY to an installed browser');
    const targets=await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
    ws=new WebSocket(targets.find(t=>t.type==='page').webSocketDebuggerUrl);
    await once(ws,'open');let sequence=0;const pending=new Map();
    ws.addEventListener('message',event=>{
      const response=JSON.parse(event.data),task=pending.get(response.id);
      if(task){pending.delete(response.id);response.error?task.reject(new Error(response.error.message)):task.resolve(response.result);}
    });
    const command=(method,params={})=>new Promise((resolve,reject)=>{
      const id=++sequence;pending.set(id,{resolve,reject});ws.send(JSON.stringify({id,method,params}));
    });
    await command('Page.enable');
    await command('Page.navigate',{url:origin});
    for(let i=0;i<50;i++){
      const result=await command('Runtime.evaluate',{expression:'location.origin',returnByValue:true});
      if(result.result.value===origin)break;
      await delay(100);
    }
    const source=await fs.readFile('app/browser.py','utf8');
    const cookieScript=source.split('COOKIE_DISMISS_SCRIPT = r"""')[1].split('"""')[0];
    const evaluate=async expression=>{
      const result=await command('Runtime.evaluate',{expression,awaitPromise:true,returnByValue:true});
      assert.ok(!result.exceptionDetails,JSON.stringify(result.exceptionDetails));
      return result.result.value;
    };
    await command('Page.addScriptToEvaluateOnNewDocument',{source:`(function(){${cookieScript}})();`});
    await evaluate(`(function(){${cookieScript}})()`);
    const put=async html=>evaluate(`document.body.innerHTML=${JSON.stringify(html)}`);
    const dismiss=()=>evaluate(`(function(){${cookieScript}})()`);
    await put('<div id="onetrust-banner-sdk">Cookies <button onclick="window.accepted=true">Accept all</button><button class="onetrust-close-btn-handler" aria-label="Close" onclick="this.parentElement.remove()">×</button></div>');
    assert.equal(await dismiss(),1);
    assert.equal(await evaluate('!!window.accepted'),false);
    await put('<section role="dialog"><h2>Cookie preferences</h2><button aria-label="Close" onclick="this.parentElement.remove()">×</button></section><section role="dialog" id="mfa"><h2>Verify your identity</h2><button aria-label="Close" onclick="this.parentElement.remove()">×</button></section>');
    assert.equal(await dismiss(),1);
    assert.equal(await evaluate('!!document.getElementById("mfa")'),true);
    await put('<div id="cookie-banner" class="cookie-banner" style="display:none"><button aria-label="Close" onclick="this.parentElement.remove()">×</button></div>');
    assert.equal(await dismiss(),0);
    await evaluate('document.getElementById("cookie-banner").style.display="block"');
    await delay(200);
    assert.equal(await evaluate('!!document.getElementById("cookie-banner")'),false);
    await put('<div role="dialog"><h2>Cookies and sign-in</h2><input type="password"><button aria-label="Close" onclick="this.parentElement.remove()">×</button></div>');
    assert.equal(await dismiss(),0);
    await command('Page.navigate',{url:origin+'/signed-out'});
    for(let i=0;i<50;i++){
      if(await evaluate('location.pathname==="/signed-out" && !!document.body && !!window.__classcheckDismissCookies'))break;
      await delay(100);
    }
    await put('<div id="onetrust-banner-sdk">Cookies<button aria-label="Close" onclick="this.parentElement.remove()">×</button></div>');
    await delay(200);
    assert.equal(await evaluate('!!document.getElementById("onetrust-banner-sdk")'),false);
    console.log('PASS: real browser closes cookie X without accepting, ignores MFA/hidden forms, observes delayed banners and reinstalls after navigation.');
    const script=source.split('    def location_diagnostics(self):')[1].split('    def screenshot(self):')[0]
      .split('return self.script("""')[1].split('""", expected)')[0].replace('https://student.iclicker.com',origin);
    const probe=async expected=>{
      const result=await command('Runtime.evaluate',{expression:`(function(){${script}})(${JSON.stringify(expected)})`,awaitPromise:true,returnByValue:true});
      assert.ok(!result.exceptionDetails,'Location script threw an exception');
      return result.result.value;
    };
    await command('Browser.setPermission',{permission:{name:'geolocation'},setting:'granted',origin});
    await command('Emulation.setGeolocationOverride',{latitude:40.5,longitude:-74.25,accuracy:20});
    assert.deepEqual(await probe([40.5,-74.25,20]),{state:'available',override_matches:true,accuracy_m:20});
    await command('Emulation.setGeolocationOverride',{latitude:45,longitude:-69,accuracy:30});
    assert.equal((await probe([40.5,-74.25,20])).override_matches,false);
    await command('Browser.setPermission',{permission:{name:'geolocation'},setting:'denied',origin});
    assert.equal((await probe([40.5,-74.25,20])).state,'permission_denied');
    await command('Emulation.clearGeolocationOverride');
    console.log('PASS: real headless browser location readback, override change/mismatch and permission-denial detection (localhost fixture).');
  } finally {
    if(ws)ws.close();
    if(chrome&&chrome.exitCode===null){chrome.kill();await Promise.race([once(chrome,'exit'),delay(3000)]);}
    server.close();
    assert.ok(path.resolve(profile).startsWith(path.resolve(os.tmpdir())+path.sep+'classcheck-location-'));
    await fs.rm(profile,{recursive:true,force:true,maxRetries:10,retryDelay:200});
  }
})().catch(error=>{console.error(error);process.exitCode=1;});
