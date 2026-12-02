import json
import tempfile
import threading
import unittest
from pathlib import Path
from http.server import ThreadingHTTPServer
from urllib.request import Request,urlopen
from urllib.error import HTTPError
from unittest.mock import Mock

from app.accounts import Accounts
from app.core import Store,Scheduler
from app.profiles import Profiles
from app.server import make_handler


class AdminToolsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp=tempfile.TemporaryDirectory();root=Path(cls.temp.name)
        cls.accounts=Accounts(root/'accounts.json','owner-password-123')
        cls.accounts.register('alice','alice-password-123');cls.accounts.register('bob','bob-password-123')
        cls.store=Store(root/'classcheck.sqlite3');scheduler=Scheduler(cls.store)
        cls.profiles=Profiles(root,cls.accounts,cls.store,scheduler)
        cls.alice=cls.profiles.for_user(cls.accounts.public_user('alice'))
        cls.bob=cls.profiles.for_user(cls.accounts.public_user('bob'))
        course={'name':'Class','days':[0],'time':'09:00','end_time':'09:50','enabled':True}
        cls.a_course=cls.alice.store.save_class({**course,'name':'Alice class'})
        cls.b_course=cls.bob.store.save_class({**course,'name':'Bob class'})
        cls.bob.browser.request_recheck=Mock()
        cls.server=ThreadingHTTPServer(('127.0.0.1',0),make_handler(cls.store,scheduler,'',accounts=cls.accounts,profiles=cls.profiles))
        cls.thread=threading.Thread(target=cls.server.serve_forever,daemon=True);cls.thread.start()
        cls.url=f'http://127.0.0.1:{cls.server.server_port}';cls.cookies={}
        for user,password in [('admin','owner-password-123'),('bob','bob-password-123')]:
            with cls.request('/api/login',{'username':user,'password':password},None) as response:cls.cookies[user]=response.headers['Set-Cookie'].split(';')[0]

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown();cls.server.server_close();cls.thread.join();cls.profiles.stop();cls.temp.cleanup()

    @classmethod
    def request(cls,path,payload=None,user='admin'):
        headers={}
        if user:headers['Cookie']=cls.cookies[user]
        if payload is not None:headers.update({'Content-Type':'application/json','X-App-Request':'1'})
        return urlopen(Request(cls.url+path,data=json.dumps(payload).encode() if payload is not None else None,headers=headers),timeout=5)

    def read(self,path,payload=None,user='admin'):
        with self.request(path,payload,user) as response:return json.load(response)

    def test_admin_edits_only_the_selected_users_class(self):
        result=self.read('/api/admin/classes/save',{'username':'alice','course':{**self.a_course,'name':'Updated Alice class','enabled':False}})
        self.assertFalse(result['enabled'])
        self.assertEqual(self.alice.store.classes()[0]['name'],'Updated Alice class')
        self.assertEqual(self.bob.store.classes()[0]['name'],'Bob class')
        with self.assertRaises(HTTPError):
            self.request('/api/admin/classes/save',{'username':'alice','course':self.b_course})

    def test_admin_pauses_and_resumes_one_profile(self):
        self.read('/api/admin/user/automation',{'username':'bob','paused':True})
        self.assertTrue(self.bob.store.settings()['paused']);self.assertFalse(self.store.settings()['paused'])
        self.read('/api/admin/user/automation',{'username':'bob','paused':False})
        self.bob.browser.request_recheck.assert_called_with(self.b_course['id'])

    def test_create_only_does_not_accidentally_reset_an_existing_password(self):
        with self.assertRaises(HTTPError):
            self.request('/api/accounts/save',{'username':'bob','password':'replacement-password-123','create_only':True})
        self.assertTrue(self.accounts.login('bob','bob-password-123'))

    def test_name_and_password_reset_preserve_profile_and_never_disclose_secrets(self):
        profile=self.accounts.public_user('alice')['profile_id']
        self.read('/api/admin/user/name',{'username':'alice','display_name':'Alice Example'})
        token=self.accounts.login('alice','alice-password-123',True)
        self.read('/api/admin/user/password',{'username':'alice','password':'replacement-password-123'})
        self.assertIsNone(self.accounts.identity(token))
        self.assertIsNone(self.accounts.login('alice','alice-password-123'))
        self.assertTrue(self.accounts.login('alice','replacement-password-123'))
        detail=self.read('/api/admin/user/detail',{'username':'alice'})
        self.assertEqual(detail['user']['display_name'],'Alice Example')
        self.assertEqual(detail['user']['profile_id'],profile)
        self.assertTrue(detail['classes'])
        response=json.dumps(detail)+json.dumps(self.read('/api/admin/users'))+json.dumps(self.read('/api/admin/audit'))
        self.assertNotIn('replacement-password-123',response)
        self.assertNotIn(self.accounts.users['alice']['hash'],response)
        self.assertNotIn(self.accounts.users['alice']['salt'],response)

    def test_regular_user_cannot_access_admin_user_or_class_tools(self):
        paths=['/api/admin/user/detail','/api/admin/user/name','/api/admin/user/password','/api/admin/user/logout','/api/admin/user/automation','/api/admin/classes/save']
        for path in paths:
            with self.assertRaises(HTTPError) as caught:self.request(path,{'username':'alice'},'bob')
            self.assertEqual(caught.exception.code,403)
        with self.assertRaises(HTTPError) as caught:self.request('/api/admin/audit',user='bob')
        self.assertEqual(caught.exception.code,403)

    def test_revoke_sessions_preserves_classes_and_records_audit(self):
        first=self.accounts.login('bob','bob-password-123')
        second=self.accounts.login('bob','bob-password-123',True)
        self.read('/api/admin/user/logout',{'username':'bob'})
        self.assertIsNone(self.accounts.identity(first));self.assertIsNone(self.accounts.identity(second))
        self.assertTrue(self.bob.store.classes())
        entries=self.read('/api/admin/audit')['entries']
        self.assertTrue(any(e['action']=='sessions_revoked' and e['target']=='bob' for e in entries))
