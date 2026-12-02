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


class PrivateProfilesTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.accounts=Accounts(self.root/'accounts.json','owner-password-123')
        self.accounts.register('alice','alice-password-123');self.accounts.register('bob','bob-password-123')
        self.store=Store(self.root/'classcheck.sqlite3')
        self.owner_course=self.store.save_class({'name':'Owner course','days':[0],'time':'09:00','end_time':'09:50'})
        scheduler=Scheduler(self.store)
        self.profiles=Profiles(self.root,self.accounts,self.store,scheduler)
        self.server=ThreadingHTTPServer(('127.0.0.1',0),make_handler(self.store,scheduler,'',accounts=self.accounts,profiles=self.profiles))
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()
        self.url=f'http://127.0.0.1:{self.server.server_port}'
        self.cookies={}
        for user,password in [('admin','owner-password-123'),('alice','alice-password-123'),('bob','bob-password-123')]:
            with self.request('/api/login',{'username':user,'password':password}) as response:self.cookies[user]=response.headers['Set-Cookie'].split(';')[0]

    def tearDown(self):
        self.server.shutdown();self.server.server_close();self.thread.join();self.profiles.stop();self.temp.cleanup()

    def request(self,path,payload=None,user=None):
        headers={}
        if user:headers['Cookie']=self.cookies[user]
        if payload is not None:headers.update({'Content-Type':'application/json','X-App-Request':'1'})
        return urlopen(Request(self.url+path,data=json.dumps(payload).encode() if payload is not None else None,headers=headers),timeout=5)

    def read(self,path,user):
        with self.request(path,user=user) as response:return json.load(response)

    def test_legacy_admin_and_separate_class_stores(self):
        self.assertEqual(self.read('/api/state','admin')['classes'][0]['name'],'Owner course')
        self.assertEqual(self.read('/api/state','alice')['classes'],[])
        self.assertEqual(self.read('/api/state','bob')['classes'],[])
        with self.request('/api/classes/save',{'name':'Alice class','days':[1],'time':'10:00','end_time':'10:50'},'alice') as response:alice_class=json.load(response)
        self.assertEqual(self.read('/api/state','alice')['classes'][0]['name'],'Alice class')
        self.assertEqual(self.read('/api/state','bob')['classes'],[])
        with self.assertRaises(HTTPError):
            self.request('/api/classes/save',{**alice_class,'name':'Stolen'},'bob')
        self.request('/api/classes/delete',{'id':self.owner_course['id']},'alice').close()
        self.assertEqual(len(self.store.classes()),1)

    def test_browser_screen_and_controls_route_to_cookie_owner(self):
        for user in ('alice','bob'):
            identity=next(u for u in self.accounts.list_users() if u['username']==user)
            runtime=self.profiles.for_user(identity)
            browser=Mock();browser.screen_frame.return_value=(user.encode(),100,100)
            browser.submit.return_value={'owner':user}
            runtime.browser=browser
        with self.request('/api/browser/screen?profile_id=admin',user='alice') as response:self.assertEqual(response.read(),b'alice')
        with self.request('/api/browser/control',{'action':'courses','profile_id':'admin'},'bob') as response:self.assertEqual(json.load(response)['owner'],'bob')
        alice=self.profiles.for_user(next(u for u in self.accounts.list_users() if u['username']=='alice'))
        bob=self.profiles.for_user(next(u for u in self.accounts.list_users() if u['username']=='bob'))
        self.assertNotEqual(alice.folder,bob.folder)
        with self.assertRaises(HTTPError):self.request('/users/admin/browser-profile',user='alice')

    def test_public_registration_is_blocked_but_admin_creation_works(self):
        for username in ('ADMIN','newperson'):
            with self.assertRaises(HTTPError) as caught:self.request('/api/register',{'username':username,'password':'new-person-password-123','role':'admin'})
            self.assertEqual(caught.exception.code,403)
        self.assertNotIn('newperson',self.accounts.users)
        self.assertTrue(self.accounts.login('admin','owner-password-123'))
        self.request('/api/accounts/save',{'username':'newperson','password':'new-person-password-123','create_only':True},'admin').close()
        user=self.accounts.public_user('newperson')
        self.assertEqual(user['role'],'user');self.assertNotEqual(user['profile_id'],'admin')
        with self.request('/register') as response:
            self.assertEqual(response.url,self.url+'/login')
            self.assertNotIn(b'Create your own account',response.read())
        for path in ('/admin','/admin.js','/api/admin/users'):
            with self.assertRaises(HTTPError) as caught:self.request(path,user='alice')
            self.assertEqual(caught.exception.code,403)

    def test_notification_secret_is_private_and_never_returned(self):
        webhook='https://discord.com/api/webhooks/123/private-token'
        with self.assertRaises(HTTPError) as caught:self.request('/api/notifications',{'url':webhook},'alice')
        self.assertEqual(caught.exception.code,403)
        self.request('/api/admin/user/webhook',{'username':'alice','url':webhook,'enabled':True},'admin').close()
        self.request('/api/settings',{'notifications_enabled':False},'alice').close()
        self.assertTrue(self.read('/api/state','alice')['settings']['notifications_enabled'])
        state=self.read('/api/state','alice')
        self.assertTrue(state['discord_configured']);self.assertNotIn('private-token',json.dumps(state))
        self.assertFalse(self.read('/api/state','bob')['discord_configured'])

    def test_remember_cookie_is_optional_and_persistent(self):
        for remember in (False,True):
            with self.request('/api/login',{'username':'alice','password':'alice-password-123','remember':remember}) as response:
                cookie=response.headers['Set-Cookie']
                self.assertEqual('Max-Age=2592000' in cookie,remember)
                self.assertIn('HttpOnly',cookie)

    def test_private_store_and_browser_paths_survive_account_reload(self):
        alice=next(u for u in self.accounts.list_users() if u['username']=='alice')
        runtime=self.profiles.for_user(alice)
        runtime.store.save_class({'name':'Persistent course','days':[1],'time':'09:00','end_time':'09:50'})
        accounts=Accounts(self.root/'accounts.json')
        profiles=Profiles(self.root,accounts,self.store,Scheduler(self.store))
        restored=profiles.for_user(next(u for u in accounts.list_users() if u['username']=='alice'))
        self.assertEqual(restored.store.classes()[0]['name'],'Persistent course')
        self.assertEqual(restored.browser.profile,runtime.browser.profile)
        self.assertNotEqual(restored.browser.profile,profiles.runtimes['admin'].browser.profile)
