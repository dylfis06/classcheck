"""Join behavior against deterministic browser fixtures, never a real student session."""
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from app.browser import BrowserService, Chrome, course_identity, validate_course_url
from app.core import Scheduler, Store, validate_class

UTC = timezone.utc
FIXTURE_COURSES = {
    "BIO 101": "https://student.iclicker.com/#/course/00000000-0000-4000-8000-000000000101/overview",
    "CHEM 201": "https://student.iclicker.com/#/course/00000000-0000-4000-8000-000000000201/overview",
}


class FakeChrome:
    def __init__(self):
        self.url = FIXTURE_COURSES["BIO 101"]
        self.heading = "BIO 101"
        self.login = False
        self.open = False
        self.joined = False
        self.confirm_click = True
        self.clicks = 0
        self.navigations = []
        self.scans = 0
        self.locations = []
        self.refreshes = 0

    def snapshot(self, include_join=True):
        self.scans += int(include_join)
        return {"url": self.url, "heading": self.heading, "login": self.login,
                "joinVisible": True, "joinEnabled": self.open, "joined": self.joined, "checkedIn":self.joined}

    def navigate(self, url):
        self.navigations.append(url)
        self.url = url

    def refresh(self):
        self.refreshes += 1

    def open_course(self, course):
        self.navigate('https://student.iclicker.com/#/courses')
        self.navigate(course['course_url'])
        return course['course_url']

    def click_join(self):
        self.clicks += 1
        self.joined = self.confirm_click

    def join_diagnostics(self):
        return {'alerts':[],'geolocation':'prompt'}

    def set_location(self, raw=None):
        self.locations.append(raw)


class JoinTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name) / "db.sqlite3")
        self.course = self.store.save_class({"name": "BIO 101", "course_url": FIXTURE_COURSES["BIO 101"], "days": [0,2,4], "time": "09:00", "end_time": "09:50",
                                             "enabled": True, "timezone": "America/New_York", "randomize_join": False, "retry_until_end": False})
        self.now = datetime(2026, 10, 26, 13, 0, tzinfo=UTC)
        self.store.save_settings({"automatic_join": True, "notifications_enabled": True})
        Scheduler(self.store, sender=lambda *args: None).tick(self.now - timedelta(minutes=5))
        self.service = BrowserService(self.store, Path(self.temp.name) / "profile")
        self.chrome = FakeChrome()
        self.service.driver = self.chrome
        self.patcher = patch("app.browser.time.sleep")
        self.patcher.start()
        self.addCleanup(self.patcher.stop)

    def event(self):
        return self.store.events()[0]

    def test_join_waits_for_class_start(self):
        self.chrome.open = True
        self.service.process_job(self.now - timedelta(minutes=1))
        self.assertEqual(self.chrome.clicks, 0)
        self.assertEqual(self.event()["action_state"], "queued")

    def test_join_only_when_open_and_confirmed(self):
        self.service.process_job(self.now)
        self.assertEqual(self.event()["action_state"], "waiting")
        self.assertEqual(self.chrome.clicks, 0)
        self.chrome.open = True
        self.service.process_job(self.now + timedelta(minutes=5,seconds=1))
        self.assertEqual(self.chrome.clicks, 1)
        self.assertEqual(self.event()["action_state"], "joined")
        self.assertEqual(self.event()["notification"], "pending")
        self.service.process_job(self.now + timedelta(minutes=6,seconds=2))
        self.assertEqual(self.chrome.clicks, 1)

    def test_disabled_class_cancels_queued_job(self):
        self.store.save_class({**self.course, "enabled": False}, self.course["id"])
        self.chrome.open = True
        self.service.process_job(self.now)
        self.assertEqual(self.event()["action_state"], "cancelled")
        self.assertEqual(self.chrome.clicks, 0)

    def test_global_pause_or_auto_off_prevents_join(self):
        self.chrome.open = True
        for settings in ({"automatic_join": True, "paused": True}, {"automatic_join": False}):
            self.store.save_settings(settings)
            self.service.process_job(self.now)
            self.assertEqual(self.chrome.clicks, 0)

    def test_expired_window_never_clicks(self):
        self.chrome.open = True
        self.service.process_job(self.now + timedelta(minutes=11))
        self.assertEqual(self.event()["action_state"], "expired")
        self.assertEqual(self.chrome.clicks, 0)

    def test_mfa_required_sends_followup_each_retry(self):
        self.chrome.login = True
        self.chrome.url = "https://login.microsoftonline.com/example"
        self.service.process_job(self.now)
        self.assertEqual(self.event()["action_state"], "sign_in_required")
        self.assertEqual(self.event()["notification"], "pending")
        with self.store.connection() as db:
            db.execute("UPDATE events SET notification='sent'")
        self.service.process_job(self.now + timedelta(minutes=5,seconds=1))
        self.assertEqual(self.event()["notification"], "pending")
        self.assertEqual(self.chrome.clicks, 0)

    def test_session_recovery_within_window(self):
        self.chrome.login = True
        self.service.process_job(self.now)
        self.chrome.login = False
        self.chrome.open = True
        self.service.process_job(self.now + timedelta(minutes=5,seconds=1))
        self.assertEqual(self.event()["action_state"], "joined")

    def test_wrong_course_name_never_clicks(self):
        self.chrome.heading = "HIST 110"
        self.chrome.open = True
        self.service.process_job(self.now)
        self.assertEqual(self.event()["action_state"], "waiting")
        self.assertEqual(self.chrome.clicks, 0)

    def test_wrong_url_cannot_be_overridden_by_matching_name(self):
        snapshot = self.chrome.snapshot()
        snapshot["url"] = FIXTURE_COURSES["CHEM 201"]
        self.assertFalse(course_identity(snapshot, self.course))
        snapshot["url"] = "https://student.iclicker.com.attacker.invalid/#/course/x/overview"
        self.assertFalse(course_identity(snapshot, self.course))

    def test_unverified_click_is_not_repeated_after_restart(self):
        self.chrome.open = True
        self.chrome.confirm_click = False
        self.service.process_job(self.now)
        self.assertEqual(self.event()["action_state"], "unverified")
        restarted = BrowserService(Store(self.store.path), Path(self.temp.name) / "profile")
        restarted.driver = self.chrome
        restarted.process_job(self.now + timedelta(seconds=21))
        self.assertEqual(self.chrome.clicks, 1)

    def test_crash_during_click_only_verifies(self):
        with self.store.connection() as db:
            db.execute("UPDATE events SET action_state='joining'")
        self.chrome.open = True
        self.service.process_job(self.now)
        self.assertEqual(self.event()["action_state"], "unverified")
        self.assertEqual(self.chrome.clicks, 0)

    def test_already_joined_session_does_not_click(self):
        self.chrome.joined = True
        self.service.process_job(self.now)
        self.assertEqual(self.event()["action_state"], "joined")
        self.assertEqual(self.chrome.clicks, 0)

    def test_browser_unavailable_is_reported(self):
        self.service.process_unavailable(self.now)
        self.assertEqual(self.event()["action_state"], "browser_unavailable")
        self.assertEqual(self.event()["notification"], "pending")
        self.service.process_unavailable(self.now + timedelta(minutes=11))
        self.assertEqual(self.event()["action_state"], "expired")

    def test_missing_course_url_needs_configuration(self):
        self.store.save_class({**self.course, "course_url": ""}, self.course["id"])
        self.service.process_job(self.now)
        self.assertEqual(self.event()["action_state"], "configuration_required")

    def test_catchup_inside_join_window_after_reminder_window(self):
        self.store.delete_class(self.course["id"])
        c = self.store.save_class({**self.course, "id": None})
        Scheduler(self.store, sender=lambda *args: None).tick(self.now + timedelta(minutes=8))
        self.assertEqual(len([e for e in self.store.events() if e['action_state'] != 'warning']), 2)
        new = next(e for e in self.store.events() if e["class_id"] == c["id"] and e["action_state"] != 'warning')
        self.assertEqual(new["action_state"], "queued")


class BrowserInputTests(unittest.TestCase):
    def test_course_link_validation(self):
        for value in ("https://student.iclicker.com/#/login", "http://student.iclicker.com/#/course/x/overview",
                      "https://student.iclicker.com.attacker.invalid/#/course/x/overview", "https://user:pass@student.iclicker.com/#/course/x/overview"):
            with self.assertRaises(ValueError):
                validate_course_url(value)

    def test_input_validation_and_no_arbitrary_key_execution(self):
        chrome = Chrome("unused")
        for data in ({"action": "click", "x": -1, "y": 10}, {"action": "key", "key": "execute"},
                     {"action": "text", "text": "a" * 2001}, {"action": "scroll", "delta": 9999}, {"action": "javascript"}):
            with self.assertRaises(ValueError):
                chrome.input(data)

    def test_old_database_migrates_and_settings_default_off(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "db.sqlite3"
            with sqlite3.connect(path) as db:
                db.execute("CREATE TABLE settings (id INTEGER PRIMARY KEY, payload TEXT NOT NULL)")
                db.execute("INSERT INTO settings VALUES (1, ?)", (json.dumps({"paused": False, "timezone": "America/New_York", "notifications_enabled": False}),))
                db.execute("CREATE TABLE events (id TEXT PRIMARY KEY,class_id TEXT,class_name TEXT NOT NULL,occurrence TEXT NOT NULL,created_at TEXT NOT NULL,message TEXT NOT NULL,notification TEXT NOT NULL,attempts INTEGER NOT NULL DEFAULT 0,retry_at TEXT,UNIQUE(class_id,occurrence))")
                db.execute("INSERT INTO events (id,class_name,occurrence,created_at,message,notification) VALUES ('legacy','BIO 101','2026-10-25','2026-10-25T13:00:00+00:00','Preserved history','disabled')")
            db.close()
            store = Store(path)
            self.assertFalse(store.settings()["automatic_join"])
            with store.connection() as db:
                self.assertIn("action_state", {r[1] for r in db.execute("PRAGMA table_info(events)")})
            self.assertEqual(store.events()[0]["message"], "Preserved history")
            self.assertEqual(store.events()[0]["action_state"], "dry_run")


if __name__ == "__main__":
    unittest.main()
