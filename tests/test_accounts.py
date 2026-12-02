import json
import tempfile
import threading
import unittest
from pathlib import Path
from http.server import ThreadingHTTPServer
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from unittest.mock import Mock

from app.accounts import Accounts
from app.core import Store, Scheduler
from app.server import make_handler


class AccountsTests(unittest.TestCase):
    def test_hashes_reload_and_reset_revoke_sessions(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'accounts.json'
            accounts=Accounts(path,'initial-password-123')
            self.assertNotIn('initial-password-123',path.read_text())
            self.assertIsNone(accounts.login('admin','incorrect'))
            token=accounts.login('ADMIN','initial-password-123')
            self.assertEqual(accounts.identity(token)['role'],'admin')
            accounts.save_user('person','another-password-123')
            self.assertEqual(Accounts(path).identity(token),None)
            other=Accounts(path);self.assertTrue(other.login('person','another-password-123'))
            accounts.save_user('admin','replacement-password-123')
            self.assertIsNone(accounts.identity(token))
            self.assertTrue(accounts.login('admin','replacement-password-123'))
            self.assertIsNone(accounts.login('admin','initial-password-123'))

    def test_limits_and_username_validation(self):
        with tempfile.TemporaryDirectory() as temp:
            accounts=Accounts(Path(temp)/'accounts.json','initial-password-123')
            self.assertTrue(accounts.allow('key',1,60));self.assertFalse(accounts.allow('key',1,60))
            with self.assertRaises(ValueError):accounts.save_user('../file','long-password-123')
            with self.assertRaises(ValueError):accounts.save_user('user','short')


class AccountHTTPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp=tempfile.TemporaryDirectory()
        cls.store=Store(Path(cls.temp.name)/'db.sqlite3')
        cls.accounts=Accounts(Path(cls.temp.name)/'accounts.json','initial-password-123')
        cls.accounts.save_user('user','regular-password-123')
        cls.sender=Mock(return_value='123')
        cls.server=ThreadingHTTPServer(('127.0.0.1',0),make_handler(cls.store,Scheduler(cls.store),'',accounts=cls.accounts,admin_webhook='https://discord.com/api/webhooks/1/test',recovery_sender=cls.sender))
        cls.thread=threading.Thread(target=cls.server.serve_forever,daemon=True);cls.thread.start()
        cls.url=f'http://127.0.0.1:{cls.server.server_port}'

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown();cls.server.server_close();cls.thread.join();cls.temp.cleanup()

    def request(self,path,payload=None,cookie=None,**headers):
        if cookie:headers['Cookie']=cookie
        if payload is not None:headers.update({'Content-Type':'application/json','X-App-Request':'1'})
        return urlopen(Request(self.url+path,data=json.dumps(payload).encode() if payload is not None else None,headers=headers),timeout=5)

    def login(self,user='admin',password='initial-password-123'):
        with self.request('/api/login',{'username':user,'password':password}) as response:
            self.assertNotIn('WWW-Authenticate',response.headers)
            self.assertIn('HttpOnly',response.headers['Set-Cookie'])
            self.assertIn('SameSite=Strict',response.headers['Set-Cookie'])
            return response.headers['Set-Cookie'].split(';')[0]

    def test_public_login_private_browser_and_no_popup(self):
        with self.request('/') as response:
            self.assertEqual(response.url,self.url+'/login')
            self.assertIn(b'Forgot username?',response.read())
        with self.assertRaises(HTTPError) as caught:self.request('/api/browser/screen')
        self.assertEqual(caught.exception.code,401)
        self.assertNotIn('WWW-Authenticate',caught.exception.headers)
        with self.assertRaises(HTTPError):self.request('/accounts.json')

    def test_cookie_logout_and_account_privileges(self):
        cookie=self.login()
        with self.request('/api/accounts/save',{'username':'newuser','password':'new-user-password-123'},cookie) as response:
            self.assertNotIn('hash',response.read().decode())
        regular=self.login('user','regular-password-123')
        with self.assertRaises(HTTPError) as caught:self.request('/api/accounts/save',{'username':'x','password':'long-password-123'},regular)
        self.assertEqual(caught.exception.code,403)
        self.request('/api/logout',{},cookie).close()
        with self.assertRaises(HTTPError):self.request('/api/state',cookie=cookie)

    def test_login_cross_origin_rejected(self):
        with self.assertRaises(HTTPError) as caught:
            self.request('/api/login',{'username':'admin','password':'initial-password-123'},Origin='https://evil.invalid')
        self.assertEqual(caught.exception.code,403)

    def test_recovery_sends_only_name_and_request_type_and_is_limited(self):
        for kind in ('username','password','username'):
            self.request('/api/recovery',{'name':'Test Person','kind':kind}).close()
        message=self.sender.call_args.args[1]
        self.assertIn('Test Person',message);self.assertIn('username',message)
        with self.assertRaises(HTTPError) as caught:self.request('/api/recovery',{'name':'Test Person','kind':'password'})
        self.assertEqual(caught.exception.code,429)
        self.assertEqual(self.sender.call_count,3)
