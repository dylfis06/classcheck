(()=>{
  let preference;try{preference=localStorage.getItem('classcheck-theme');}catch{}
  const dark=preference?preference==='dark':window.matchMedia('(prefers-color-scheme: dark)').matches;
  document.documentElement.dataset.theme=dark?'dark':'light';
  document.addEventListener('DOMContentLoaded',()=>{
    const buttons=document.querySelectorAll('[data-theme-toggle]');
    const label=()=>buttons.forEach(button=>{const active=document.documentElement.dataset.theme==='dark';button.textContent=active?'Light mode':'Dark mode';button.setAttribute('aria-pressed',String(active));});label();
    buttons.forEach(button=>button.onclick=()=>{const next=document.documentElement.dataset.theme==='dark'?'light':'dark';document.documentElement.dataset.theme=next;try{localStorage.setItem('classcheck-theme',next);}catch{}label();});
    const logout=document.getElementById('logout');
    if(logout) logout.onclick=async()=>{const response=await fetch('/api/logout',{method:'POST',headers:{'Content-Type':'application/json','X-App-Request':'1'},body:'{}'});if(response.ok || response.status===401) location.href='/login';};
  });
})();
