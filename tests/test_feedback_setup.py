import json
import tempfile
import threading
import unittest
from pathlib import Path
from http.server import ThreadingHTTPServer
from urllib.request import Request,urlopen
from urllib.error import HTTPError

from app.accounts import Accounts
from app.core import Store,Scheduler
from app.profiles import Profiles
from app.server import make_handler
from test_webhooks import GENERAL,PROFILE,REQUESTS


class FeedbackSetupTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();root=Path(self.temp.name)
        self.accounts=Accounts(root/'accounts.json','owner-password-123');self.accounts.register('member','member-password-123')
        store=Store(root/'classcheck.sqlite3');scheduler=Scheduler(store)
        self.calls=[]
        def send(settings,message,url):
            self.calls.append((url,message));return str(1000+len(self.calls))
        self.profiles=Profiles(root,self.accounts,store,scheduler,sender=send)
        self.server=ThreadingHTTPServer(('127.0.0.1',0),make_handler(store,scheduler,'',accounts=self.accounts,profiles=self.profiles))
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()
        self.url=f'http://127.0.0.1:{self.server.server_port}';self.cookies={}
        for user,password in [('admin','owner-password-123'),('member','member-password-123')]:
            with self.request('/api/login',{'username':user,'password':password}) as response:self.cookies[user]=response.headers['Set-Cookie'].split(';')[0]

    def tearDown(self):
        self.server.shutdown();self.server.server_close();self.thread.join();self.profiles.stop();self.temp.cleanup()

    def request(self,path,payload=None,user=None):
        headers={}
        if user:headers['Cookie']=self.cookies[user]
        if payload is not None:headers.update({'Content-Type':'application/json','X-App-Request':'1'})
        return urlopen(Request(self.url+path,data=json.dumps(payload).encode() if payload is not None else None,headers=headers),timeout=5)

    def test_setup_makes_recovery_and_feedback_work_and_copies_both(self):
        with self.assertRaises(HTTPError) as caught:self.request('/api/recovery',{'name':'Member','kind':'password'})
        self.assertEqual(caught.exception.code,503)
        self.request('/api/admin/webhooks/save',{'general_url':GENERAL,'requests_url':REQUESTS},'admin').close()
        self.request('/api/recovery',{'name':'Member','kind':'password'}).close()
        self.request('/api/feedback',{'message':'The class editor is useful.','username':'admin'},'member').close()
        self.profiles.hooks.flush()
        self.assertEqual([u for u,m in self.calls],[REQUESTS,REQUESTS,GENERAL,GENERAL])
        self.assertTrue(self.calls[1][1].startswith('Feedback from member (member):'))
        with self.request('/api/admin/webhooks',user='admin') as response:
            self.assertNotIn('requests-token',response.read().decode())

    def test_general_fallback_fixes_missing_requests_hook_without_duplicates(self):
        self.request('/api/admin/webhooks/save',{'general_url':GENERAL},'admin').close()
        self.request('/api/recovery',{'name':'Member','kind':'username'}).close()
        self.profiles.hooks.flush()
        self.assertEqual(len(self.calls),1);self.assertEqual(self.calls[0][0],GENERAL)

    def test_webhook_settings_and_delivery_toggle_are_admin_only(self):
        for path in ('/api/admin/webhooks/save','/api/admin/user/webhook'):
            with self.assertRaises(HTTPError) as caught:self.request(path,{'username':'member','url':PROFILE,'enabled':True},'member')
            self.assertEqual(caught.exception.code,403)
        with self.assertRaises(HTTPError):self.request('/api/admin/webhooks',user='member')
        self.request('/api/admin/user/webhook',{'username':'member','url':PROFILE,'enabled':True},'admin').close()
        self.request('/api/settings',{'notifications_enabled':False},'member').close()
        with self.request('/api/state',user='member') as response:
            state=json.load(response);self.assertTrue(state['settings']['notifications_enabled']);self.assertNotIn('profile-token',json.dumps(state))

    def test_feedback_requires_account_and_obeys_validation_and_rate_limit(self):
        self.request('/api/admin/webhooks/save',{'general_url':GENERAL},'admin').close()
        with self.assertRaises(HTTPError) as caught:self.request('/api/feedback',{'message':'Hello'})
        self.assertEqual(caught.exception.code,401)
        for message in ('','x'*1501):
            with self.assertRaises(HTTPError) as caught:self.request('/api/feedback',{'message':message},'member')
            self.assertEqual(caught.exception.code,400)
        for i in range(5):self.request('/api/feedback',{'message':f'Message {i}'},'member').close()
        with self.assertRaises(HTTPError) as caught:self.request('/api/feedback',{'message':'One too many'},'member')
        self.assertEqual(caught.exception.code,429)
