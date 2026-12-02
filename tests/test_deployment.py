import json
import tempfile
import threading
import unittest
import io
import runpy
import tarfile
from pathlib import Path
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from unittest.mock import Mock, patch

from app.accounts import Accounts
from app.core import Store, Scheduler
from app.deployment import DataLock, public_origin
from app.profiles import Profiles
from app.server import make_handler
from app.storage import check


class DeploymentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def start(self, maintenance=False, public_url='https://classcheck.example.com'):
        accounts = Accounts(self.root/'accounts.json', 'test-dashboard-password')
        store = Store(self.root/'classcheck.sqlite3')
        scheduler = Scheduler(store)
        self.profiles = Profiles(self.root, accounts, store, scheduler)
        self.profiles.hooks.sender = Mock(return_value='123')
        handler = make_handler(store, scheduler, '', accounts=accounts, profiles=self.profiles,
                               public_url=public_url, maintenance=maintenance)
        server = ThreadingHTTPServer(('127.0.0.1',0), handler)
        thread = threading.Thread(target=server.serve_forever,daemon=True); thread.start()
        def close():
            server.shutdown();server.server_close();thread.join();self.profiles.stop()
        self.addCleanup(close)
        self.url = f'http://127.0.0.1:{server.server_port}'

    def request(self, path, payload=None, origin=None, forwarded=None, cookie=None):
        headers = {}
        if payload is not None: headers.update({'Content-Type':'application/json','X-App-Request':'1'})
        if origin: headers['Origin'] = origin
        if forwarded: headers['X-Forwarded-Proto'] = forwarded
        if cookie: headers['Cookie'] = cookie
        return urlopen(Request(self.url+path, headers=headers,
                       data=json.dumps(payload).encode() if payload is not None else None), timeout=5)

    def test_https_origin_works_with_internal_host_and_secure_cookie(self):
        self.start()
        with self.request('/api/login', {'username':'admin','password':'test-dashboard-password','remember':True},
                          origin='https://classcheck.example.com') as response:
            cookie = response.headers['Set-Cookie']
            self.assertIn('; Secure',cookie);self.assertIn('HttpOnly',cookie)
        with self.request('/api/state',cookie=cookie.split(';')[0]) as response:
            self.assertFalse(json.load(response)['maintenance'])
        for path in ('/api/state','/api/browser/screen','/api/admin/users'):
            with self.assertRaises(HTTPError) as error: self.request(path)
            self.assertEqual(error.exception.code,401)

    def test_other_origin_rejected_despite_forged_forwarded_header(self):
        self.start()
        with self.assertRaises(HTTPError) as error:
            self.request('/api/login',{},origin='https://evil.example',forwarded='https')
        self.assertEqual(error.exception.code,403)

    def test_staging_blocks_all_actions_but_allows_login_and_reads(self):
        self.start(maintenance=True)
        with self.request('/api/login',{'username':'admin','password':'test-dashboard-password'}) as response:
            cookie=response.headers['Set-Cookie'].split(';')[0]
        with self.request('/healthz') as response:
            self.assertEqual(json.load(response),{'ok':True,'maintenance':True})
        with self.request('/api/state',cookie=cookie) as response:
            self.assertTrue(json.load(response)['maintenance'])
        self.request('/browser',cookie=cookie).close()
        self.assertFalse(self.profiles.runtimes['admin'].started)
        for path in ('/api/test','/api/browser/test','/api/feedback','/api/recovery','/api/settings'):
            with self.assertRaises(HTTPError) as error: self.request(path,{},cookie=cookie)
            self.assertEqual(error.exception.code,503)
        self.profiles.hooks.sender.assert_not_called()

    def test_public_origin_validation(self):
        self.assertEqual(public_origin('https://classcheck.example.com/'),'https://classcheck.example.com')
        for value in ('https://name:secret@example.com','https://example.com/path','file:///tmp','https://x:bad'):
            with self.assertRaises(ValueError): public_origin(value)

    def test_lock_prevents_second_writer_then_releases(self):
        with DataLock(self.root):
            with self.assertRaises(RuntimeError):
                with DataLock(self.root):pass
        with DataLock(self.root):pass

    def test_offline_storage_check_preserves_data_and_only_removes_host_locks(self):
        store=Store(self.root/'classcheck.sqlite3')
        store.save_settings({'paused':True})
        profile=self.root/'browser-profile';profile.mkdir()
        (profile/'SingletonLock').write_text('old host')
        (profile/'Preferences').write_text('keep')
        check(self.root,True)
        self.assertFalse((profile/'SingletonLock').exists())
        self.assertEqual((profile/'Preferences').read_text(),'keep')
        self.assertTrue(Store(store.path).settings()['paused'])

    def test_restore_refuses_existing_data_and_filters_unsafe_paths(self):
        helper = runpy.run_path(str(Path(__file__).parents[1]/'deploy/proxmox/restore.py'))
        def archive(name, content=b'fixture'):
            stream=io.BytesIO()
            with tarfile.open(fileobj=stream,mode='w:gz') as tar:
                item=tarfile.TarInfo(name);item.size=len(content)
                tar.addfile(item,io.BytesIO(content))
            stream.seek(0);return stream
        with self.assertRaises(tarfile.FilterError):
            helper['restore'](self.root,archive('../outside-fixture'))
        with patch('os.chown',create=True):
            helper['restore'](self.root,archive('browser-profile/SingletonLock'))
            self.assertFalse((self.root/'browser-profile/SingletonLock').exists())
            helper['restore'](self.root,archive('accounts.json',b'fixture-only'))
        with self.assertRaises(ValueError):
            helper['restore'](self.root,archive('accounts.json',b'replacement'))
        self.assertEqual((self.root/'accounts.json').read_bytes(),b'fixture-only')
