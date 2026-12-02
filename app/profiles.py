"""Independent stores, schedulers and browser profiles, routed by server identity."""
import json
import logging
import os
import re
import threading
import time
from datetime import datetime,timezone
from pathlib import Path

from .core import Store,Scheduler,validate_webhook,send_notification,edit_notification
from .browser import BrowserService
from .webhooks import Webhooks

LOG = logging.getLogger('classcheck.profiles')


class UserRuntime:
    def __init__(self, folder, fallback_webhook='', store=None, scheduler=None, browser=None, background=False,hooks=None,username=''):
        self.folder=Path(folder);self.folder.mkdir(parents=True,exist_ok=True)
        self.store=store or Store(self.folder/'classcheck.sqlite3')
        self.scheduler=scheduler or Scheduler(self.store)
        self.browser=browser or BrowserService(self.store,self.folder/'browser-profile')
        self.webhook_path=self.folder/'notifications.json'
        self.scheduler.token=json.loads(self.webhook_path.read_text(encoding='utf-8'))['url'] if self.webhook_path.exists() else fallback_webhook
        if hooks:
            self.scheduler.sender=lambda settings,message,token:hooks.send(settings,f'[{username}] {message}',token)
            self.scheduler.editor=lambda settings,message,token,ident:hooks.edit(settings,f'[{username}] {message}',token,ident)
        self.lock=threading.Lock();self.started=False;self.background=background;self.username=username
        self.stopped=threading.Event();self.thread=None
        if not browser:
            self.browser.status={'state':'idle','message':'Open your browser view to start your private iClicker session.','manual_control':False}
        if background:
            self.thread=threading.Thread(target=self.run,daemon=True);self.thread.start()

    def ensure_browser(self):
        with self.lock:
            if not self.started and self.background:
                self.browser.status={'state':'starting','message':'Starting your private browser…','manual_control':False}
                self.browser.start();self.started=True

    def set_webhook(self,value):
        if not isinstance(value,str):raise ValueError('Enter a Discord webhook URL.')
        value=value.strip()
        if value:validate_webhook(value)
        with self.lock:
            temporary=self.webhook_path.with_suffix('.tmp')
            fd=os.open(temporary,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
            with os.fdopen(fd,'w',encoding='utf-8') as file:json.dump({'url':value},file)
            os.replace(temporary,self.webhook_path)
            self.scheduler.token=value

    def run(self):
        while not self.stopped.is_set():
            try:
                settings=self.store.settings()
                if settings['automatic_join'] and not settings['paused']:self.ensure_browser()
                self.scheduler.tick();self.scheduler.error=None
            except Exception:
                if self.scheduler.error is None:  # once per incident, not every 5 s tick
                    LOG.exception('Scheduler error for profile %s', self.username or self.folder.name)
                self.scheduler.error='Profile scheduler error; check container logs.'
            self.stopped.wait(5)

    def stop(self):
        self.stopped.set()
        if self.thread:self.thread.join(timeout=10)
        if self.started:self.browser.stop()


class Profiles:
    def __init__(self,root,accounts,admin_store,admin_scheduler,admin_browser=None,background=False,requests_webhook='',sender=send_notification,editor=edit_notification):
        self.root=Path(root);self.accounts=accounts;self.background=background
        self.lock=threading.RLock()
        general=admin_scheduler.token
        legacy=self.root/'notifications.json'
        if not general and legacy.exists():general=json.loads(legacy.read_text(encoding='utf-8'))['url']
        self.hooks=Webhooks(self.root,general,requests_webhook,sender,editor,background)
        self.runtimes={'admin':UserRuntime(self.root,'',admin_store,admin_scheduler,admin_browser,background,self.hooks,'admin')}
        with admin_store.connection() as db:
            db.execute('CREATE TABLE IF NOT EXISTS admin_audit (id INTEGER PRIMARY KEY,created_at TEXT NOT NULL,actor TEXT NOT NULL,target TEXT NOT NULL,action TEXT NOT NULL,detail TEXT NOT NULL)')

    def for_user(self,user):
        # The caller supplies an identity obtained from Accounts, never request JSON.
        ident=user['profile_id']
        if ident!='admin' and not re.fullmatch('[a-f0-9]{32}',ident):raise ValueError('Invalid account profile.')
        with self.lock:
            if ident not in self.runtimes:
                folder=self.root/'users'/ident
                folder.mkdir(parents=True,exist_ok=True)
                if os.name=='posix':folder.chmod(0o700)
                self.runtimes[ident]=UserRuntime(folder,background=self.background,hooks=self.hooks,username=user['username'])
            return self.runtimes[ident]

    def initialize(self):
        for user in self.accounts.list_users():self.for_user(user)

    def public_admin_state(self):
        counts=self.accounts.session_counts();result=[]
        for user in self.accounts.list_users():
            runtime=self.for_user(user);classes=runtime.store.classes()
            result.append({**user,'browser_running':runtime.started,'scheduler_ok':runtime.scheduler.error is None,
                           'browser_state':runtime.browser.public_state()['state'],
                           'class_count':len(classes),'enabled_count':sum(c['enabled'] for c in classes),
                           'paused':runtime.store.settings()['paused'],'sessions':counts.get(user['username'],0)})
        return result

    def audit(self,actor,target,action,detail=''):
        with self.runtimes['admin'].store.connection() as db:
            db.execute('INSERT INTO admin_audit (created_at,actor,target,action,detail) VALUES (?,?,?,?,?)',
                       (datetime.now(timezone.utc).isoformat(),actor,target,action,detail))

    def audit_entries(self):
        with self.runtimes['admin'].store.connection() as db:
            return [dict(row) for row in db.execute('SELECT * FROM admin_audit ORDER BY id DESC LIMIT 50')]

    def healthy(self):
        with self.lock:
            return all(r.scheduler.last_tick is not None and r.scheduler.error is None for r in self.runtimes.values())

    def stop(self):
        with self.lock:
            runtimes=list(self.runtimes.values())
        workers=[threading.Thread(target=runtime.stop,daemon=True) for runtime in runtimes]
        for worker in workers:worker.start()
        deadline=time.monotonic()+40
        for worker in workers:worker.join(timeout=max(0,deadline-time.monotonic()))
        self.hooks.stop()
