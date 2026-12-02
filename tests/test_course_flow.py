import tempfile
import unittest
from datetime import datetime,timedelta,timezone
from pathlib import Path
from unittest.mock import Mock,patch

from app.browser import Chrome,BrowserService,BrowserActionError,COURSES,ELEMENT,course_identity
from test_browser import FIXTURE_COURSES
from app.core import Store
from test_browser import FakeChrome


class CourseNavigationTests(unittest.TestCase):
    def test_courses_card_resolves_actual_url_and_secondary_heading(self):
        chrome=Chrome('unused');stage={'value':'courses'}
        actual='https://student.iclicker.com/#/course/actual-id/overview'
        chrome.navigate=Mock()
        chrome.snapshot=lambda *a:({'url':COURSES,'heading':'Courses','login':False} if stage['value']=='courses' else
                                  {'url':actual,'heading':'Overview','headings':['Overview','Test'],'login':False})
        chrome.script=Mock(return_value={'count':1,'element':{ELEMENT:'course-card'}})
        chrome.command=lambda *a:stage.update(value='course')
        course={'course_url':'https://student.iclicker.com/#/course/stale-id/overview','iclicker_name':'Test'}
        self.assertEqual(chrome.open_course(course),actual)
        chrome.navigate.assert_called_once_with(COURSES)
        self.assertTrue(course_identity(chrome.snapshot(),{**course,'course_url':actual}))
        self.assertFalse(course_identity(chrome.snapshot(),course))

    def test_duplicate_names_cannot_select_an_arbitrary_class(self):
        chrome=Chrome('unused');chrome.navigate=Mock();chrome.command=Mock()
        chrome.snapshot=Mock(return_value={'url':COURSES,'heading':'Courses','login':False})
        chrome.script=Mock(return_value={'count':2,'element':None})
        with self.assertRaisesRegex(BrowserActionError,'Multiple courses'):
            chrome.open_course({'iclicker_name':'Test'})
        chrome.command.assert_not_called()


class FullTestAndCleanupTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.store=Store(Path(self.temp.name)/'db.sqlite3')
        self.course=self.store.save_class({'name':'BIO 101','course_url':FIXTURE_COURSES['BIO 101'],'days':[0],'time':'09:00','end_time':'09:50','enabled':True})
        self.service=BrowserService(self.store,self.temp.name);self.driver=self.service.driver=FakeChrome()
        self.service.auth_state='signed_in';self.service.check_auth=Mock()
        self.now=datetime(2026,10,26,13,tzinfo=timezone.utc)
        self.sleep=patch('app.browser.time.sleep');self.sleep.start();self.addCleanup(self.sleep.stop)

    def test_one_time_test_joins_with_auto_off_and_keeps_the_session_open(self):
        self.driver.open=True
        result=self.service.run_full_test(self.course['id'],self.now)
        self.assertTrue(result['ok'])
        self.assertEqual(self.driver.clicks,1)
        self.assertNotEqual(self.driver.url,COURSES)
        event=self.store.events()[0]
        self.assertEqual(event['action_state'],'test_passed')
        self.assertTrue(event['test_steps'])
        self.assertFalse(self.store.settings()['automatic_join'])

    def test_closed_class_reports_failure_without_claiming_success(self):
        result=self.service.run_full_test(self.course['id'],self.now)
        self.assertFalse(result['ok'])
        self.assertEqual(self.store.events()[0]['action_state'],'test_failed')
        self.assertEqual(self.driver.clicks,0)
        self.assertNotEqual(self.driver.url,COURSES)
        self.assertEqual(self.driver.navigations,[])

    def test_unconfirmed_click_records_visible_site_error(self):
        self.driver.open=True;self.driver.confirm_click=False
        self.driver.join_diagnostics=lambda:{'alerts':['Location required'],'geolocation':'prompt'}
        result=self.service.run_full_test(self.course['id'],self.now)
        self.assertFalse(result['ok'])
        self.assertIn('iClicker error: Location required',result['test_steps'])
        self.assertTrue(any('permission: prompt' in step for step in result['test_steps']))

    def test_manual_hold_rejects_test_before_any_navigation(self):
        self.service.interactive_until=float('inf')
        with self.assertRaisesRegex(BrowserActionError,'Stop manual'):
            self.service.run_full_test(self.course['id'],self.now)
        self.assertEqual(self.driver.navigations,[])

    def test_test_discovers_missing_overview_url(self):
        self.store.save_class({**self.course,'course_url':''},self.course['id'])
        self.driver.open=True
        original=self.driver.open_course
        self.driver.open_course=lambda course:original({**course,'course_url':self.course['course_url']})
        result=self.service.run_full_test(self.course['id'],self.now)
        self.assertTrue(result['ok'])
        self.assertEqual(self.store.classes()[0]['course_url'],self.course['course_url'])

    def test_disable_returns_even_with_global_automation_off(self):
        self.store.save_class({**self.course,'enabled':False},self.course['id'])
        self.service.cleanup_course(self.now)
        self.assertEqual(self.driver.navigations,[COURSES])

    def test_session_is_preserved_until_end_then_returns(self):
        self.store.add_event(self.course,'2026-10-26',self.now,{'automatic_join':True,'notifications_enabled':False},self.now)
        self.driver.joined=True
        self.service.cleanup_course(self.now+timedelta(minutes=49))
        self.assertEqual(self.driver.navigations,[])
        self.service.cleanup_course(self.now+timedelta(minutes=50))
        self.assertEqual(self.driver.navigations,[COURSES])
