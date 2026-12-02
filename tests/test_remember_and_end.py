import tempfile
import time
import unittest
from datetime import datetime,timedelta,timezone
from pathlib import Path
from unittest.mock import patch

from app.accounts import Accounts
from test_browser import FIXTURE_COURSES
from app.core import Store,Scheduler
from app.browser import BrowserService,COURSES
from test_browser import FakeChrome


class RememberTests(unittest.TestCase):
    def test_remembered_device_survives_restart_and_logout_is_device_specific(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'accounts.json';accounts=Accounts(path,'owner-password-123')
            first=accounts.login('admin','owner-password-123',True)
            second=accounts.login('admin','owner-password-123',True)
            session=accounts.login('admin','owner-password-123')
            restarted=Accounts(path)
            self.assertEqual(restarted.identity(first)['username'],'admin')
            self.assertIsNone(restarted.identity(session))
            self.assertNotIn(first.encode(),accounts.session_path.read_bytes())
            restarted.logout(first)
            self.assertIsNone(Accounts(path).identity(first))
            self.assertIsNotNone(restarted.identity(second))
            profile_id=restarted.identity(second)['profile_id']
            restarted.save_user('admin','replacement-password-123')
            self.assertIsNone(restarted.identity(second))
            self.assertEqual(restarted.users['admin']['profile_id'],profile_id)

    def test_remember_token_expires(self):
        with tempfile.TemporaryDirectory() as temp:
            accounts=Accounts(Path(temp)/'accounts.json','owner-password-123')
            token=accounts.login('admin','owner-password-123',True)
            with patch('app.accounts.time.time',return_value=time.time()+2592001):
                self.assertIsNone(accounts.identity(token))


class EarlyEndTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.store=Store(Path(self.temp.name)/'db.sqlite3')
        self.course=self.store.save_class({'name':'BIO 101','course_url':FIXTURE_COURSES['BIO 101'],'days':[0],'time':'09:00','end_time':'09:50','enabled':True})
        self.store.save_settings({'automatic_join':True})
        self.now=datetime(2026,10,26,13,10,tzinfo=timezone.utc)
        self.store.add_event(self.course,'2026-10-26',self.now,self.store.settings(),self.now-timedelta(minutes=10))
        with self.store.connection() as db:db.execute("UPDATE events SET action_state='joined'")
        self.service=BrowserService(self.store,self.temp.name);self.driver=self.service.driver=FakeChrome()
        self.closed=True;original=self.driver.snapshot
        self.driver.snapshot=lambda *a:{**original(*a),'sessionEnded':self.closed}

    def test_explicit_early_end_resets_session_without_disabling_weekly_schedule(self):
        self.service.cleanup_course(self.now)
        self.assertEqual(self.driver.navigations,[])
        self.service.cleanup_course(self.now+timedelta(seconds=6))
        self.assertEqual(self.driver.navigations,[COURSES])
        self.assertEqual(self.store.events()[0]['action_state'],'session_ended')
        self.assertTrue(self.store.classes()[0]['enabled'])
        Scheduler(self.store,sender=lambda *a:None).tick(self.now+timedelta(seconds=7))
        self.service.process_job(self.now+timedelta(seconds=7))
        self.assertEqual(self.driver.clicks,0)

    def test_disappearing_marker_or_auth_prompt_does_not_prove_class_ended(self):
        self.closed=False
        self.service.cleanup_course(self.now)
        self.service.cleanup_course(self.now+timedelta(seconds=6))
        self.assertEqual(self.driver.navigations,[])
        self.closed=True;self.driver.login=True
        self.service.cleanup_course(self.now+timedelta(seconds=7))
        self.service.cleanup_course(self.now+timedelta(seconds=14))
        self.assertEqual(self.driver.navigations,[])

    def test_no_end_reset_for_a_session_that_was_never_confirmed(self):
        with self.store.connection() as db:db.execute("UPDATE events SET action_state='queued'")
        self.service.cleanup_course(self.now)
        self.service.cleanup_course(self.now+timedelta(seconds=6))
        self.assertEqual(self.driver.navigations,[])
