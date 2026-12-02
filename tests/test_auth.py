import tempfile
import unittest
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from app.browser import BrowserError, BrowserService, Chrome, COURSES, LOGIN, authentication_state
from app.core import Scheduler, Store


class AuthChrome:
    def __init__(self):
        self.state = 'signed_in'
        self.restore_sso = False
        self.logins = 0
        self.probes = 0
        self.idle_probes = []
        self.url = 'https://student.iclicker.com/#/course/example/session'
        self.locations = []

    def start_login(self):
        self.set_location(None)
        self.logins += 1
        self.url = LOGIN
        if self.restore_sso:
            self.state = 'signed_in'
            self.url = COURSES

    def set_location(self, value):
        self.locations.append(value)

    @contextmanager
    def auth_probe(self):
        self.probes += 1
        original = self.url
        self.url = COURSES
        try:
            yield
        finally:
            self.url = original

    @contextmanager
    def idle_auth_probe(self, course=None):
        self.idle_probes.append(course)
        yield


class AuthMonitorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name) / 'db.sqlite3')
        self.store.save_settings({'notifications_enabled': True})
        self.service = BrowserService(self.store, self.temp.name)
        self.service.boot_monotonic = 0
        self.driver = self.service.driver = AuthChrome()
        self.service.wait_for_auth = Mock(side_effect=lambda *a, **kw: self.driver.state)
        self.now = datetime(2026,10,27,12,tzinfo=timezone.utc)

    def check(self, seconds=0, startup=False):
        self.service.check_auth(startup=startup, now=self.now+timedelta(seconds=seconds), monotonic=seconds)

    def test_startup_reuses_valid_session_without_login(self):
        self.check(startup=True)
        self.assertEqual(self.driver.logins, 0)
        self.assertEqual(self.service.auth_state, 'signed_in')
        self.assertEqual(self.store.events(), [])
        self.assertEqual(self.service.auth_due, 3600)

    def test_startup_attempts_school_sso_automatically(self):
        self.driver.state = 'sign_in_required'
        self.driver.restore_sso = True
        self.check(startup=True)
        self.assertEqual(self.driver.logins, 1)
        self.assertEqual(self.driver.locations, [None])
        self.assertEqual(self.service.auth_state, 'signed_in')
        self.assertEqual(self.store.events(), [])

    def test_mfa_required_queues_warning_on_startup(self):
        self.driver.state = 'sign_in_required'
        self.check(startup=True)
        event = self.store.events()[0]
        self.assertIsNone(event['class_id'])
        self.assertEqual(event['notification'], 'pending')
        self.assertIn('not signed in', event['message'])
        self.assertIn('MFA', event['message'])

    def test_hourly_checks_do_not_run_early(self):
        self.check(startup=True)
        self.driver.state = 'sign_in_required'
        self.check(3599)
        self.assertEqual(self.driver.probes, 0)
        self.check(3600)
        self.assertEqual(self.driver.probes, 1)
        self.assertEqual(len(self.store.events()), 1)
        self.assertEqual(self.driver.logins, 1)  # Try saved SSO before asking for MFA.

    def test_signed_out_minute_updates_until_recovery(self):
        self.driver.state = 'sign_in_required'
        self.check(startup=True)
        self.check(60, startup=True)  # Browser restart in the same app boot.
        self.assertEqual(len(self.store.events()), 2)
        self.check(3660)
        self.assertEqual(len(self.store.events()), 3)

    def test_new_app_start_notifies_even_in_same_hour(self):
        self.driver.state = 'sign_in_required'
        self.check(startup=True)
        other = BrowserService(self.store, self.temp.name)
        other.driver = self.driver
        other.wait_for_auth = Mock(return_value='sign_in_required')
        other.check_auth(startup=True, now=self.now, monotonic=60)
        self.assertEqual(len(self.store.events()), 2)

    def test_hourly_probe_preserves_active_class_tab(self):
        original = self.driver.url
        self.check(startup=True)
        self.check(3600)
        self.assertEqual(self.driver.url, original)
        self.assertEqual(self.driver.probes, 1)

    def test_manual_control_defers_probe_until_released(self):
        self.service.interactive_until = 4000
        self.check(3600)
        self.assertEqual(self.driver.probes, 0)
        self.assertIsNone(self.service.auth_last_check)
        self.service.interactive_until = 0
        self.check(3601)
        self.assertEqual(self.driver.probes, 1)

    def test_unavailable_browser_is_not_reported_as_signed_out(self):
        self.service.driver = None
        self.check()
        self.assertEqual(self.service.auth_state, 'unavailable')
        self.assertIn('could not be verified', self.store.events()[0]['message'])
        self.assertNotIn('is not signed in', self.store.events()[0]['message'])

    def test_probe_error_notifies_and_restores_tab(self):
        original = self.driver.url
        self.service.wait_for_auth.side_effect = BrowserError('sanitized failure')
        self.check()
        self.assertEqual(self.driver.url, original)
        self.assertEqual(self.service.auth_state, 'unavailable')
        self.assertEqual(len(self.store.events()), 1)

    def test_auth_warnings_deliver_while_class_macros_paused(self):
        self.store.save_settings({'notifications_enabled': True, 'paused': True})
        course=self.store.save_class({'name':'BIO 101','days':[0],'time':'09:00','end_time':'09:50','enabled':True})
        for i in range(12):
            self.store.add_event(course,f'manual-fixture-{i}',self.now-timedelta(seconds=1),self.store.settings())
        self.driver.state = 'sign_in_required'
        self.check(startup=True)
        messages = []
        Scheduler(self.store, sender=lambda s,m,t: messages.append(m)).tick(self.now)
        self.assertEqual(len(messages), 1)
        self.assertIn('not signed in', messages[0])
        self.assertEqual(next(e for e in self.store.events() if e['class_id'] is not None)['notification'],'pending')

    def test_disabled_notifications_keep_warning_in_activity(self):
        self.store.save_settings({'notifications_enabled': False})
        self.driver.state = 'sign_in_required'
        self.check(startup=True)
        self.assertEqual(self.store.events()[0]['notification'], 'disabled')

    def test_monitor_state_reports_last_and_next_check(self):
        self.check(startup=True)
        state=self.service.public_state()
        self.assertEqual(state['auth_state'],'signed_in')
        self.assertEqual(state['auth_last_check'],self.now.isoformat())
        self.assertEqual(state['auth_next_check'],(self.now+timedelta(hours=1)).isoformat())

    def test_finish_rescans_current_page_and_resets_healthy_interval(self):
        self.driver.state = 'sign_in_required'
        self.check(startup=True)
        self.driver.state = 'signed_in'
        self.service.interactive_until = 9999
        self.service.resume_automation(now=self.now+timedelta(seconds=60),monotonic=60)
        self.assertEqual(self.service.interactive_until,0)
        self.assertEqual(self.service.auth_state,'signed_in')
        self.assertEqual(self.service.auth_due,3660)
        self.assertEqual(self.driver.probes,0)
        for seconds in (120,180,240,3600):
            self.check(seconds)
        self.assertEqual(len(self.store.events()),2)  # one error, one recovery
        self.assertFalse(self.store.auth_incident_active())

    def test_finish_uses_startup_sso_when_still_logged_out(self):
        self.driver.state = 'sign_in_required'
        self.driver.restore_sso = True
        self.service.resume_automation(now=self.now,monotonic=0)
        self.assertEqual(self.driver.logins,1)
        self.assertEqual(self.service.auth_due,3600)

    def test_idle_course_probe_runs_after_fifteen_minutes_and_stays_quiet(self):
        enabled=self.store.save_class({'name':'Idle fixture','days':[0],'time':'09:00','end_time':'09:50','enabled':True})
        self.check(startup=True)
        self.service.check_idle_auth(now=self.now,monotonic=899)
        self.assertEqual(self.driver.idle_probes,[])
        self.service.check_idle_auth(now=self.now,monotonic=900)
        self.assertEqual(self.driver.idle_probes[0]['id'],enabled['id'])
        self.service.check_idle_auth(now=self.now,monotonic=901)
        self.assertEqual(len(self.driver.idle_probes),1)
        self.assertEqual(self.store.events(),[])

    def test_recent_input_and_manual_control_defer_idle_probe(self):
        self.check(startup=True)
        self.service.last_browser_activity=850
        self.service.check_idle_auth(monotonic=900)
        self.service.interactive_until=2000
        self.service.check_idle_auth(monotonic=1800)
        self.assertEqual(self.driver.idle_probes,[])
        self.service.interactive_until=0
        self.service.check_idle_auth(monotonic=1801)
        self.assertEqual(len(self.driver.idle_probes),1)

    def test_idle_logout_attempts_sso_before_notifying_and_recovers(self):
        self.check(startup=True)
        self.driver.state='sign_in_required';self.driver.restore_sso=True
        self.service.check_idle_auth(now=self.now,monotonic=900)
        self.assertEqual(self.driver.logins,1)
        self.assertEqual(self.service.auth_state,'signed_in')
        self.assertEqual(self.store.events(),[])

    def test_idle_unresolved_login_alerts_then_verifies_recovery(self):
        self.check(startup=True)
        self.driver.state='sign_in_required'
        self.service.check_idle_auth(now=self.now,monotonic=900)
        self.assertEqual(self.driver.logins,1)
        self.assertIn('could not complete',self.store.events()[0]['message'])
        self.driver.restore_sso=True
        self.check(960)
        self.assertEqual(self.service.auth_state,'signed_in')
        self.assertEqual(len(self.store.events()),2)
        self.assertTrue(any('recovered and verified' in e['message'] for e in self.store.events()))

    def test_idle_with_no_enabled_course_uses_courses_only(self):
        self.store.save_class({'name':'Disabled','days':[0],'time':'09:00','end_time':'09:50','enabled':False})
        self.check(startup=True)
        self.service.check_idle_auth(monotonic=900)
        self.assertEqual(self.driver.idle_probes,[None])

    def test_idle_login_failure_retains_three_alert_cap(self):
        self.check(startup=True)
        self.driver.state='sign_in_required'
        self.service.check_idle_auth(now=self.now,monotonic=900)
        for seconds in range(960,1321,60):
            self.check(seconds)
        self.assertEqual(len(self.store.events()),3)
        self.assertGreater(self.driver.logins,3)  # Recovery checks continue quietly.

    def test_visible_logout_advances_next_auth_check(self):
        self.check(startup=True)
        self.driver.snapshot=Mock(return_value={'url':LOGIN,'login':True,'width':1100,'height':850})
        self.driver.screenshot=Mock(return_value=b'fixture')
        with patch('app.browser.time.monotonic',return_value=100):
            self.service.update()
        self.assertEqual(self.service.auth_due,100)


class IdleCourseRouteTests(unittest.TestCase):
    def test_real_navigation_resets_idle_timer_but_snapshots_do_not(self):
        chrome=Chrome('fixture-profile');chrome.request=Mock(return_value={});chrome.on_activity=Mock()
        chrome.command('GET','/screenshot')
        chrome.command('POST','/execute/sync',{'script':'return document.title'})
        chrome.on_activity.assert_not_called()
        chrome.command('POST','/url',{'url':COURSES})
        chrome.command('POST','/element/card/click',{})
        self.assertEqual(chrome.on_activity.call_count,2)

    def test_checked_in_window_is_preserved(self):
        chrome=Chrome('fixture-profile')
        chrome.snapshot=Mock(return_value={'url':'https://student.iclicker.com/#/class/example','checkedIn':True,'login':False})
        chrome.open_course=Mock();chrome.navigate=Mock()
        with chrome.idle_auth_probe({'id':1}):pass
        chrome.open_course.assert_not_called();chrome.navigate.assert_not_called()

    def test_course_redirect_to_login_is_passed_to_monitor(self):
        chrome=Chrome('fixture-profile')
        chrome.snapshot=Mock(side_effect=[{'url':COURSES,'heading':'Courses','login':False},{'url':LOGIN,'login':True}])
        from app.browser import BrowserActionError
        chrome.open_course=Mock(side_effect=BrowserActionError('Login redirect'))
        with chrome.idle_auth_probe({'id':1}):pass
        chrome.open_course.assert_called_once_with({'id':1})

    def test_missing_course_on_fresh_signed_in_courses_does_not_fake_logout(self):
        from app.browser import BrowserActionError
        chrome=Chrome('fixture-profile')
        chrome.snapshot=Mock(return_value={'url':COURSES,'heading':'Courses','login':False})
        chrome.open_course=Mock(side_effect=BrowserActionError('Course not found'))
        with chrome.idle_auth_probe({'id':1}):pass


class AuthenticationDetectionTests(unittest.TestCase):
    def test_heading_and_origin_needed_for_signed_in(self):
        self.assertEqual(authentication_state({'url':COURSES,'heading':'Courses','login':False}), 'signed_in')
        self.assertNotEqual(authentication_state({'url':COURSES,'heading':'','login':False}), 'signed_in')
        self.assertNotEqual(authentication_state({'url':'https://student.iclicker.com.evil.invalid/#/courses','heading':'Courses','login':False}), 'signed_in')
        self.assertEqual(authentication_state({'url':LOGIN,'login':True}), 'sign_in_required')

    def test_probe_uses_the_same_tab_and_preserves_checked_in_page(self):
        chrome=Chrome('unused');chrome.command=Mock();chrome.navigate=Mock()
        chrome.snapshot=Mock(return_value={'url':'https://student.iclicker.com/#/class/example','heading':'Class','checkedIn':True,'login':False})
        with chrome.auth_probe():pass
        chrome.navigate.assert_not_called();chrome.command.assert_not_called()
        chrome.snapshot.return_value={'url':COURSES,'heading':'Courses','login':False}
        chrome.navigate.side_effect=BrowserError('offline')
        with self.assertRaises(BrowserError):
            with chrome.auth_probe():pass
        chrome.command.assert_not_called()  # No new-window command, even on failure.



if __name__=='__main__': unittest.main()
