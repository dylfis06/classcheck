const byId = id => document.getElementById(id);
let busy = false, screenWidth = 1100, screenHeight = 711, released = false, imageUrl = null, refreshing = false, manual = false;
function showError(message) { byId('browser-error').textContent = message; byId('browser-error').hidden = false; }
async function control(data) {
  if (busy) return;
  busy = true;
  try {
    const response = await fetch('/api/browser/control', {method:'POST', headers:{'Content-Type':'application/json','X-App-Request':'1'},body:JSON.stringify(data)});
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || 'Browser request failed.');
    if(result.ok===false){showError(result.message || 'Test failed; see Activity.');return;}
    byId('browser-error').hidden = true;
    byId('browser-notice').textContent=result.message || '';
    byId('browser-notice').hidden=!result.message;
  } catch(e) { showError(e.message); }
  finally { busy = false; }
}
async function refreshBrowser() {
  if (refreshing || released || document.hidden) return;
  refreshing = true;
  try {
    const response = await fetch('/api/state',{cache:'no-store'});
    if(response.status===401){location.href='/login';return;}
    if (!response.ok) throw new Error('Dashboard sign-in is required.');
    const state = await response.json(), browser = state.browser;
    manual = !!browser.manual_control;
    byId('take-control').textContent=manual?'Stop manual control':'Take manual control';
    byId('take-control').setAttribute('aria-pressed',String(manual));
    const selection=byId('test-class'), chosen=selection.value;
    const options=state.classes.filter(course=>course.enabled);
    const key=JSON.stringify(options.map(course=>[course.id,course.name]));
    if(selection.dataset.options!==key){selection.replaceChildren(...options.map(course=>new Option(course.name,course.id)));selection.value=options.some(course=>course.id===chosen)?chosen:(options[0]?.id || '');selection.dataset.options=key;}
    byId('run-test').disabled=busy || manual || !selection.value || ['unavailable','starting'].includes(browser.state);

    byId('browser-status').textContent = `${browser.message}${browser.manual_control ? ' · Manual control' : ''}`;
    byId('browser-status').className=browser.state==='signed_in'?'signed-in':'amber';
    byId('browser-origin').textContent = browser.origin || '';
    const available = browser.state !== 'unavailable' && browser.state !== 'starting';
    for (const button of document.querySelectorAll('#login,#courses,#take-control,#check-location')) button.disabled = !available;
    byId('manual-join').disabled=!available || !manual || busy;
    byId('retry-warnings').disabled=busy;
    for (const button of document.querySelectorAll('#type-form button,.browser-keys button')) button.disabled = !available || !manual;
    byId('control-mode').textContent = manual ? 'Manual control: automatic joins are on hold. Finish & resume to continue.' : 'Watch mode: automatic joining continues while this tab is open.';
    if (available) {
      const image = await fetch('/api/browser/screen',{cache:'no-store'});
      if (image.ok) {
        const nextUrl = URL.createObjectURL(await image.blob());
        const loaded = new Image(); loaded.src=nextUrl; await loaded.decode();
        screenWidth = Number(image.headers.get('X-Browser-Width')) || loaded.naturalWidth;
        screenHeight = Number(image.headers.get('X-Browser-Height')) || loaded.naturalHeight;
        byId('screen').src = nextUrl;
        if (imageUrl) URL.revokeObjectURL(imageUrl);
        imageUrl = nextUrl; byId('screen-placeholder').hidden = true;
      }
    }
  } catch(e) { showError(e.message); }
  finally { refreshing = false; }
}
byId('login').onclick = () => control({action:'login'});
byId('check-location').onclick=async()=>{await control({action:'check_location'});await refreshBrowser();};
byId('manual-join').onclick=async()=>{await control({action:'manual_join'});await refreshBrowser();};
byId('retry-warnings').onclick=async()=>{await control({action:'retry_warnings'});await refreshBrowser();};
byId('courses').onclick = () => control({action:'courses'});
byId('take-control').onclick = async () => {await control({action:manual?'release':'take_control'}); await refreshBrowser();};
byId('release').onclick = async () => {
  if (busy) return;
  byId('release').disabled=true;byId('release').textContent='Checking sign-in…';
  await control({action:'release'});
  byId('release').disabled=false;byId('release').textContent='Finish & resume automation';
  if (!byId('browser-error').hidden) return;
  released = true; window.location.href = '/';
};
byId('run-test').onclick=async()=>{
  if(busy)return;
  byId('run-test').disabled=true;byId('run-test').textContent='Running full test…';
  await control({action:'run_test',class_id:byId('test-class').value});
  byId('run-test').textContent='Run full join test';await refreshBrowser();
};
byId('screen').onclick = event => {
  if (!imageUrl || !manual) return;
  const bounds = event.currentTarget.getBoundingClientRect();
  control({action:'click',x:Math.floor((event.clientX-bounds.left)*screenWidth/bounds.width),y:Math.floor((event.clientY-bounds.top)*screenHeight/bounds.height)});
};
byId('type-form').onsubmit = async event => {
  event.preventDefault(); if (busy) return;
  if (!manual) return;
  const input = byId('type-text'), value = input.value; input.value = '';
  if (value) await control({action:'text',text:value});
};
for (const button of document.querySelectorAll('.browser-keys button')) button.onclick = () => control(button.dataset.key ? {action:'key',key:button.dataset.key} : {action:button.dataset.action,delta:Number(button.dataset.delta || 0)});
byId('screen').onkeydown = event => {
  if (!manual) return;
  if (['Tab','Enter','Backspace','Escape','ArrowLeft','ArrowRight','ArrowUp','ArrowDown','Delete'].includes(event.key)) {
    event.preventDefault(); control({action:'key',key:event.key});
  }
};
refreshBrowser(); setInterval(refreshBrowser,2000);

fetch('/api/account',{cache:'no-store'}).then(response=>response.ok?response.json():null).then(user=>{
  const identity=document.getElementById('profile-name');
  if(user && identity){identity.textContent=user.display_name?`${user.display_name} (${user.username})`:user.username;identity.title=`Signed in as ${user.username}`;}
}).catch(()=>{});
