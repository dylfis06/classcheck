import json
import tempfile
import unittest
from datetime import datetime,timedelta,timezone
from pathlib import Path
from unittest.mock import Mock,patch
from urllib.error import HTTPError

from app.browser import BrowserActionError,BrowserService,Chrome,joined_course,authentication_state,COURSES
from test_browser import FIXTURE_COURSES
from app.core import Store,Scheduler,send_notification,edit_notification
from test_browser import FakeChrome


class LiveLayoutChrome(FakeChrome):
    """The course->class route and checked-in marker observed live in CHEM 201."""
    def __init__(self):
        super().__init__()
        self.open_on_refresh=False

    def refresh(self):
        super().refresh()
        if self.open_on_refresh:self.open=True

    def open_course(self, course):
        result=super().open_course(course)
        if self.open_on_refresh:self.open=True
        return result

    def click_join(self):
        super().click_join()
        self.url=self.url.replace('/course/','/class/').removesuffix('/overview')


class RetryRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.store=Store(Path(self.temp.name)/'db.sqlite3')
        self.course=self.store.save_class({'name':'BIO 101','course_url':FIXTURE_COURSES['BIO 101'],'days':[0,2,4],'time':'09:00','end_time':'09:50',
                                           'enabled':True,'randomize_join':False,'retry_until_end':True})
        self.store.save_settings({'automatic_join':True,'notifications_enabled':True})
        self.now=datetime(2026,10,26,13,tzinfo=timezone.utc)
        self.sent=[];self.edits=[]
        def send(settings,message,token):
            self.sent.append(message);return str(1000+len(self.sent))
        def edit(settings,message,token,ident):
            self.edits.append((ident,message));return ident
        self.scheduler=Scheduler(self.store,sender=send,editor=edit)
        self.scheduler.tick(self.now-timedelta(minutes=5))
        self.job_id=next(e['id'] for e in self.store.events() if e['class_id']==self.course['id'])
        self.service=BrowserService(self.store,self.temp.name)
        self.driver=self.service.driver=LiveLayoutChrome()
        self.driver.url=COURSES
        self.sleep=patch('app.browser.time.sleep');self.sleep.start();self.addCleanup(self.sleep.stop)

    def job(self):return next(e for e in self.store.events() if e['id']==self.job_id)

    def test_observed_class_route_and_checked_in_marker_confirm_success(self):
        self.driver.open=True
        self.service.process_job(self.now)
        self.assertIn('/#/class/',self.driver.url)
        self.assertEqual(self.job()['action_state'],'joined')
        self.assertEqual(self.job()['job_clicks'],1)
        self.assertEqual(self.job()['job_checks'],1)
        self.assertTrue(joined_course(self.driver.snapshot(False),self.course))
        self.assertEqual(authentication_state(self.driver.snapshot(False)),'signed_in')

    def test_unverified_success_never_redirects_away_from_class_screen(self):
        self.driver.open=True;self.driver.confirm_click=False
        self.service.process_job(self.now)
        self.assertEqual(self.job()['action_state'],'unverified')
        self.service.process_job(self.now+timedelta(minutes=1))
        self.assertEqual(len(self.driver.navigations),2)
        self.assertEqual(self.driver.refreshes,0)
        self.assertEqual(self.driver.clicks,1)

    def test_login_overlay_on_class_route_reports_sign_in_required(self):
        self.driver.url=self.driver.url.replace('/course/','/class/').removesuffix('/overview')
        self.driver.login=True
        self.service.process_job(self.now)
        self.assertEqual(self.job()['action_state'],'sign_in_required')
        self.assertEqual(self.driver.clicks,0)

    def test_waiting_page_is_preserved_and_join_is_detected_between_retry_slots(self):
        self.service.process_job(self.now)
        self.service.process_job(self.now+timedelta(seconds=59))
        self.assertEqual(self.driver.refreshes,0)
        self.assertEqual(self.driver.clicks,0)
        self.driver.open=True
        self.service.process_job(self.now+timedelta(seconds=60))
        self.assertEqual(self.driver.refreshes,0)
        self.assertEqual(len(self.driver.navigations),2)
        self.assertEqual(self.driver.clicks,1)
        self.assertEqual(self.job()['action_state'],'joined')

    def test_confirmed_class_is_left_open_on_later_ticks(self):
        self.driver.open=True;self.service.process_job(self.now)
        self.service.process_job(self.now+timedelta(minutes=1))
        self.assertEqual(len(self.driver.navigations),2)
        self.assertEqual(self.driver.refreshes,0)
        self.assertEqual(self.driver.clicks,1)

    def test_each_failed_retry_posts_a_followup_and_records_a_check(self):
        initial=len(self.sent)
        for minute in (0,5,6):
            now=self.now+timedelta(minutes=minute)
            self.service.process_job(now);self.scheduler.tick(now)
        self.assertEqual(len(self.sent)-initial,3)
        self.assertEqual(self.job()['job_checks'],3)
        self.assertEqual(len(self.job()['checks']),3)
        self.assertEqual(self.job()['job_clicks'],0)
        self.assertNotEqual(self.sent[-1],self.sent[-2])

    def test_join_success_edits_latest_status_and_posts_confirmation(self):
        self.service.process_job(self.now);self.scheduler.tick(self.now)
        old_status=self.job()['discord_message_id']
        self.driver.open=True
        self.service.process_job(self.now+timedelta(minutes=5));self.scheduler.tick(self.now+timedelta(minutes=5))
        self.assertIn(old_status,[i for i,m in self.edits])
        self.assertTrue(all('checked in' in m for i,m in self.edits))
        self.assertTrue(any('program successful' in m for m in self.sent))
        self.assertFalse(any(e['action_state']=='warning' for e in self.store.events()))

    def test_success_is_not_inferred_from_a_click_or_leave_button_alone(self):
        snapshot=self.driver.snapshot(False)
        snapshot.update(joined=True,checkedIn=False)
        self.assertFalse(joined_course(snapshot,self.course))
        snapshot.update(checkedIn=True,url=FIXTURE_COURSES['CHEM 201'])
        self.assertFalse(joined_course(snapshot,self.course))

    def test_browser_action_error_is_recorded_instead_of_silently_swallowed(self):
        self.driver.open=True
        self.driver.click_join=Mock(side_effect=BrowserActionError('intercepted'))
        self.service.process_job(self.now)
        self.assertEqual(self.job()['action_state'],'unverified')
        self.assertIn('Browser action failed',self.job()['message'])
        self.assertEqual(self.job()['job_clicks'],1)
        self.assertEqual(self.job()['notification'],'pending')

    def test_manual_control_reports_hold_without_clicking(self):
        self.driver.open=True
        self.service.process_job(self.now,manual=True)
        self.assertEqual(self.job()['action_state'],'manual_control')
        self.assertEqual(self.driver.clicks,0)
        self.service.process_job(self.now+timedelta(minutes=5),manual=False)
        self.assertEqual(self.job()['action_state'],'joined')

    def test_default_retries_beyond_ten_minutes_until_class_end(self):
        self.service.process_job(self.now+timedelta(minutes=12))
        self.assertEqual(self.job()['action_state'],'waiting')
        self.driver.open=True
        self.service.process_job(self.now+timedelta(minutes=13))
        self.assertEqual(self.job()['action_state'],'joined')

    def test_retry_stops_at_class_end_without_claiming_success(self):
        self.driver.open=True
        self.service.process_job(self.now+timedelta(minutes=51))
        self.assertEqual(self.job()['action_state'],'expired')
        self.assertEqual(self.driver.clicks,0)
        self.assertIn('NOT a success',self.job()['message'])

    def test_live_expired_job_is_revived_for_retries_until_class_end(self):
        with self.store.connection() as db:
            db.execute("UPDATE events SET action_state='expired',action_deadline=? WHERE id=?",((self.now+timedelta(minutes=10)).isoformat(),self.job_id))
        self.scheduler.tick(self.now+timedelta(minutes=12))
        self.assertEqual(self.job()['action_state'],'waiting')
        self.driver.open=True;self.service.process_job(self.now+timedelta(minutes=12))
        self.assertEqual(self.job()['action_state'],'joined')

    def test_deleted_discord_message_falls_back_to_new_success_post(self):
        self.driver.open=True;self.service.process_job(self.now)
        self.scheduler.editor=Mock(side_effect=HTTPError('redacted',404,'deleted',{},None))
        self.scheduler.tick(self.now)
        self.assertEqual(self.job()['notification'],'sent')
        self.assertTrue(any('Success:' in m for m in self.sent))


class DiscordRecoveryTests(unittest.TestCase):
    def test_auth_warnings_stop_at_three_across_restart_then_confirm_recovery(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'db.sqlite3';store=Store(path)
            store.save_settings({'notifications_enabled':True})
            now=datetime(2026,10,27,12,tzinfo=timezone.utc)
            sender=Mock(return_value='123456');editor=Mock(return_value='123456')
            for minute in range(8):
                store=Store(path)
                stamp=now+timedelta(minutes=minute)
                store.report_auth('sign_in_required' if minute%2 else 'unavailable','Error',stamp)
                Scheduler(store,sender=sender,editor=editor).tick(stamp)
            self.assertEqual(sender.call_count,3)
            self.assertEqual(len(store.events()),3)
            self.assertTrue(store.auth_incident_active())
            stamp=now+timedelta(minutes=9)
            store.report_auth('signed_in','Confirmed recovery',stamp)
            Scheduler(store,sender=sender,editor=editor).tick(stamp)
            self.assertEqual(sender.call_count,4)
            editor.assert_called_once()
            self.assertFalse(store.auth_incident_active())
            store.report_auth('signed_in','Still healthy',stamp)
            self.assertEqual(len(store.events()),4)
            store.report_auth('sign_in_required','New incident',stamp+timedelta(minutes=1))
            self.assertEqual(len(store.events()),5)

    def test_upgrade_counts_existing_warnings_toward_limit(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'db.sqlite3';store=Store(path)
            now=datetime(2026,10,27,12,tzinfo=timezone.utc)
            for minute in range(3):
                store.report_auth('sign_in_required','Error',now+timedelta(minutes=minute))
            with store.connection() as db:
                db.execute('ALTER TABLE system_incidents DROP COLUMN warning_count')
            store=Store(path)
            store.report_auth('unavailable','Error after upgrade',now+timedelta(minutes=4))
            self.assertEqual(len(store.events()),3)
            store.report_auth('signed_in','Confirmed',now+timedelta(minutes=5))
            self.assertEqual(len(store.events()),4)

    def test_previous_version_auth_warning_is_resolved_after_upgrade(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'db.sqlite3';store=Store(path)
            now=datetime(2026,10,27,12,tzinfo=timezone.utc)
            store.add_system_event('old-auth-warning','Sign-in check','Not signed in',now,'auth_warning')
            upgraded=Store(path)
            self.assertTrue(upgraded.auth_incident_active())
            upgraded.report_auth('signed_in','Recovered and verified',now+timedelta(minutes=1))
            self.assertTrue(any(e['action_state']=='auth_recovered' for e in upgraded.events()))
            self.assertFalse(upgraded.auth_incident_active())

    def test_wait_true_returns_message_id_and_patch_edits_that_message(self):
        with patch('app.core.build_opener') as opener:
            response=opener.return_value.open.return_value.__enter__.return_value
            response.status=200;response.read.return_value=b'{"id":"123456"}'
            self.assertEqual(send_notification({},'Checking','https://discord.com/api/webhooks/1/token'),'123456')
            request=opener.return_value.open.call_args.args[0]
            self.assertTrue(request.full_url.endswith('?wait=true'))
            edit_notification({},'Confirmed','https://discord.com/api/webhooks/1/token','123456')
            request=opener.return_value.open.call_args.args[0]
            self.assertEqual(request.method,'PATCH')
            self.assertTrue(request.full_url.endswith('/messages/123456'))
            self.assertEqual(json.loads(request.data)['allowed_mentions'],{'parse':[]})

    def test_auth_incident_recovery_survives_restart_and_edits_last_warning(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'db.sqlite3';store=Store(path);store.save_settings({'notifications_enabled':True})
            now=datetime(2026,10,27,12,tzinfo=timezone.utc)
            store.report_auth('sign_in_required','Error',now)
            sender=Mock(return_value='123456');editor=Mock(return_value='123456')
            scheduler=Scheduler(store,sender=sender,editor=editor)
            scheduler.tick(now)
            store=Store(path)
            store.report_auth('signed_in','✅ Sign-in recovered and verified',now+timedelta(minutes=1))
            Scheduler(store,sender=sender,editor=editor).tick(now+timedelta(minutes=1))
            editor.assert_called_once()
            self.assertEqual(editor.call_args.args[-1],'123456')
            self.assertEqual(sender.call_count,2)
            self.assertFalse(store.auth_incident_active())
            store.report_auth('signed_in','Healthy',now+timedelta(minutes=2))
            self.assertEqual(len(store.events()),2)


if __name__=='__main__':unittest.main()
