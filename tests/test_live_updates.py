import tempfile
import unittest
from datetime import datetime,timedelta,timezone
from pathlib import Path
from unittest.mock import Mock,patch

from app.browser import Chrome,BrowserService,COURSES
from test_browser import FIXTURE_COURSES
from app.core import Store,Scheduler
from test_browser import FakeChrome


class LiveUpdateTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.store=Store(Path(self.temp.name)/'db.sqlite3')
        self.course=self.store.save_class({'name':'BIO 101','course_url':FIXTURE_COURSES['BIO 101'],'days':[0],'time':'09:00','end_time':'09:50','enabled':False})
        self.store.save_settings({'automatic_join':True,'notifications_enabled':True})
        self.now=datetime(2026,10,26,13,5,tzinfo=timezone.utc)
        self.service=BrowserService(self.store,self.temp.name);self.driver=self.service.driver=FakeChrome()

    def enable(self):
        self.course=self.store.save_class({**self.course,'enabled':True},self.course['id'])
        return self.store.recheck_class(self.course['id'],self.now)

    def test_enabling_ongoing_class_checks_now_and_disable_cancels_immediately(self):
        self.assertTrue(self.enable())
        job=next(e for e in self.store.events() if e['class_id'])
        self.assertEqual(job['action_retry_at'],self.now.isoformat())
        self.store.save_class({**self.course,'enabled':False},self.course['id'])
        self.store.recheck_class(self.course['id'],self.now)
        self.assertEqual(self.store.events()[0]['action_state'],'cancelled')
        self.service.process_job(self.now)
        self.assertEqual(self.driver.clicks,0)

    def test_enable_respects_global_off_and_outside_meeting_hours(self):
        self.course=self.store.save_class({**self.course,'enabled':True},self.course['id'])
        self.assertFalse(self.store.recheck_class(self.course['id'],self.now+timedelta(hours=1)))
        self.store.save_settings({'automatic_join':False})
        self.assertFalse(self.store.recheck_class(self.course['id'],self.now))
        self.assertEqual(self.store.events(),[])

    def test_refresh_retry_keeps_failure_notification_count(self):
        self.enable()
        with self.store.connection() as db:db.execute('UPDATE events SET job_checks=5')
        self.service.resume_automation=Mock()
        self.service.retry_warnings(self.now)
        self.service.process_job(self.now)
        job=self.store.events()[0]
        self.assertEqual(job['job_checks'],6)
        self.assertEqual(job['notification'],'quiet')

    def test_enable_gets_one_check_after_a_short_retry_window(self):
        self.course=self.store.save_class({**self.course,'grace_minutes':1,'retry_until_end':False},self.course['id'])
        self.enable()
        Scheduler(self.store,sender=lambda *a:None).tick(self.now)
        self.driver.open=True
        with patch('app.browser.time.sleep'):
            self.service.process_job(self.now)
        self.assertEqual(self.store.events()[0]['action_state'],'joined')

    def test_manual_control_uses_same_location_settings_as_test(self):
        location={'enabled':True,'latitude':44.9,'longitude':-68.67,'accuracy_m':20}
        self.store.save_class({**self.course,'enabled':True,'location':location},self.course['id'])
        self.service.apply_current_location()
        self.assertTrue(self.driver.locations[-1]['enabled'])
        self.driver.url=COURSES
        self.service.apply_current_location()
        self.assertIsNone(self.driver.locations[-1])

    def test_successful_after_hours_test_is_preserved_until_disabled(self):
        self.course=self.store.save_class({**self.course,'enabled':True},self.course['id'])
        self.service.auth_state='signed_in';self.service.check_auth=Mock();self.driver.open=True
        later=self.now+timedelta(hours=1)
        with patch('app.browser.time.sleep'):
            self.assertTrue(self.service.run_full_test(self.course['id'],later)['ok'])
        count=len(self.driver.navigations)
        self.service.cleanup_course(later+timedelta(minutes=1))
        self.assertEqual(len(self.driver.navigations),count)
        self.store.save_class({**self.course,'enabled':False},self.course['id'])
        self.service.cleanup_course(later+timedelta(minutes=1))
        self.assertEqual(self.driver.navigations[-1],COURSES)

    def test_navigation_publishes_a_frame_during_the_workflow(self):
        chrome=Chrome('unused');chrome.command=Mock();chrome.on_frame=Mock()
        chrome.navigate(COURSES)
        chrome.on_frame.assert_called_once()

    def test_enable_checks_instructor_open_session_outside_saved_times(self):
        self.store.save_class({**self.course,'enabled':True},self.course['id'])
        self.service.pending_enabled_checks.add(self.course['id'])
        self.service.auth_state='signed_in';self.service.check_auth=Mock();self.driver.open=True
        with patch('app.browser.time.sleep'):
            self.service.process_enabled_checks(self.now+timedelta(hours=1))
        self.assertEqual(self.driver.clicks,1)
        self.assertEqual(self.store.events()[0]['action_state'],'test_passed')
        self.assertIn('Enabled-class check',self.store.events()[0]['class_name'])

    def test_closed_enable_probe_does_not_post_an_additional_failure_alert(self):
        self.store.save_class({**self.course,'enabled':True},self.course['id'])
        self.service.pending_enabled_checks.add(self.course['id'])
        self.service.auth_state='signed_in';self.service.check_auth=Mock()
        later=self.now+timedelta(hours=1)
        self.service.process_enabled_checks(later)
        sender=Mock()
        Scheduler(self.store,sender=sender).tick(later)
        sender.assert_not_called()

    def test_reenable_before_start_restores_previously_cancelled_daily_job(self):
        self.course=self.store.save_class({**self.course,'enabled':True},self.course['id'])
        meeting=self.now-timedelta(minutes=5)
        earlier=meeting-timedelta(minutes=5)
        self.store.add_event(self.course,'2026-10-26',earlier,self.store.settings(),meeting)
        self.store.save_class({**self.course,'enabled':False},self.course['id'])
        self.store.recheck_class(self.course['id'],earlier)
        self.store.save_class(self.course,self.course['id'])
        self.store.recheck_class(self.course['id'],earlier)
        self.assertEqual(self.store.events()[0]['action_state'],'queued')

    def test_manual_join_reuses_successful_test_pipeline_and_keeps_manual_hold(self):
        self.store.save_class({**self.course,'enabled':True},self.course['id'])
        self.service.auth_state='signed_in';self.service.check_auth=Mock()
        self.service.interactive_until=float('inf');self.driver.open=True
        with patch('app.browser.time.sleep'):
            result=self.service.join_current_class()
        self.assertTrue(result['ok'])
        self.assertEqual(self.driver.navigations,[])
        self.assertNotEqual(self.driver.url,COURSES)
        self.assertGreater(self.service.interactive_until,0)

    def test_single_tab_follows_added_handle_without_assuming_handle_order(self):
        chrome=Chrome('unused');chrome._kept_handle='old'
        state={'current':'old','handles':['new','old']}
        def command(method,path,data=None):
            if path=='/window/handles':return list(state['handles'])
            if path=='/window' and method=='GET':return state['current']
            if path=='/window' and method=='POST':state['current']=data['handle']
            if path=='/window' and method=='DELETE':state['handles'].remove(state['current'])
        chrome.command=command
        chrome.single_tab(newest=True)
        self.assertEqual(state,{'current':'new','handles':['new']})
