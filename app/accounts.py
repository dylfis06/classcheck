"""Local dashboard accounts, hashed passwords, and revocable cookie sessions."""
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
import sqlite3
import uuid
from datetime import datetime,timezone
from pathlib import Path
from contextlib import contextmanager


class Accounts:
    def __init__(self, path, bootstrap_password=''):
        self.path = Path(path)
        self.lock = threading.RLock()
        self.sessions = {}
        self.limits = {}
        self.session_path=self.path.with_name('auth-sessions.sqlite3')
        self.path.parent.mkdir(parents=True,exist_ok=True)
        with self.session_db() as db:
            db.execute('CREATE TABLE IF NOT EXISTS sessions (digest TEXT PRIMARY KEY,username TEXT NOT NULL,expires REAL NOT NULL)')
        if os.name=='posix':self.session_path.chmod(0o600)
        if not self.path.exists():
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.users = {}
            self.save_user('admin', bootstrap_password, 'admin')
        else:
            self.users = json.loads(self.path.read_text(encoding='utf-8'))['users']
            changed=False
            for username,user in self.users.items():
                if 'profile_id' not in user:
                    user['profile_id']='admin' if username=='admin' else uuid.uuid4().hex
                    changed=True
            if changed:self.write_users(self.users)

    @contextmanager
    def session_db(self):
        db=sqlite3.connect(self.session_path,timeout=15)
        try:
            with db:yield db
        finally:db.close()

    def write_users(self, users):
        temporary=self.path.with_suffix('.tmp')
        fd=os.open(temporary,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
        with os.fdopen(fd,'w',encoding='utf-8') as file:json.dump({'users':users},file)
        os.replace(temporary,self.path)
        if os.name=='posix':self.path.chmod(0o600)

    def register(self, username, password):
        with self.lock:
            if isinstance(username,str) and username.lower() in self.users:
                raise ValueError('That username is unavailable.')
            return self.save_user(username,password,'user')

    def list_users(self):
        with self.lock:
            return [self.public_user(name) for name in self.users]

    def public_user(self,username):
        with self.lock:
            if not isinstance(username,str) or username.lower() not in self.users:
                raise ValueError('Account not found.')
            username=username.lower();user=self.users[username]
            return {'username':username,'role':user['role'],'profile_id':user['profile_id'],
                    'display_name':user.get('display_name',''),'created_at':user.get('created_at',''),
                    'last_login':user.get('last_login','')}

    @staticmethod
    def validate_name(name):
        if not isinstance(name,str) or len(name.strip())>100 or any(ord(c)<32 for c in name):
            raise ValueError('Use a name of at most 100 characters without line breaks.')
        return name.strip()

    def set_name(self,username,name):
        name=self.validate_name(name)
        with self.lock:
            username=self.public_user(username)['username']
            updated={**self.users,username:{**self.users[username],'display_name':name.strip()}}
            self.write_users(updated);self.users=updated
        return self.public_user(username)

    def revoke_sessions(self,username):
        with self.lock:
            username=self.public_user(username)['username']
            self.sessions={k:v for k,v in self.sessions.items() if v[0]!=username}
            with self.session_db() as db:db.execute('DELETE FROM sessions WHERE username=?',(username,))

    def session_counts(self):
        with self.lock:
            result={}
            for username,expires in self.sessions.values():
                if expires>time.monotonic():result[username]=result.get(username,0)+1
            with self.session_db() as db:
                for username,count in db.execute('SELECT username,COUNT(*) FROM sessions WHERE expires>? GROUP BY username',(time.time(),)):
                    result[username]=result.get(username,0)+count
            return result

    def save_user(self, username, password, role='user'):
        if not isinstance(username, str) or not re.fullmatch(r'[A-Za-z0-9_.-]{1,64}', username):
            raise ValueError('Username must contain 1–64 letters, numbers, dots, underscores or hyphens.')
        if not isinstance(password, str) or not 12 <= len(password) <= 256:
            raise ValueError('Use a password of 12–256 characters.')
        if role not in ('admin', 'user'):
            raise ValueError('Invalid role.')
        username = username.lower()
        salt = secrets.token_hex(16)
        digest = hashlib.pbkdf2_hmac('sha256', password.encode(), bytes.fromhex(salt), 600000).hex()
        with self.lock:
            if username == 'admin':
                role = 'admin'
            existing=self.users.get(username,{})
            profile_id=existing.get('profile_id','admin' if username=='admin' else uuid.uuid4().hex)
            role=existing.get('role',role)
            updated = {**self.users, username: {**existing,'salt': salt, 'hash': digest, 'role': role,'profile_id':profile_id,
                                               'created_at':existing.get('created_at','') if existing else datetime.now(timezone.utc).isoformat()}}
            self.write_users(updated)
            self.users = updated
            self.revoke_sessions(username)
        return {'username': username, 'role': role}

    def login(self, username, password, remember=False):
        if not isinstance(username, str) or not isinstance(password, str) or len(password)>256:
            return None
        username = username.lower()
        with self.lock:
            user = self.users.get(username)
        salt = user['salt'] if user else '0'*32
        digest = hashlib.pbkdf2_hmac('sha256', password.encode(), bytes.fromhex(salt), 600000).hex()
        if not user or not hmac.compare_digest(digest, user['hash']):
            return None
        token = secrets.token_urlsafe(32)
        with self.lock:
            current=self.users.get(username)
            if not current or current['hash']!=user['hash'] or current['profile_id']!=user['profile_id']:
                return None  # Password changed while this request was hashing.
            updated={**self.users,username:{**current,'last_login':datetime.now(timezone.utc).isoformat()}}
            self.write_users(updated);self.users=updated
            now = time.monotonic()
            self.sessions = {k:v for k,v in self.sessions.items() if v[1]>now}
            if remember:
                digest=hashlib.sha256(token.encode()).hexdigest()
                with self.session_db() as db:
                    db.execute('DELETE FROM sessions WHERE expires<=?',(time.time(),))
                    db.execute('INSERT INTO sessions VALUES (?,?,?)',(digest,username,time.time()+2592000))
            else:
                self.sessions[token] = (username, now+43200)
        return token

    def identity(self, token):
        with self.lock:
            session = self.sessions.get(token)
            if session and session[1]>time.monotonic():
                return self.public_user(session[0])
            if token:
                with self.session_db() as db:
                    row=db.execute('SELECT username FROM sessions WHERE digest=? AND expires>?',(hashlib.sha256(token.encode()).hexdigest(),time.time())).fetchone()
                if row and row[0] in self.users:
                    return self.public_user(row[0])
        return None

    def logout(self, token):
        with self.lock:
            self.sessions.pop(token, None)
            with self.session_db() as db:db.execute('DELETE FROM sessions WHERE digest=?',(hashlib.sha256(token.encode()).hexdigest(),))

    def allow(self, key, limit, seconds):
        with self.lock:
            now = time.monotonic()
            self.limits = {k:v for k,v in self.limits.items() if v[1]>now}
            count, until = self.limits.get(key, (0, now+seconds))
            if count >= limit:
                return False
            self.limits[key] = (count+1, until)
            return True
