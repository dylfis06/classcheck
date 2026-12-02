import base64
import json
import tempfile
import threading
import unittest
from datetime import date, datetime, timedelta, timezone
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from app.core import (Scheduler, Store, next_occurrence, occurrence, send_notification,
                      validate_class, validate_settings, validate_webhook)
from app.server import make_handler

UTC = timezone.utc


def course(**changes):
    return {"name": "BIO 101", "randomize_join": False, "retry_until_end": False, "days": [0, 2, 4], "time": "09:00", "end_time": "09:50", "timezone": "America/New_York",
            "start_date": "2026-01-01", "end_date": "2026-12-31", "enabled": True, "lead_minutes": 5,
            "grace_minutes": 10, "skip_dates": [], "url": "https://student.iclicker.com/#/login", **changes}


class ScheduleTests(unittest.TestCase):
    def test_eastern_daylight_saving(self):
        c = validate_class(course())
        self.assertEqual(occurrence(c, date(2026, 10, 26))["meeting"].hour, 13)
        self.assertEqual(occurrence(c, date(2026, 11, 2))["meeting"].hour, 14)

    def test_holidays_and_weekdays(self):
        c = validate_class(course(skip_dates=["2026-10-26"]))
        self.assertIsNone(occurrence(c, date(2026, 10, 26)))
        self.assertIsNone(occurrence(c, date(2026, 10, 27)))
        self.assertIsNone(occurrence(c, date(2027, 1, 1)))

    def test_nonexistent_dst_time_skipped(self):
        c = validate_class(course(days=[6], time="02:30", end_time="03:30"))
        self.assertIsNone(occurrence(c, date(2026, 3, 8)))

    def test_repeated_dst_time_first_occurrence(self):
        c = validate_class(course(days=[6], time="01:30", end_time="02:30"))
        self.assertEqual(occurrence(c, date(2026, 11, 1))["meeting"], datetime(2026, 11, 1, 5, 30, tzinfo=UTC))

    def test_next_occurrence_and_disabled_draft(self):
        c = validate_class(course())
        next_run = next_occurrence(c, datetime(2026, 10, 26, 13, tzinfo=UTC))
        self.assertEqual(next_run["date"], "2026-10-28")
        self.assertIsNone(next_occurrence(validate_class(course(enabled=False, start_date="", end_date="")), datetime.now(UTC)))

    def test_bad_inputs(self):
        for change in ({"days": []}, {"days": [True]}, {"time": "25:00"}, {"end_time": "08:00"}, {"lead_minutes": -1},
                       {"timezone": "no/such/zone"}, {"url": "https://iclicker.com.attacker.invalid/"},
                       {"start_date": "invalid"}, {"start_date": "2026-12-01", "end_date": "2026-01-01"}, {"enabled": "yes"}, {"skip_dates": ["bad"]}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate_class(course(**change))

    def test_optional_date_limits(self):
        now = datetime(2026, 10, 26, 12, tzinfo=UTC)
        unlimited = validate_class(course(start_date="", end_date=""))
        self.assertIsNotNone(occurrence(unlimited, date(2030, 1, 7)))
        self.assertEqual(next_occurrence(unlimited, now)["date"], "2026-10-26")
        start_only = validate_class(course(start_date="2026-11-02", end_date=""))
        self.assertIsNone(occurrence(start_only, date(2026, 10, 26)))
        self.assertEqual(next_occurrence(start_only, now)["date"], "2026-11-02")
        end_only = validate_class(course(start_date="", end_date="2026-10-26"))
        self.assertIsNone(occurrence(end_only, date(2026, 10, 28)))
        self.assertIsNone(next_occurrence(end_only, now + timedelta(days=1)))

    def test_webhook_validation(self):
        self.assertEqual(validate_webhook("https://discord.com/api/webhooks/123/secret"), "https://discord.com/api/webhooks/123/secret")
        for value in ("http://discord.com/api/webhooks/123/secret", "https://example.com/api/webhooks/123/secret",
                      "https://discord.com.evil.invalid/api/webhooks/123/secret", "https://discord.com/api/webhooks/123/",
                      "https://user@discord.com/api/webhooks/123/secret"):
            with self.assertRaises(ValueError):
                validate_webhook(value)

    def test_settings_validation(self):
        with self.assertRaises(ValueError):
            validate_settings({"paused": "false"})


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "db.sqlite3"
        self.store = Store(self.path)
        self.c = self.store.save_class(course())
        self.now = datetime(2026, 10, 26, 12, 55, tzinfo=UTC)
        self.messages = []
        self.scheduler = Scheduler(self.store, sender=lambda *args: self.messages.append(args), token="fake")

    def notifications(self):
        self.store.save_settings({"notifications_enabled": True})

    def test_persisted_deduplication(self):
        self.notifications()
        self.scheduler.tick(self.now)
        Scheduler(Store(self.path), sender=lambda *args: self.messages.append(args)).tick(self.now + timedelta(seconds=5))
        self.assertEqual(len(self.store.events()), 1)
        self.assertEqual(len(self.messages), 1)
        self.assertEqual(self.store.events()[0]["notification"], "sent")

    def test_enabled_schedule_without_dates_survives_restart(self):
        self.store.save_class({**self.c, "start_date": "", "end_date": ""}, self.c["id"])
        Scheduler(Store(self.path)).tick(self.now)
        self.assertEqual(len(self.store.events()), 1)

    def test_no_early_or_stale_runs(self):
        self.scheduler.tick(self.now - timedelta(seconds=1))
        self.scheduler.tick(self.now + timedelta(minutes=11))
        self.assertEqual(self.store.events(), [])

    def test_pause_and_disabled_class(self):
        self.store.save_settings({"paused": True})
        self.scheduler.tick(self.now)
        self.assertEqual(self.store.events(), [])
        self.store.save_settings({"paused": False})
        self.store.save_class({**self.c, "enabled": False}, self.c["id"])
        self.scheduler.tick(self.now)
        self.assertEqual(self.store.events(), [])

    def test_retries_bounded_and_secret_not_logged(self):
        self.notifications()
        def failure(*args):
            raise RuntimeError("secret webhook token")
        scheduler = Scheduler(self.store, sender=failure)
        for seconds in (0, 5, 30, 60, 90, 120, 180):
            scheduler.tick(self.now + timedelta(seconds=seconds))
        event = self.store.events()[0]
        self.assertEqual(event["attempts"], 3)
        self.assertEqual(event["notification"], "failed")
        self.assertNotIn("secret", json.dumps(event))

    def test_disabling_cancels_retry(self):
        self.notifications()
        scheduler = Scheduler(self.store, sender=lambda *args: (_ for _ in ()).throw(RuntimeError()))
        scheduler.tick(self.now)
        self.store.save_class({**self.c, "enabled": False}, self.c["id"])
        scheduler.tick(self.now + timedelta(seconds=30))
        self.assertEqual(self.store.events()[0]["notification"], "cancelled")

    def test_notification_expiry(self):
        self.notifications()
        self.store.add_event(self.c, "2026-10-26", self.now, self.store.settings())
        self.scheduler.tick(self.now + timedelta(hours=2))
        self.assertEqual(self.store.events()[0]["notification"], "expired")
        self.assertEqual(self.messages, [])

    def test_midnight_lead_time(self):
        self.store.save_class({**self.c, "time": "00:05", "end_time": "01:00", "lead_minutes": 10}, self.c["id"])
        self.scheduler.tick(datetime(2026, 10, 26, 3, 55, tzinfo=UTC))
        self.assertEqual(self.store.events()[0]["occurrence"], "2026-10-26")

    def test_discord_payload_disables_mentions(self):
        with patch("app.core.build_opener") as opener:
            opener.return_value.open.return_value.__enter__.return_value.status = 200
            opener.return_value.open.return_value.__enter__.return_value.read.return_value = b'{"id":"123456"}'
            send_notification({}, "BIO 101 @everyone", "https://discord.com/api/webhooks/123/secret")
            request = opener.return_value.open.call_args.args[0]
            payload = json.loads(request.data)
            self.assertEqual(payload["allowed_mentions"], {"parse": []})


class HttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.store = Store(Path(cls.temp.name) / "db.sqlite3")
        cls.scheduler = Scheduler(cls.store)
        cls.scheduler.tick()
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(cls.store, cls.scheduler, "test-password-123"))
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.url = f"http://127.0.0.1:{cls.httpd.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join()
        cls.temp.cleanup()

    def request(self, path, payload=None, auth=True, **headers):
        if auth:
            login = Request(self.url+'/api/login', data=json.dumps({'username':'admin','password':'test-password-123'}).encode(), headers={'Content-Type':'application/json','X-App-Request':'1'})
            if not hasattr(type(self),'cookie'):
                with urlopen(login,timeout=3) as response:
                    type(self).cookie = response.headers['Set-Cookie'].split(';')[0]
            headers['Cookie'] = type(self).cookie
        if payload is not None:
            headers.update({"Content-Type": "application/json", "X-App-Request": "1"})
        return urlopen(Request(self.url + path, data=json.dumps(payload).encode() if payload is not None else None, headers=headers), timeout=3)

    def test_health_public_dashboard_private(self):
        with self.request("/healthz", auth=False) as r:
            self.assertEqual(r.status, 200)
        with self.assertRaises(HTTPError) as ctx:
            self.request("/api/state", auth=False)
        self.assertEqual(ctx.exception.code, 401)

    def test_state_create_update_delete(self):
        with self.request("/api/classes/save", course()) as response:
            c = json.load(response)
        with self.request("/api/classes/save", {**c, "enabled": False}) as response:
            self.assertFalse(json.load(response)["enabled"])
        with self.request("/api/state") as response:
            self.assertEqual(json.load(response)["integration"], "dry_run")
        with self.request("/api/classes/delete", {"id": c["id"]}) as response:
            self.assertTrue(json.load(response)["ok"])

    def test_cross_origin_writes_blocked(self):
        with self.assertRaises(HTTPError) as ctx:
            self.request("/api/settings", {}, Origin="https://attacker.invalid")
        self.assertEqual(ctx.exception.code, 403)

    def test_validation_errors_not_server_errors(self):
        with self.assertRaises(HTTPError) as ctx:
            self.request("/api/classes/save", {"name": "Incomplete"})
        self.assertEqual(ctx.exception.code, 400)

    def test_static_content_and_traversal(self):
        with self.request("/") as response:
            self.assertIn(b"Class Check-in", response.read())
            self.assertIn("frame-ancestors 'none'", response.headers["Content-Security-Policy"])
        with self.assertRaises(HTTPError) as ctx:
            self.request("/../.env")
        self.assertEqual(ctx.exception.code, 404)


if __name__ == "__main__":
    unittest.main()
