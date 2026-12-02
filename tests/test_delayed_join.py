import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from app.browser import BrowserService, Chrome, BrowserActionError, COURSES, ELEMENT
from test_browser import FIXTURE_COURSES
from app.core import Store, Scheduler
from test_browser import FakeChrome


class DelayedJoinTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.store=Store(Path(self.temp.name)/'db')
        self.course=self.store.save_class({'name':'BIO 101','course_url':FIXTURE_COURSES['BIO 101'],'days':[0],'time':'09:00','end_time':'09:50','enabled':True,'randomize_join':False})
        self.now=datetime(2026,10,26,13,tzinfo=timezone.utc)
        self.store.save_settings({'automatic_join':True})
        Scheduler(self.store).tick(self.now)
        self.service=BrowserService(self.store,self.temp.name)
        self.driver=self.service.driver=FakeChrome()
        self.sleep=patch('app.browser.time.sleep');self.sleep.start();self.addCleanup(self.sleep.stop)

    def test_full_test_waits_for_delayed_join_without_reopening_courses(self):
        self.service.auth_state='signed_in';self.service.check_auth=Mock()
        original=self.driver.snapshot
        scans=[]
        def delayed(include_join=True):
            scans.append(include_join)
            if len(scans)>12:self.driver.open=True
            return original(include_join)
        self.driver.snapshot=delayed
        self.assertTrue(self.service.run_full_test(self.course['id'],self.now)['ok'])
        self.assertGreater(len(scans),12)
        self.assertEqual(self.driver.navigations,[])
        self.assertEqual(self.driver.clicks,1)

    def test_loading_status_does_not_claim_mfa_is_required(self):
        self.driver.snapshot=Mock(return_value={'url':self.course['course_url'],'heading':'','login':False,'width':1100,'height':850})
        self.driver.screenshot=Mock(return_value=b'png')
        self.service.update()
        self.assertEqual(self.service.public_state()['state'],'loading')
        self.assertNotIn('MFA',self.service.public_state()['message'])

    def test_waiting_course_is_not_disturbed_by_authentication_probes(self):
        chrome=Chrome('unused');chrome.snapshot=Mock(return_value=self.driver.snapshot(False))
        chrome.navigate=Mock();chrome.open_course=Mock()
        with chrome.auth_probe():pass
        with chrome.idle_auth_probe(self.course):pass
        chrome.navigate.assert_not_called();chrome.open_course.assert_not_called()

    def test_newly_open_button_is_not_clicked_while_paused(self):
        self.service.process_job(self.now)
        self.driver.open=True
        self.store.save_settings({'automatic_join':True,'paused':True})
        self.service.process_job(self.now+timedelta(seconds=2))
        self.assertEqual(self.driver.clicks,0)

    def test_wrong_course_is_not_clicked_between_retry_slots(self):
        self.service.process_job(self.now)
        self.driver.url=self.course['course_url'].replace('/course/','/course/wrong-')
        self.driver.open=True
        self.service.process_job(self.now+timedelta(seconds=2))
        self.assertEqual(self.driver.clicks,0)

    def test_native_iclicker_alert_is_captured_without_claiming_logout(self):
        chrome=Chrome('unused');chrome.iclicker_context=True
        response=Mock(status=500)
        response.read.return_value=json.dumps({'value':{'error':'unexpected alert open','data':{'text':'Outside classroom range'}}}).encode()
        with patch('app.browser.http.client.HTTPConnection') as connection:
            connection.return_value.getresponse.return_value=response
            with self.assertRaisesRegex(BrowserActionError,'Outside classroom range'):
                chrome.request('POST','/session/fixture/execute/sync',{})
        self.assertEqual(chrome.last_dialog,'Outside classroom range')

    def test_location_check_reads_browser_without_clicking_or_navigating(self):
        self.driver.location_diagnostics=Mock(return_value={'state':'available','override_matches':True})
        self.assertTrue(self.service.check_location()['ok'])
        self.driver.location_diagnostics.return_value={'state':'available','override_matches':False}
        result=self.service.check_location()
        self.assertFalse(result['ok']);self.assertIn('DOES NOT MATCH',result['message'])
        self.assertEqual(self.driver.clicks,0);self.assertEqual(self.driver.navigations,[])

    def test_location_is_reapplied_after_join_opens_a_new_tab(self):
        chrome=Chrome('unused');chrome._kept_handle='old'
        chrome.location_raw={'enabled':True,'latitude':44.9,'longitude':-68.67,'accuracy_m':20}
        def command(method,path,data=None):
            if path=='/window/handles':return ['old','new']
            if path=='/window' and method=='GET':return 'new'
        chrome.command=command;chrome.set_location=Mock()
        chrome.single_tab(newest=True)
        chrome.set_location.assert_called_once_with(chrome.location_raw,force=True)
