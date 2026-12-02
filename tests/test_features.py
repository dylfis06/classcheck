import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from app.browser import Chrome, validate_location
from test_browser import FIXTURE_COURSES
from app.core import Scheduler, Store, occurrence, validate_class
from app.maps import PlaceSearch
from test_browser import FakeChrome
from app.browser import BrowserService

UTC = timezone.utc


class FeatureTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'db.sqlite3'
        self.store = Store(self.path)
        self.course = self.store.save_class({'name':'BIO 101','course_url':FIXTURE_COURSES['BIO 101'],'days':[0,2,4],'time':'09:00','end_time':'09:50',
                                             'enabled':True,'timezone':'America/New_York'})
        self.meeting = datetime(2026,10,26,13,tzinfo=UTC)
        self.item = occurrence(self.course,date(2026,10,26))
        self.store.save_settings({'automatic_join':True,'notifications_enabled':True})
        self.delivered = []
        self.scheduler = Scheduler(self.store,sender=lambda settings,message,token:self.delivered.append(message))

    def test_random_boundaries_and_persistence(self):
        with patch('app.core.secrets.randbelow',return_value=0) as draw:
            planned=self.store.planned_join(self.course,self.item)
            self.assertEqual(planned,self.meeting-timedelta(minutes=1))
            self.assertEqual(Store(self.path).planned_join(self.course,self.item),planned)
            draw.assert_called_once_with(121)
        next_item=occurrence(self.course,date(2026,10,28))
        with patch('app.core.secrets.randbelow',return_value=120):
            self.assertEqual(self.store.planned_join(self.course,next_item),next_item['meeting']-timedelta(minutes=3))

    def test_concurrent_draws_share_one_persisted_time(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            times=list(pool.map(lambda _:Store(self.path).planned_join(self.course,self.item),range(8)))
        self.assertEqual(len(set(times)),1)
        self.assertTrue(timedelta(minutes=1)<=self.meeting-times[0]<=timedelta(minutes=3))

    def test_randomization_off_joins_at_start(self):
        self.assertEqual(self.store.planned_join({**self.course,'randomize_join':False},self.item),self.meeting)

    def test_zero_reminder_lead_does_not_prevent_early_join(self):
        self.store.save_class({**self.course,'lead_minutes':0},self.course['id'])
        with patch('app.core.secrets.randbelow',return_value=120):
            self.scheduler.tick(self.meeting-timedelta(minutes=3))
        job=self.store.events()[0]
        self.assertEqual(datetime.fromisoformat(job['join_at']),self.meeting-timedelta(minutes=3))
        self.assertEqual(job['meeting_at'],self.meeting.isoformat())

    def test_waiting_page_observation_does_not_generate_extra_failed_checks(self):
        self.scheduler.tick(self.meeting-timedelta(minutes=5))
        service=BrowserService(self.store,self.temp.name)
        service.driver=FakeChrome()
        service.process_job(self.meeting)
        scans=service.driver.scans
        for second in (1,20,30,59):
            service.process_job(self.meeting+timedelta(seconds=second))
        self.assertGreater(service.driver.scans,scans)
        self.assertEqual(self.store.events()[0]['job_checks'],1)
        service.process_job(self.meeting+timedelta(minutes=5))
        self.assertEqual(self.store.events()[0]['job_checks'],2)

    def test_unverified_attempt_reconciles_before_retry(self):
        self.scheduler.tick(self.meeting-timedelta(minutes=5))
        service=BrowserService(self.store,self.temp.name)
        driver=service.driver=FakeChrome()
        driver.open=True;driver.confirm_click=False
        with patch('app.browser.time.sleep'):
            service.process_job(self.meeting)
            service.process_job(self.meeting+timedelta(seconds=59))
            self.assertEqual(driver.clicks,1)
            service.process_job(self.meeting+timedelta(minutes=5))
        self.assertEqual(driver.clicks,2)

    def test_no_second_click_if_uncertain_attempt_was_actually_joined(self):
        self.scheduler.tick(self.meeting-timedelta(minutes=5))
        service=BrowserService(self.store,self.temp.name)
        driver=service.driver=FakeChrome();driver.open=True;driver.confirm_click=False
        with patch('app.browser.time.sleep'):
            service.process_job(self.meeting)
        driver.joined=True
        service.process_job(self.meeting+timedelta(minutes=5))
        self.assertEqual(driver.clicks,1)
        self.assertEqual(self.store.events()[0]['action_state'],'joined')

    def test_five_minute_warning_is_in_check_not_an_extra_message(self):
        self.scheduler.tick(self.meeting-timedelta(minutes=5))
        service=BrowserService(self.store,self.temp.name);service.driver=FakeChrome()
        service.process_job(self.meeting)
        self.scheduler.tick(self.meeting)
        service.process_job(self.meeting+timedelta(minutes=5))
        self.scheduler.tick(self.meeting+timedelta(minutes=5))
        self.assertIn('⚠',self.delivered[-1])
        self.assertFalse(any(e['action_state']=='warning' for e in self.store.events()))
        before=len(self.delivered)
        Scheduler(Store(self.path),sender=lambda s,m,t:self.delivered.append(m)).tick(self.meeting+timedelta(minutes=5,seconds=1))
        self.assertEqual(len(self.delivered),before)

    def test_warning_suppressed_after_confirmed_join(self):
        self.scheduler.tick(self.meeting-timedelta(minutes=5))
        with self.store.connection() as db:db.execute("UPDATE events SET action_state='joined'")
        self.scheduler.tick(self.meeting+timedelta(minutes=6))
        self.assertFalse(any(e['action_state']=='warning' for e in self.store.events()))

    def test_short_join_window_expires_without_an_extra_warning(self):
        self.store.save_class({**self.course,'grace_minutes':1,'retry_until_end':False},self.course['id'])
        self.scheduler.tick(self.meeting-timedelta(minutes=5))
        service=BrowserService(self.store,self.temp.name);service.driver=FakeChrome()
        service.process_job(self.meeting+timedelta(minutes=2))
        self.scheduler.tick(self.meeting+timedelta(minutes=5))
        self.assertFalse(any(e['action_state']=='warning' for e in self.store.events()))
        self.assertTrue(any(e['action_state']=='expired' for e in self.store.events()))

    def test_disabled_class_or_global_pause_suppresses_warning(self):
        self.scheduler.tick(self.meeting-timedelta(minutes=5))
        self.store.save_class({**self.course,'enabled':False},self.course['id'])
        self.scheduler.tick(self.meeting+timedelta(minutes=6))
        self.assertFalse(any(e['action_state']=='warning' for e in self.store.events()))

    def test_browser_location_applies_on_correct_job(self):
        location={'enabled':True,'label':'Lecture building','latitude':44.9,'longitude':-68.67,'accuracy_m':20}
        self.store.save_class({**self.course,'location':location},self.course['id'])
        self.scheduler.tick(self.meeting-timedelta(minutes=5))
        service=BrowserService(self.store,self.temp.name);service.driver=FakeChrome()
        service.process_job(self.meeting)
        self.assertEqual(service.driver.locations[-1],location)


class LocationTests(unittest.TestCase):
    def test_coordinates_and_accuracy_validation(self):
        self.assertFalse(validate_location(None)['enabled'])
        for change in ({'latitude':91},{'longitude':-181},{'latitude':float('nan')},{'accuracy_m':0},{'longitude':True}):
            with self.assertRaises(ValueError):validate_location({'enabled':True,'latitude':44.9,'longitude':-68.67,'accuracy_m':20,**change})
        with self.assertRaises(ValueError):validate_location({'enabled':True})

    def test_override_is_cleared_for_next_class(self):
        chrome=Chrome('unused');chrome.command=Mock()
        chrome.set_location({'enabled':True,'latitude':44.9,'longitude':-68.67,'accuracy_m':15})
        commands=[c.args[2] for c in chrome.command.call_args_list]
        self.assertEqual(commands[-1],{'cmd':'Emulation.setGeolocationOverride','params':{'latitude':44.9,'longitude':-68.67,'accuracy':15}})
        chrome.set_location({'enabled':False})
        self.assertEqual(chrome.command.call_args_list[-2].args[2]['cmd'],'Emulation.clearGeolocationOverride')
        self.assertEqual(chrome.command.call_args_list[-1].args[2]['params']['setting'],'prompt')

    def test_search_is_cached_and_rate_limited(self):
        data={'features':[{'geometry':{'coordinates':[-68.67,44.9]},'properties':{'name':'Lecture hall','city':'Springfield'}}]}
        with patch('app.maps.urlopen') as opener,patch('app.maps.time.monotonic',return_value=100):
            opener.return_value.__enter__.return_value.read.return_value=json.dumps(data).encode()
            search=PlaceSearch();result=search.search('Lecture hall Springfield')
            self.assertEqual(result[0]['latitude'],44.9)
            self.assertEqual(search.search('Lecture hall Springfield'),result)
            opener.assert_called_once()
            with self.assertRaises(ValueError):search.search('Another lecture hall Springfield')

    def test_random_range_validation(self):
        with self.assertRaises(ValueError):validate_class({'name':'Test','days':[0],'time':'09:00','end_time':'10:00','join_early_min':3,'join_early_max':1})


if __name__=='__main__':unittest.main()
