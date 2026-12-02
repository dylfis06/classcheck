"""Admin-owned webhook configuration and durable copies to the general log."""
import hashlib
import json
import logging
import os
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit

from .core import send_notification,edit_notification,validate_webhook

LOG = logging.getLogger('classcheck.webhooks')


def hook_key(url):
    # discord.com and discordapp.com aliases of the same webhook are one target.
    return hashlib.sha256(urlsplit(url).path.encode()).hexdigest()


class Webhooks:
    def __init__(self,root,general='',requests='',sender=send_notification,editor=edit_notification,background=False):
        self.path=Path(root)/'webhooks.json';self.db_path=Path(root)/'webhook-delivery.sqlite3'
        self.path.parent.mkdir(parents=True,exist_ok=True)
        self.lock=threading.RLock();self.flush_lock=threading.Lock()
        self.sender=sender;self.editor=editor;self.stopped=threading.Event();self.thread=None
        self.config={'general':general,'requests':requests}
        if self.path.exists():self.config.update(json.loads(self.path.read_text(encoding='utf-8')))
        elif general or requests:self.save()
        with self.db() as db:
            db.execute('CREATE TABLE IF NOT EXISTS copies (key TEXT PRIMARY KEY,content TEXT NOT NULL,general_hash TEXT NOT NULL,mirror_id TEXT,attempts INTEGER NOT NULL DEFAULT 0,retry_at REAL NOT NULL,status TEXT NOT NULL)')
        if os.name=='posix':self.db_path.chmod(0o600)
        if background:
            self.thread=threading.Thread(target=self.run,daemon=True);self.thread.start()

    @contextmanager
    def db(self):
        db=sqlite3.connect(self.db_path,timeout=15);db.row_factory=sqlite3.Row
        try:
            with db:yield db
        finally:db.close()

    def save(self):
        temporary=self.path.with_suffix('.tmp')
        fd=os.open(temporary,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
        with os.fdopen(fd,'w',encoding='utf-8') as file:json.dump(self.config,file)
        os.replace(temporary,self.path)

    def configure(self,raw):
        with self.lock:
            updated=dict(self.config)
            for key in ('general','requests'):
                value=raw.get(key+'_url','')
                clear=raw.get('clear_'+key,False)
                if not isinstance(value,str) or not isinstance(clear,bool):raise ValueError('Invalid webhook setting.')
                if value.strip():updated[key]=validate_webhook(value.strip())
                elif clear:updated[key]=''
            self.config=updated;self.save()
        return self.state()

    def state(self):
        with self.lock:
            general=bool(self.config['general']);requests=bool(self.config['requests'])
        with self.db() as db:
            counts={row['status']:row['n'] for row in db.execute('SELECT status,COUNT(*) AS n FROM copies GROUP BY status')}
        return {'general_configured':general,'requests_configured':requests,
                'requests_use_general':not requests and general,
                'pending_copies':counts.get('pending',0),'failed_copies':counts.get('failed',0)}

    def available(self,profile_url=''):
        with self.lock:return bool(profile_url or self.config['general'])

    def request_url(self):
        with self.lock:return self.config['requests'] or self.config['general']

    def _copy(self,primary,message_id,message):
        with self.lock:general=self.config['general']
        if general and hook_key(primary)==hook_key(general):return
        key=hook_key(primary)+':'+message_id
        with self.db() as db:
            db.execute("INSERT INTO copies (key,content,general_hash,retry_at,status) VALUES (?,?,?,?,'pending') ON CONFLICT(key) DO UPDATE SET content=excluded.content,mirror_id=CASE WHEN copies.general_hash=excluded.general_hash THEN copies.mirror_id ELSE NULL END,general_hash=excluded.general_hash,attempts=0,retry_at=excluded.retry_at,status='pending'",
                       (key,message,hook_key(general) if general else '',time.time()))

    def send(self,settings,message,profile_url=''):
        with self.lock:primary=profile_url or self.config['general']
        if not primary:raise ValueError('Configure General logs or a profile webhook in Admin tools first.')
        message_id=self.sender(settings,message,primary)
        if not isinstance(message_id,str) or not message_id.isdigit():raise RuntimeError('Webhook did not confirm delivery.')
        self._copy(primary,message_id,message)
        return message_id

    def edit(self,settings,message,profile_url,message_id):
        with self.lock:primary=profile_url or self.config['general']
        if not primary:raise ValueError('No webhook is configured.')
        result=self.editor(settings,message,primary,message_id) or message_id
        self._copy(primary,message_id,message)
        return result

    def request(self,message):
        target=self.request_url()
        if not target:raise ValueError('The administrator must configure User requests & feedback or General logs in Admin tools → General settings.')
        return self.send({},message,target)

    def flush(self):
        if not self.flush_lock.acquire(blocking=False):return
        try:
            with self.db() as db:
                rows=db.execute("SELECT * FROM copies WHERE status='pending' AND retry_at<=? ORDER BY retry_at LIMIT 5",(time.time(),)).fetchall()
            for row in rows:
                if self.stopped.is_set():break
                with self.lock:general=self.config['general']
                if not general:continue
                general_hash=hook_key(general)
                primary_hash,primary_id=row['key'].split(':',1)
                if primary_hash==general_hash:
                    with self.db() as db:db.execute("UPDATE copies SET status='sent',mirror_id=?,general_hash=? WHERE key=?",(primary_id,general_hash,row['key']))
                    continue
                mirror=row['mirror_id'] if row['general_hash']==general_hash else None
                try:
                    if mirror:
                        try:mirror=self.editor({},row['content'],general,mirror) or mirror
                        except HTTPError as exc:
                            if exc.code!=404:raise
                            mirror=self.sender({},row['content'],general)
                    else:mirror=self.sender({},row['content'],general)
                    with self.db() as db:
                        # Preserve the ID even if a newer edit arrived during delivery.
                        db.execute('UPDATE copies SET mirror_id=?,general_hash=? WHERE key=? AND general_hash=?',(mirror,general_hash,row['key'],row['general_hash']))
                        db.execute("UPDATE copies SET status='sent' WHERE key=? AND content=? AND general_hash=?",(row['key'],row['content'],general_hash))
                except Exception:
                    attempts=row['attempts']+1
                    with self.db() as db:
                        db.execute('UPDATE copies SET attempts=?,retry_at=?,status=? WHERE key=? AND content=?',
                                   (attempts,time.time()+30*attempts,'failed' if attempts>=3 else 'pending',row['key'],row['content']))
        finally:self.flush_lock.release()

    def retry_copies(self):
        with self.db() as db:db.execute("UPDATE copies SET status='pending',attempts=0,retry_at=? WHERE status='failed'",(time.time(),))

    def run(self):
        failing=False
        while not self.stopped.is_set():
            # Per-copy delivery failures are handled in flush(); this catches worker faults, logged once per incident.
            try:self.flush();failing=False
            except Exception:
                if not failing:LOG.exception('General-log copy worker error.')
                failing=True
            self.stopped.wait(5)

    def stop(self):
        self.stopped.set()
        if self.thread:self.thread.join(timeout=10)
