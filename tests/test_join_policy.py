import tempfile
import unittest
from datetime import datetime,timedelta,timezone
from pathlib import Path
from unittest.mock import Mock,patch

from app.browser import BrowserService,Chrome,ELEMENT,BrowserActionError
from test_browser import FIXTURE_COURSES
from app.core import Store,Scheduler
from test_browser import FakeChrome


class JoinPolicyTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/'db.sqlite3';self.store=Store(self.path)
        self.store.save_class({'name':'BIO 101','course_url':FIXTURE_COURSES['BIO 101'],'days':[0],'time':'09:00','end_time':'09:50','enabled':True})
        self.store.save_settings({'automatic_join':True,'notifications_enabled':True})
        self.meeting=datetime(2026,10,26,13,tzinfo=timezone.utc)
        self.sent=[]
        self.scheduler=Scheduler(self.store,sender=self.send,editor=lambda *a:'123')
        with patch('app.core.secrets.randbelow',return_value=60):
            self.scheduler.tick(self.meeting-timedelta(minutes=5))
        self.service=BrowserService(self.store,self.temp.name);self.service.driver=FakeChrome()
        self.sleep=patch('app.browser.time.sleep');self.sleep.start();self.addCleanup(self.sleep.stop)

    def send(self,settings,message,token):
        self.sent.append(message);return '123'

    def job(self):return next(e for e in self.store.events() if e['class_id'])

    def check(self,minutes,unavailable=False):
        stamp=self.meeting+timedelta(minutes=minutes)
        (self.service.process_unavailable if unavailable else self.service.process_job)(stamp)
        self.scheduler.tick(stamp)

    def test_single_early_attempt_start_and_five_minutes_then_quiet_until_success(self):
        self.assertEqual(self.sent,[])  # Queueing isn't an extra notification.
        self.check(-3);self.assertEqual(self.job()['job_checks'],0)
        self.check(-2);self.assertEqual(self.job()['job_checks'],1)
        self.check(-1);self.assertEqual(self.job()['job_checks'],1)
        self.check(0);self.assertEqual(self.job()['job_checks'],2)
        for minute in (1,2,3,4):self.check(minute)
        self.assertEqual(self.job()['job_checks'],2)
        self.check(5);self.assertEqual(self.job()['job_checks'],3)
        self.assertEqual(len(self.sent),3)
        self.assertIn('quiet',self.sent[-1])
        self.assertIn('⚠',self.sent[-1])
        # Restart preserves both the cadence and the notification ceiling.
        self.store=Store(self.path);self.service.store=self.store
        self.scheduler=Scheduler(self.store,sender=self.send,editor=lambda *a:'123')
        self.check(6);self.check(7)
        self.assertEqual(self.job()['job_checks'],5)
        self.assertEqual(len(self.sent),3)
        self.service.driver.open=True
        self.check(8)
        self.assertEqual(self.job()['action_state'],'joined')
        self.assertEqual(len(self.sent),4)
        self.assertIn('program successful',self.sent[-1])

    def test_unavailable_uses_same_cadence_and_quiet_deadline(self):
        for minute in (-2,-1,0,1,5,6,51):self.check(minute,unavailable=True)
        self.assertEqual(len(self.sent),3)
        self.assertEqual(self.job()['action_state'],'expired')

    def test_older_job_retry_timestamp_cannot_create_a_second_early_check(self):
        self.check(-2)
        with self.store.connection() as db:
            db.execute('UPDATE events SET action_retry_at=?',((self.meeting-timedelta(minutes=1)).isoformat(),))
        self.check(-1)
        self.assertEqual(self.job()['job_checks'],1)
        self.assertEqual(self.job()['action_retry_at'],self.meeting.isoformat())


class ManualJoinClickTests(unittest.TestCase):
    def test_manual_join_hit_uses_element_click_not_raw_pointer(self):
        chrome=Chrome('unused');chrome.script=Mock(return_value={ELEMENT:'join'})
        chrome.click_join_element=Mock();chrome.command=Mock()
        result=chrome.input({'action':'click','x':940,'y':225})
        self.assertIn('button clicked',result['message'])
        chrome.click_join_element.assert_called_once_with({ELEMENT:'join'})
        chrome.command.assert_not_called()
        script,x,y=chrome.script.call_args.args
        self.assertIn('e.contains(hit)',script)
        self.assertEqual((x,y),(940,225))

    def test_other_manual_controls_keep_pointer_clicks(self):
        chrome=Chrome('unused');chrome.script=Mock(return_value=None);chrome.command=Mock()
        chrome.input({'action':'click','x':100,'y':100})
        self.assertEqual(chrome.command.call_args_list[0].args[:2],('POST','/actions'))

    def test_join_adopts_new_iclicker_session_tab(self):
        chrome=Chrome('unused');calls=[];state={'handles':['course'],'current':'course'}
        def command(method,path,data=None):
            calls.append((method,path,data))
            if path=='/window/handles':return list(state['handles'])
            if path=='/element/join/click':state['handles'].append('session')
            if path=='/window' and method=='GET':return state['current']
            if path=='/window' and method=='POST':state['current']=data['handle']
            if path=='/window' and method=='DELETE':state['handles'].remove(state['current'])
            if path=='/url':return 'https://student.iclicker.com/#/class/example'
        chrome.command=command
        chrome.click_join_element({ELEMENT:'join'})
        self.assertIn(('POST','/element/join/click',{}),calls)
        self.assertEqual(state['handles'],['session'])
        self.assertEqual(state['current'],'session')

    def test_disabled_or_ambiguous_join_is_not_force_clicked(self):
        chrome=Chrome('unused');chrome.script=Mock(return_value=None);chrome.command=Mock()
        with self.assertRaises(BrowserActionError):chrome.click_join()
        chrome.command.assert_not_called()
