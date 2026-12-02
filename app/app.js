const $ = (q, root = document) => root.querySelector(q);
const dayNames = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
let state, settingsDirty = false, lastClassView = '', lastActivityView = '', testRunning=false;
const form = $('#class-form');
const dialog = $('#class-dialog');
const picker = new MapPicker($('#location-map'), (lat, lon) => {
  $('#location-lat').value=lat.toFixed(6); $('#location-lon').value=lon.toFixed(6);
  if (!$('#location-label').value) $('#location-label').value='Pinned location';
});
function text(el, value) { el.textContent = value; }
function flash(message, error = false) {
  const el = error ? $('#error') : $('#notice');
  text(el, message); el.hidden = false;
  if (!error) setTimeout(() => { el.hidden = true; }, 7000);
}
async function api(path, payload) {
  const response = await fetch(path, payload === undefined ? {cache: 'no-store'} : {
    method: 'POST', headers: {'Content-Type': 'application/json', 'X-App-Request': '1'}, body: JSON.stringify(payload)
  });
  if (response.status === 401) { location.href='/login'; throw new Error('Sign in to the dashboard again.'); }
  const value = await response.json();
  if (!response.ok) throw new Error(value.error || 'Request failed.');
  return value;
}
function formatDate(value, zone, options = {}) {
  return new Intl.DateTimeFormat(undefined, {timeZone: zone, month:'short', day:'numeric', hour:'numeric', minute:'2-digit', ...options}).format(new Date(value));
}
function clock(value) {
  const [hours, minutes] = value.split(':').map(Number);
  return `${hours % 12 || 12}:${String(minutes).padStart(2,'0')} ${hours >= 12 ? 'PM' : 'AM'}`;
}
function renderClasses() {
  const area = $('#classes'); area.replaceChildren();
  if (!state.classes.length) {
    const empty = document.createElement('div'); empty.className = 'empty-state panel';
    text(empty, 'Add your first class to get started. Your schedules and browser belong to this account.');
    area.append(empty);
  }
  for (const course of state.classes) {
    const card = $('#class-template').content.firstElementChild.cloneNode(true);
    text($('h3',card), course.name);
    text($('.schedule',card), `${course.days.map(d => dayNames[d]).join(' · ')}  /  ${clock(course.time)} – ${clock(course.end_time)}`);
    text($('.course-zone',card), course.timezone.replaceAll('_',' '));
    const status = $('.course-state',card);
    text(status, course.enabled ? (state.settings.paused ? 'Globally paused' : 'Schedule enabled') : 'Paused');
    status.classList.toggle('disabled', !course.enabled || state.settings.paused);
    const toggle = $('.course-toggle',card); toggle.checked = course.enabled; toggle.setAttribute('aria-label', `Enable schedule for ${course.name}`);
    toggle.onchange = async () => {
      toggle.disabled = true;
      try { await api('/api/classes/save', {...course, enabled: toggle.checked}); $('#error').hidden = true; await refresh(); }
      catch(e) { toggle.checked = course.enabled; flash(e.message, true); }
      finally { toggle.disabled = false; }
    };
    text($('.course-next',card), course.next_run ? `${formatDate(course.next_run.due, course.timezone)}${state.settings.paused ? ' · paused' : ''}` : 'No scheduled run');
    text($('.course-lead',card), `${course.lead_minutes} min before class`);
    text($('.course-join-window',card),course.randomize_join ? `${course.join_early_min}–${course.join_early_max} min before class` : 'At class start');
    text($('.course-location',card),course.location?.enabled ? course.location.label || 'Map pin enabled' : 'Off');
    $('.edit-class',card).onclick = () => openClass(course);
    $('.open-class',card).href = course.url;
    const test=$('.test-class',card);test.disabled=testRunning || !course.enabled || !!state.browser?.manual_control;
    test.setAttribute('aria-label',`Run full join test for ${course.name}`);
    test.onclick=async()=>{
      if(testRunning)return;
      testRunning=true;test.disabled=true;test.textContent='Running full test…';
      try{const result=await api('/api/browser/control',{action:'run_test',class_id:course.id});flash(result.message,!result.ok);}
      catch(error){flash(error.message,true);}
      finally{testRunning=false;test.textContent='Run full join test';test.disabled=!course.enabled || !!state.browser?.manual_control;lastClassView='';await refresh();}
    };

    area.append(card);
  }
}
function renderActivity() {
  const area = $('#activity'); area.replaceChildren();
  if (!state.events.length) {
    const empty = document.createElement('div'); empty.className = 'empty-state';
    const symbol = document.createElement('div'); symbol.className = 'empty-symbol'; text(symbol, '◷');
    const title = document.createElement('strong'); text(title, 'A fresh start.');
    const subtitle = document.createElement('div'); text(subtitle, 'Scheduled dry runs and notification tests will appear here.');
    empty.append(symbol,title,subtitle); area.append(empty); return;
  }
  for (const event of state.events) {
    const row = document.createElement('div'); row.className = 'event';
    const title = document.createElement('strong'); text(title, event.class_name);
    const delivery = document.createElement('span'); delivery.className = `delivery ${event.notification === 'failed' ? 'failed' : ''}`;
    text(delivery, `Discord: ${event.notification}${event.attempts ? ` (${event.attempts}/3)` : ''}`);
    const message = document.createElement('p'); text(message,event.message);
    if(event.action_state==='warning') row.classList.add('warning-event');
    if(event.join_at && event.action_state!=='dry_run') {
      const plan=document.createElement('p');text(plan,`Planned first attempt: ${formatDate(event.join_at,state.settings.timezone,{second:'2-digit'})}`);row.append(plan);
    }
    const timestamp = document.createElement('time'); timestamp.dateTime = event.created_at;
    text(timestamp,formatDate(event.created_at,state.settings.timezone));
    if(event.test_steps?.length){const details=document.createElement('details'),summary=document.createElement('summary'),list=document.createElement('ol');summary.textContent='Full test report';for(const step of event.test_steps){const item=document.createElement('li');item.textContent=step;list.append(item);}details.append(summary,list);row.append(details);}
    row.append(title,delivery,message,timestamp); area.append(row);
    if(event.job_checks){
      const diagnostic=document.createElement('p');
      text(diagnostic,`Checks: ${event.job_checks} · Join click requests: ${event.job_clicks || 0} · Last check: ${formatDate(event.job_last_check,state.settings.timezone,{second:'2-digit'})}`);
      row.insertBefore(diagnostic,timestamp);
      if(event.checks?.length){
        const details=document.createElement('details'), summary=document.createElement('summary'), list=document.createElement('ol');text(summary,'Recent checks');
        for(const check of event.checks){const item=document.createElement('li');text(item,`${formatDate(check.checked_at,state.settings.timezone,{second:'2-digit'})} · ${check.state}: ${check.detail}`);list.append(item);}
        details.append(summary,list);row.append(details);
      }
    }
  }
}
function render() {
  const staging = $('#migration-status');
  if (staging) staging.hidden = !state.maintenance;
  const enabled = state.classes.filter(c => c.enabled);
  text($('#enabled-count'), `${enabled.length} / ${state.classes.length}`);
  text($('#class-count'), state.settings.paused ? 'All schedules globally paused' : 'Class schedules active');
  const next = enabled.filter(c => c.next_run).sort((a,b) => a.next_run.due.localeCompare(b.next_run.due))[0];
  text($('#next-name'),next ? next.name : 'Nothing queued');
  text($('#next-time'),next ? `${formatDate(next.next_run.due, next.timezone)}${state.settings.paused ? ' · paused' : ''}` : 'Enable a class to get started');
  text($('#class-badge'),state.classes.length);
  text($('#notify-state'),state.settings.notifications_enabled ? 'Enabled' : 'Off');
  text($('#notify-detail'),state.discord_configured ? 'Discord webhook configured' : 'Discord webhook needed');
  const browser = state.browser || {state:'unavailable', message:'Browser service is not running.'};
  const browserLabels = {signed_in:'Signed in',sign_in_required:'Sign-in needed',unavailable:'Unavailable',starting:'Starting…',idle:'Not started'};
  const checkedState=browser.auth_state==='sign_in_required' ? 'sign_in_required' : browser.state;
  text($('#browser-state'),browserLabels[checkedState] || checkedState);
  $('#browser-state').className=checkedState==='signed_in'?'signed-in':'amber';
  text($('#browser-detail'),browser.manual_control ? 'Manual control · joining on hold' : browser.message);
  text($('#mode-title'),state.settings.automatic_join ? 'Automatic joining is on.' : 'Reminder mode.');
  text($('#mode-description'),state.settings.automatic_join ? 'Classes try once early, at class start, and 5 minutes after start. Later minute retries stay quiet; confirmed joins still notify you. Check Activity for results.' : 'Automatic joining is off. Connect the Pi browser, complete school MFA, then enable automatic joining.');
  text($('#webhook-help'),state.discord_configured ? 'A notification destination is configured. Webhook delivery settings are managed by the administrator.' : 'Ask the administrator to configure notification destinations in Admin tools.');
  text($('#pause'),state.settings.paused ? '▶ Resume all' : 'Ⅱ Pause all'); $('#pause').disabled = false;
  text($('#last-tick'),state.last_tick ? `Last scheduler tick: ${formatDate(state.last_tick,state.settings.timezone,{second:'2-digit'})}` : 'Scheduler starting…');
  text($('#auth-check-info'),browser.auth_last_check ? `Sign-in check: ${formatDate(browser.auth_last_check,state.settings.timezone)} · ${browserLabels[browser.auth_state] || browser.auth_state} · ${browser.auth_state==='signed_in'?'hourly monitoring':'checking each minute · maximum 3 error alerts'}` : 'Sign-in check: startup and every hour');
  if (!settingsDirty) {
    $('#default-zone').value = state.settings.timezone;
    $('#automatic-join').checked = state.settings.automatic_join;
  }
  if (state.maintenance) {
    text($('#mode-title'),'Migration staging.');
    text($('#mode-description'),'Read-only inspection. Scheduling, browser actions and notification delivery are disabled until staging mode is switched off.');
    text($('#last-tick'),'Scheduler disabled for staging');
    text($('#auth-check-info'),'Sign-in monitoring disabled for staging');
  }
  if (state.scheduler_error) flash(state.scheduler_error,true);
  const classView = JSON.stringify([state.classes, state.settings.paused,state.browser?.manual_control,testRunning]);
  const activityView = JSON.stringify([state.events, state.settings.timezone]);
  if (classView !== lastClassView) { renderClasses(); lastClassView = classView; }
  if (activityView !== lastActivityView) { renderActivity(); lastActivityView = activityView; }
}
async function refresh() {
  try {
    state = await api('/api/state'); render();
    text($('#connection'),'Connected to ClassCheck'); $('#connection-dot').classList.remove('offline');
  } catch(e) {
    text($('#connection'),'Connection lost'); $('#connection-dot').classList.add('offline');
    flash(e.message,true);
  }
}
for (const [day,label] of dayNames.entries()) {
  const wrap = document.createElement('label'); const input = document.createElement('input');
  input.type = 'checkbox'; input.name = 'day'; input.value = day;
  const span = document.createElement('span'); text(span,label); wrap.append(input,span); $('#day-picker').append(wrap);
}
function openClass(course = {}) {
  form.reset(); $('#form-error').hidden = true;
  const values = {id:'',name:'',iclicker_name:course.name || '',course_url:'',time:'09:00',end_time:'09:50',timezone:state.settings.timezone,start_date:'',end_date:'',lead_minutes:5,grace_minutes:10,randomize_join:true,retry_until_end:true,join_early_min:1,join_early_max:3,url:'https://student.iclicker.com/#/login',enabled:false,...course};
  for (const [key,value] of Object.entries(values)) {
    if (key === 'days' || key === 'next_run') continue;
    const control = form.elements.namedItem(key);
    if (control) { if (key === 'enabled' || key === 'randomize_join' || key==='retry_until_end') control.checked = value; else control.value = key === 'skip_dates' ? value.join(', ') : value; }
  }
  const location=course.location || {};
  $('#location-enabled').checked=!!location.enabled;
  $('#location-label').value=location.label || ''; $('#location-lat').value=location.latitude ?? ''; $('#location-lon').value=location.longitude ?? ''; $('#location-accuracy').value=location.accuracy_m ?? 20;
  $('#place-query').value=''; $('#place-results').replaceChildren(); $('#location-details').open=!!location.enabled;
  picker.set(location.latitude,location.longitude);
  for (const input of form.querySelectorAll('[name=day]')) input.checked = (values.days || []).includes(Number(input.value));
  text($('#dialog-title'),course.id ? 'Edit class' : 'Add a class'); $('#delete-class').hidden = !course.id; dialog.showModal();
}
$('#add-class').onclick = () => openClass();
$('#close-dialog').onclick = () => dialog.close();
form.onsubmit = async event => {
  event.preventDefault(); const data = Object.fromEntries(new FormData(form));
  data.days = [...form.querySelectorAll('[name=day]:checked')].map(i => Number(i.value)); delete data.day;
  data.enabled = form.elements.enabled.checked; data.lead_minutes = Number(data.lead_minutes); data.grace_minutes = Number(data.grace_minutes);
  data.randomize_join=form.elements.randomize_join.checked; data.join_early_min=Number(data.join_early_min); data.join_early_max=Number(data.join_early_max);
  data.retry_until_end=form.elements.retry_until_end.checked;
  data.location={enabled:$('#location-enabled').checked,label:$('#location-label').value.trim(),latitude:$('#location-lat').value===''?null:Number($('#location-lat').value),longitude:$('#location-lon').value===''?null:Number($('#location-lon').value),accuracy_m:Number($('#location-accuracy').value)};
  data.skip_dates = data.skip_dates.split(/[,\n]/).map(s => s.trim()).filter(Boolean); if (!data.id) delete data.id;
  const submit = form.querySelector('[type=submit]'); submit.disabled = true;
  try { await api('/api/classes/save',data); dialog.close(); $('#error').hidden = true; await refresh(); }
  catch(e) { text($('#form-error'),e.message); $('#form-error').hidden = false; }
  finally { submit.disabled = false; }
};
$('#delete-class').onclick = async () => {
  if (!confirm(`Delete ${form.elements.name.value}? Activity history will be kept.`)) return;
  try { await api('/api/classes/delete',{id: form.elements.id.value}); dialog.close(); await refresh(); }
  catch(e) { text($('#form-error'),e.message); $('#form-error').hidden = false; }
};
$('#pause').onclick = async () => {
  try { await api('/api/settings',{...state.settings,paused:!state.settings.paused}); await refresh(); }
  catch(e) { flash(e.message,true); }
};
$('#settings-form').oninput = () => { settingsDirty = true; };
$('#settings-form').onsubmit = async event => {
  event.preventDefault();
  try {
    await api('/api/settings',{...state.settings,timezone:$('#default-zone').value.trim(),automatic_join:$('#automatic-join').checked});
    settingsDirty = false; $('#error').hidden = true; flash('Settings saved.'); await refresh();
  } catch(e) { flash(e.message,true); }
};
$('#test-notification').onclick = async () => {
  try { const result = await api('/api/test',{}); $('#error').hidden = true; flash(result.message); await refresh(); }
  catch(e) { flash(e.message,true); }
};
$('#location-details').ontoggle=()=>{if($('#location-details').open)picker.render();};
for(const input of [$('#location-lat'),$('#location-lon')])input.onchange=()=>{
  const lat=$('#location-lat').value,lon=$('#location-lon').value;
  if(lat!==''&&lon!=='')picker.set(Number(lat),Number(lon));
};
$('#place-query').onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();$('#search-place').click();}};
$('#search-place').onclick=async()=>{
  const button=$('#search-place');button.disabled=true;const results=$('#place-results');results.replaceChildren();
  try{
    const response=await api('/api/places/search',{query:$('#place-query').value});
    if(!response.results.length)text(results,'No places found. Try adding the town/state, or enter coordinates.');
    for(const place of response.results){const choice=document.createElement('button');choice.type='button';choice.className='place-result';text(choice,place.label);choice.onclick=()=>{
      $('#location-label').value=place.label;$('#location-lat').value=place.latitude;$('#location-lon').value=place.longitude;picker.set(place.latitude,place.longitude);results.replaceChildren();
    };results.append(choice);}
  }catch(e){text(results,e.message);}finally{button.disabled=false;}
};
refresh(); setInterval(refresh,10000);

api('/api/account').then(user=>{$('#profile-name').textContent=user.display_name?`${user.display_name} (${user.username})`:user.username; $('#profile-name').title=`Signed in as ${user.username}`;$('#admin-link').hidden=user.role!=='admin';}).catch(()=>{});

$('#retry-warnings').onclick=async()=>{const button=$('#retry-warnings');button.disabled=true;try{const result=await api('/api/browser/control',{action:'retry_warnings'});flash(result.message);await refresh();}catch(error){flash(error.message,true);}finally{button.disabled=false;}};

$('#feedback-form').onsubmit=async event=>{event.preventDefault();const button=event.currentTarget.querySelector('button');button.disabled=true;try{const result=await api('/api/feedback',{message:$('#feedback-message').value});$('#feedback-result').textContent=result.message;$('#feedback-message').value='';}catch(error){$('#feedback-result').textContent=error.message;}finally{button.disabled=false;}};
