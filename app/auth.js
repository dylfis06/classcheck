const loginForm=document.getElementById('login-form'), recoveryForm=document.getElementById('recovery-form');
if(recoveryForm && ['username','password'].includes(location.hash.slice(1))) document.getElementById('kind').value=location.hash.slice(1);
const form=loginForm || recoveryForm;
form.addEventListener('submit',async event=>{
  event.preventDefault(); const button=form.querySelector('button[type=submit]'), message=document.getElementById('auth-message'); button.disabled=true; message.hidden=true;
  try {
    const payload=Object.fromEntries(new FormData(form));
    if(loginForm)payload.remember=document.getElementById('remember').checked;
    const response=await fetch(loginForm?'/api/login':'/api/recovery',{method:'POST',headers:{'Content-Type':'application/json','X-App-Request':'1'},body:JSON.stringify(payload)});
    const result=await response.json(); if(!response.ok) throw new Error(result.error || 'Request failed.');
    if(loginForm) location.href='/'; else {message.textContent=result.message;message.className='notice';message.hidden=false;form.reset();}
  } catch(error){message.textContent=error.message;message.className='error';message.hidden=false;}
  finally {button.disabled=false;}
});
