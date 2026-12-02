"""Persistence, timezone-aware schedules, and durable reminder delivery."""
import json
import secrets
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.error import HTTPError
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from .browser import validate_course_url, validate_location, join_deadline

UTC = timezone.utc
DEFAULT_SETTINGS = {"paused": False, "timezone": "America/New_York", "notifications_enabled": False, "automatic_join": False}


def now_utc():
    return datetime.now(UTC)


def validate_zone(value):
    try:
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError, TypeError):
        raise ValueError("Choose a valid IANA timezone, such as America/New_York.") from None
    return value


def bounded_int(value, low, high, label):
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ValueError(f"{label} must be an integer from {low} to {high}.")
    return value


def validate_class(raw):
    enabled = raw.get("enabled", True)
    if not isinstance(enabled, bool):
        raise ValueError("Enabled must be true or false.")
    name = str(raw.get("name", "")).strip()
    if not name or len(name) > 100:
        raise ValueError("Class name must contain 1–100 characters.")
    days = raw.get("days", [])
    if not isinstance(days, list) or not days:
        raise ValueError("Select at least one meeting day.")
    days = sorted(set(bounded_int(d, 0, 6, "Meeting day") for d in days))
    start_time = str(raw.get("time", ""))
    try:
        parsed = time.fromisoformat(start_time)
        if len(start_time) != 5 or parsed.tzinfo:
            raise ValueError()
        end_time = str(raw.get("end_time", ""))
        if len(end_time) != 5 or time.fromisoformat(end_time) <= parsed:
            raise ValueError()
        start = date.fromisoformat(raw["start_date"]) if raw.get("start_date") else None
        end = date.fromisoformat(raw["end_date"]) if raw.get("end_date") else None
    except (ValueError, KeyError, TypeError):
        raise ValueError("Supply HH:MM time and valid semester start/end dates.") from None
    if start and end and end < start:
        raise ValueError("Semester end must be on or after its start.")
    excluded = raw.get("skip_dates", [])
    if not isinstance(excluded, list) or len(excluded) > 100:
        raise ValueError("Supply up to 100 skipped dates.")
    try:
        excluded = sorted(set(date.fromisoformat(d).isoformat() for d in excluded))
    except (ValueError, TypeError):
        raise ValueError("Skipped dates must use YYYY-MM-DD.") from None
    link = str(raw.get("url", "https://student.iclicker.com/"))
    parts = urlsplit(link)
    if parts.scheme != "https" or not parts.hostname or not (parts.hostname == "iclicker.com" or parts.hostname.endswith(".iclicker.com")) or parts.username or parts.password or parts.port not in (None, 443):
        raise ValueError("Use an HTTPS link on iclicker.com.")
    course_url = str(raw.get("course_url", "")).strip()
    if course_url:
        validate_course_url(course_url)
    iclicker_name = str(raw.get("iclicker_name", name)).strip()
    if not iclicker_name or len(iclicker_name) > 100:
        raise ValueError("Exact iClicker course name must contain 1–100 characters.")
    randomize = raw.get("randomize_join", True)
    if not isinstance(randomize, bool):
        raise ValueError("Randomized joining must be true or false.")
    retry_until_end = raw.get("retry_until_end", True)
    if not isinstance(retry_until_end, bool):
        raise ValueError("Retry until class ends must be true or false.")
    early_min = bounded_int(raw.get("join_early_min", 1), 1, 30, "Minimum early minutes")
    early_max = bounded_int(raw.get("join_early_max", 3), 1, 30, "Maximum early minutes")
    if early_max < early_min:
        raise ValueError("Maximum early minutes must be at least the minimum.")
    return {"name": name, "retry_until_end": retry_until_end, "randomize_join": randomize, "join_early_min": early_min, "join_early_max": early_max,
            "location": validate_location(raw.get("location")), "course_url": course_url, "iclicker_name": iclicker_name, "days": days, "time": start_time, "end_time": end_time, "timezone": validate_zone(raw.get("timezone", "America/New_York")),
            "start_date": start.isoformat() if start else "", "end_date": end.isoformat() if end else "", "skip_dates": excluded, "enabled": enabled,
            "lead_minutes": bounded_int(raw.get("lead_minutes", 5), 0, 120, "Reminder lead time"),
            "grace_minutes": bounded_int(raw.get("grace_minutes", 10), 1, 60, "Late reminder window"), "url": link}


def validate_settings(raw):
    result = {k: raw.get(k, v) for k, v in DEFAULT_SETTINGS.items()}
    for key in ("paused", "notifications_enabled", "automatic_join"):
        if not isinstance(result[key], bool):
            raise ValueError(f"{key} must be true or false.")
    validate_zone(result["timezone"])
    return result


def occurrence(course, day):
    """Use the first occurrence of repeated DST times; skip nonexistent local times."""
    if (not course["enabled"] or day.weekday() not in course["days"] or
            (course["start_date"] and day.isoformat() < course["start_date"]) or
            (course["end_date"] and day.isoformat() > course["end_date"]) or day.isoformat() in course["skip_dates"]):
        return None
    naive = datetime.combine(day, time.fromisoformat(course["time"]))
    local = naive.replace(tzinfo=ZoneInfo(course["timezone"]), fold=0)
    instant = local.astimezone(UTC)
    if instant.astimezone(local.tzinfo).replace(tzinfo=None) != naive:
        return None
    return {"meeting": instant, "due": instant - timedelta(minutes=course["lead_minutes"]), "date": day.isoformat()}


def next_occurrence(course, now):
    if not course["enabled"]:
        return None
    day = now.astimezone(ZoneInfo(course["timezone"])).date() - timedelta(days=1)
    if course["start_date"]:
        day = max(day, date.fromisoformat(course["start_date"]))
    end = date.fromisoformat(course["end_date"]) if course["end_date"] else day + timedelta(days=730)
    # A weekly schedule needs at most 707 days to get past 100 excluded meetings.
    for offset in range(min((end - day).days + 1, 730)):
        item = occurrence(course, day + timedelta(days=offset))
        if item and item["due"] >= now:
            return {k: v.isoformat() if isinstance(v, datetime) else v for k, v in item.items()}
    return None


class Store:
    def __init__(self, path):
        self.path = str(path)
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS classes (id TEXT PRIMARY KEY, payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS settings (id INTEGER PRIMARY KEY CHECK(id=1), payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY);
                CREATE TABLE IF NOT EXISTS system_incidents (key TEXT PRIMARY KEY, active INTEGER NOT NULL, sequence INTEGER NOT NULL, last_event_id TEXT);
                CREATE TABLE IF NOT EXISTS job_checks (event_id TEXT NOT NULL, sequence INTEGER NOT NULL, checked_at TEXT NOT NULL,
                    state TEXT NOT NULL, detail TEXT NOT NULL, PRIMARY KEY(event_id,sequence));
                CREATE TABLE IF NOT EXISTS join_plans (class_id TEXT NOT NULL, occurrence TEXT NOT NULL,
                    meeting TEXT NOT NULL, join_at TEXT NOT NULL, PRIMARY KEY(class_id,occurrence,meeting));
                CREATE TABLE IF NOT EXISTS events (
                    id TEXT PRIMARY KEY, class_id TEXT, class_name TEXT NOT NULL, occurrence TEXT NOT NULL,
                    created_at TEXT NOT NULL, message TEXT NOT NULL, notification TEXT NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0, retry_at TEXT,
                    UNIQUE(class_id, occurrence));
            """)
            columns = {row[1] for row in db.execute("PRAGMA table_info(events)")}
            for name, declaration in (("action_state", "TEXT NOT NULL DEFAULT 'dry_run'"), ("action_retry_at", "TEXT"), ("action_deadline", "TEXT"), ("notification_created_at", "TEXT"), ("meeting_at", "TEXT"), ("join_at", "TEXT"),
                                      ("job_checks", "INTEGER NOT NULL DEFAULT 0"), ("job_clicks", "INTEGER NOT NULL DEFAULT 0"), ("job_last_check", "TEXT"),
                                      ("job_error_seen", "INTEGER NOT NULL DEFAULT 0"), ("discord_message_id", "TEXT"), ("edit_target", "TEXT"), ("test_report", "TEXT"), ("test_class_id", "TEXT"), ("keep_open_until", "TEXT"), ("immediate_check", "INTEGER NOT NULL DEFAULT 0")):
                if name not in columns:
                    db.execute(f"ALTER TABLE events ADD COLUMN {name} {declaration}")
            if not db.execute("SELECT 1 FROM system_incidents WHERE key='auth'").fetchone():
                previous=db.execute("SELECT id,action_state FROM events WHERE action_state IN ('auth_warning','auth_recovered') ORDER BY created_at DESC LIMIT 1").fetchone()
                if previous:
                    db.execute("INSERT INTO system_incidents (key,active,sequence,last_event_id) VALUES ('auth',?,0,?)",(int(previous['action_state']=='auth_warning'),previous['id']))
            incident_columns = {row[1] for row in db.execute('PRAGMA table_info(system_incidents)')}
            if 'warning_count' not in incident_columns:
                db.execute('ALTER TABLE system_incidents ADD COLUMN warning_count INTEGER NOT NULL DEFAULT 0')
                # Include warnings already queued by older versions in this incident.
                db.execute("""UPDATE system_incidents SET warning_count=MIN(3,(SELECT COUNT(*) FROM events
                    WHERE action_state='auth_warning' AND rowid>COALESCE((SELECT MAX(rowid) FROM events
                    WHERE action_state='auth_recovered'),0))) WHERE key='auth' AND active=1""")
            db.execute("UPDATE events SET notification='cancelled' WHERE notification='pending' AND (action_state='warning' OR (action_state='queued' AND class_id IS NOT NULL))")

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def settings(self):
        with self.connection() as db:
            row = db.execute("SELECT payload FROM settings WHERE id=1").fetchone()
        return {**DEFAULT_SETTINGS, **json.loads(row[0])} if row else dict(DEFAULT_SETTINGS)

    def save_settings(self, raw):
        value = validate_settings(raw)
        with self.connection() as db:
            db.execute("INSERT OR REPLACE INTO settings VALUES (1, ?)", (json.dumps(value),))
        return value

    def classes(self):
        with self.connection() as db:
            result = [dict(json.loads(r["payload"]), id=r["id"]) for r in db.execute("SELECT * FROM classes ORDER BY rowid")]
        for course in result:
            course.setdefault("course_url", "")
            course.setdefault("iclicker_name", course["name"])
            course.setdefault("randomize_join", True)
            course.setdefault("retry_until_end", True)
            course.setdefault("join_early_min", 1)
            course.setdefault("join_early_max", 3)
            course.setdefault("location", validate_location(None))
        return result

    def planned_join(self, course, item):
        if not course.get("randomize_join", True):
            return item["meeting"]
        meeting = item["meeting"].isoformat()
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT join_at FROM join_plans WHERE class_id=? AND occurrence=? AND meeting=?",
                             (course["id"], item["date"], meeting)).fetchone()
            if row:
                return datetime.fromisoformat(row[0])
            low, high = course.get("join_early_min", 1) * 60, course.get("join_early_max", 3) * 60
            chosen = item["meeting"] - timedelta(seconds=low + secrets.randbelow(high - low + 1))
            db.execute("INSERT OR IGNORE INTO join_plans VALUES (?,?,?,?)", (course["id"], item["date"], meeting, chosen.isoformat()))
            # Concurrent dashboard and scheduler requests share the winning persisted draw.
            return datetime.fromisoformat(db.execute("SELECT join_at FROM join_plans WHERE class_id=? AND occurrence=? AND meeting=?",
                                                     (course["id"], item["date"], meeting)).fetchone()[0])

    def save_class(self, raw, ident=None):
        value = validate_class(raw)
        ident = ident or uuid.uuid4().hex
        with self.connection() as db:
            if raw.get("id") and not db.execute("SELECT 1 FROM classes WHERE id=?", (ident,)).fetchone():
                raise ValueError("Class no longer exists. Refresh the dashboard.")
            db.execute("INSERT INTO classes VALUES (?, ?) ON CONFLICT(id) DO UPDATE SET payload=excluded.payload", (ident, json.dumps(value)))
        return dict(value, id=ident)

    def delete_class(self, ident):
        with self.connection() as db:
            db.execute("DELETE FROM classes WHERE id=?", (ident,))

    def recheck_class(self, ident, now):
        course=next((c for c in self.classes() if c['id']==ident),None)
        with self.connection() as db:
            if not course or not course['enabled']:
                db.execute("UPDATE events SET action_state='cancelled',notification='cancelled' WHERE class_id=? AND action_state IN ('queued','waiting','joining','unverified','manual_control','sign_in_required','browser_unavailable','configuration_required')",(ident,))
                return False
        item=occurrence(course,now.astimezone(ZoneInfo(course['timezone'])).date())
        if item and now<item['meeting']:
            with self.connection() as db:
                db.execute("UPDATE events SET action_state='queued',action_retry_at=CASE WHEN join_at>? THEN join_at ELSE ? END,job_last_check=NULL,notification='quiet',immediate_check=0 WHERE class_id=? AND occurrence=? AND action_state='cancelled'",
                           (now.isoformat(),now.isoformat(),ident,item['date']))
        settings=self.settings()
        if settings['paused'] or not settings['automatic_join']:
            return False
        if not item or not item['meeting']<=now<join_deadline({**course,'retry_until_end':True},item['meeting']):
            return False
        self.add_event(course,item['date'],now,settings,item['meeting'])
        with self.connection() as db:
            db.execute("UPDATE events SET action_state='queued',action_retry_at=?,job_last_check=NULL,action_deadline=?,notification='quiet',immediate_check=1 WHERE class_id=? AND occurrence=?",
                       (now.isoformat(),join_deadline({**course,'retry_until_end':True},item['meeting']).isoformat(),ident,item['date']))
        return True

    def events(self):
        with self.connection() as db:
            result = [dict(r) for r in db.execute("SELECT * FROM events ORDER BY created_at DESC LIMIT 100")]
            for event in result:
                event['test_steps'] = json.loads(event['test_report']) if event['test_report'] else []
                event['checks'] = [dict(r) for r in db.execute("SELECT checked_at,state,detail FROM job_checks WHERE event_id=? ORDER BY sequence DESC LIMIT 5", (event['id'],))]
            return result

    def report_auth(self, state, message, now):
        error = state != 'signed_in'
        with self.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            old = db.execute("SELECT * FROM system_incidents WHERE key='auth'").fetchone()
            if not error and (not old or not old['active']):
                return
            warning_count = old['warning_count'] if old and old['active'] else 0
            if error and warning_count >= 3:
                return
            sequence = old['sequence'] + 1 if old else 1
            key = f'auth-incident:{sequence}'
            ident = uuid.uuid5(uuid.NAMESPACE_URL, 'classcheck:' + key).hex
            notifications = self.settings()['notifications_enabled']
            db.execute("INSERT INTO events (id,class_name,occurrence,created_at,message,notification,retry_at,action_state,notification_created_at,edit_target) VALUES (?,?,?,?,?,?,?,?,?,?)",
                       (ident,'iClicker sign-in check',key,now.isoformat(),message,'pending' if notifications else 'disabled',now.isoformat(),
                        'auth_warning' if error else 'auth_recovered',now.isoformat(),old['last_event_id'] if old and old['active'] and not error else None))
            db.execute("INSERT OR REPLACE INTO system_incidents (key,active,sequence,last_event_id,warning_count) VALUES ('auth',?,?,?,?)",
                       (int(error),sequence,ident,warning_count + 1 if error else 0))

    def auth_incident_active(self):
        with self.connection() as db:
            row = db.execute("SELECT active FROM system_incidents WHERE key='auth'").fetchone()
            return bool(row and row[0])

    def sync_join_windows(self, now, courses):
        by_id = {c['id']:c for c in courses if c['enabled']}
        with self.connection() as db:
            rows = db.execute("SELECT * FROM events WHERE class_id IS NOT NULL AND action_deadline IS NOT NULL AND action_state NOT IN ('joined','cancelled')").fetchall()
            for event in rows:
                if event['immediate_check']:
                    continue
                course = by_id.get(event['class_id'])
                if not course or not event['meeting_at']:
                    continue
                deadline = join_deadline(course,datetime.fromisoformat(event['meeting_at']))
                if deadline < now:
                    if event['action_state']!='expired' and event['action_deadline']!=deadline.isoformat():
                        db.execute('UPDATE events SET action_deadline=? WHERE id=?',(deadline.isoformat(),event['id']))
                    continue
                revive = event['action_state']=='expired' and course['retry_until_end']
                db.execute("UPDATE events SET action_deadline=?,action_state=CASE WHEN ? THEN 'waiting' ELSE action_state END,action_retry_at=CASE WHEN ? THEN ? ELSE action_retry_at END WHERE id=?",
                           (deadline.isoformat(),revive,revive,now.isoformat(),event['id']))

    def add_system_event(self, key, name, message, now, state):
        """Stable primary key deduplicates events with a NULL class_id too."""
        ident = uuid.uuid5(uuid.NAMESPACE_URL, "classcheck:" + key).hex
        enabled = self.settings()["notifications_enabled"]
        with self.connection() as db:
            return db.execute("INSERT OR IGNORE INTO events (id,class_id,class_name,occurrence,created_at,message,notification,retry_at,action_state,notification_created_at) VALUES (?,NULL,?,?,?,?,?,?,?,?)",
                              (ident, name, key, now.isoformat(), message, "pending" if enabled else "disabled", now.isoformat(), state, now.isoformat())).rowcount

    def add_event(self, course, key, now, settings, meeting=None):
        automatic = settings.get("automatic_join", False) and course["id"] is not None
        state = "queued" if automatic else "dry_run"
        if course["id"] is None:
            message = "Discord notification test from Class Check-in."
        elif automatic:
            message = f"{course['name']}: automatic join queued using this class's early-join settings. No attendance credit has been verified."
        else:
            message = f"Dry run: {course['name']} is due. Automatic joining is off; complete attendance in iClicker."
        meeting = meeting or now
        join_at = self.planned_join(course, {"meeting": meeting, "date": key}) if automatic else meeting
        deadline = join_deadline(course, meeting) if automatic else meeting + timedelta(minutes=course.get("grace_minutes", 10))
        with self.connection() as db:
            return db.execute("INSERT OR IGNORE INTO events (id,class_id,class_name,occurrence,created_at,message,notification,retry_at,action_state,action_retry_at,action_deadline,meeting_at,join_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                              (uuid.uuid4().hex, course["id"], course["name"], key, now.isoformat(), message,
                               "pending" if settings["notifications_enabled"] and not automatic else "disabled", now.isoformat(), state, join_at.isoformat(), deadline.isoformat(), meeting.isoformat(), join_at.isoformat())).rowcount



class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def validate_webhook(url):
    parts = urlsplit(url)
    if (parts.scheme != "https" or parts.hostname not in {"discord.com", "discordapp.com"} or
            not parts.path.startswith("/api/webhooks/") or len(parts.path.split("/")) != 5 or
            not all(parts.path.split("/")[-2:]) or parts.username or parts.password or parts.port not in (None, 443) or parts.query or parts.fragment):
        raise ValueError("DISCORD_WEBHOOK_URL must be a Discord HTTPS webhook URL.")
    return url


def discord_request(url, message, method):
    payload = {"content": message, "allowed_mentions": {"parse": []}}
    request = Request(url, data=json.dumps(payload).encode(), headers={"Content-Type": "application/json", "User-Agent": "ClassCheckIn/0.5"}, method=method)
    with build_opener(NoRedirect()).open(request, timeout=8) as response:
        if response.status not in (200, 201):
            raise RuntimeError("Notification service rejected the request")
        message_id = json.loads(response.read(262144)).get('id','')
        if not isinstance(message_id,str) or not message_id.isdigit() or len(message_id)>32:
            raise RuntimeError('Notification service did not confirm a message ID')
        return message_id


def send_notification(settings, message, token=""):
    return discord_request(validate_webhook(token) + '?wait=true', message, 'POST')


def edit_notification(settings, message, token, message_id):
    if not isinstance(message_id,str) or not message_id.isdigit() or len(message_id)>32:
        raise ValueError('Invalid Discord message ID')
    return discord_request(validate_webhook(token) + '/messages/' + message_id, message, 'PATCH')


class Scheduler:
    def __init__(self, store, sender=send_notification, token="", editor=edit_notification):
        self.store, self.sender, self.token = store, sender, token
        self.last_tick = None
        self.error = None
        self.editor = editor

    def tick(self, now=None):
        now = now or now_utc()
        settings = self.store.settings()
        self.last_tick = now.isoformat()
        courses = self.store.classes()
        if not settings['paused']:
            self.store.sync_join_windows(now,courses)
        for course in courses if not settings["paused"] else []:
            day = now.astimezone(ZoneInfo(course["timezone"])).date()
            # Lead times may cross midnight; inspect tomorrow as well.
            for candidate in (day - timedelta(days=1), day, day + timedelta(days=1)):
                item = occurrence(course, candidate)
                if item:
                    cutoff = join_deadline(course,item['meeting']) if settings["automatic_join"] else item["due"] + timedelta(minutes=course['grace_minutes'])
                    first_due = min(item["due"], item["meeting"] - timedelta(minutes=course.get("join_early_max", 3))) if settings["automatic_join"] and course.get("randomize_join", True) else item["due"]
                    if first_due <= now <= cutoff:
                        self.store.add_event(course, item["date"], now, settings, item["meeting"])
        if not settings["notifications_enabled"]:
            return
        enabled = {c["id"] for c in courses if c["enabled"]}
        with self.store.connection() as db:
            system_only = " AND class_id IS NULL" if settings["paused"] else ""
            pending = db.execute("SELECT * FROM events WHERE notification='pending' AND retry_at<=?" + system_only + " ORDER BY created_at LIMIT 10", (now.isoformat(),)).fetchall()
        for event in pending:
            if settings["paused"] and event["class_id"] is not None:
                continue
            if event["class_id"] is not None and event["class_id"] not in enabled:
                with self.store.connection() as db:
                    db.execute("UPDATE events SET notification='cancelled' WHERE id=?", (event["id"],))
                continue
            # No stale reminder bursts after a long outage.
            stale = now - datetime.fromisoformat(event["notification_created_at"] or event["created_at"]) > timedelta(minutes=60)
            attempts = event["attempts"] + (0 if stale else 1)
            state = "expired" if stale else "sent"
            discord_id = event['discord_message_id']
            if not stale:
                try:
                    target = discord_id if event['action_state']=='joined' else None
                    if event['edit_target']:
                        with self.store.connection() as db:
                            old = db.execute('SELECT discord_message_id FROM events WHERE id=?',(event['edit_target'],)).fetchone()
                            target = old[0] if old else None
                    edited = False
                    if target:
                        try:
                            discord_id = self.editor(settings,event['message'],self.token,target) or target
                            edited = True
                        except HTTPError as exc:
                            if exc.code != 404:
                                raise
                    if not edited or event['action_state']=='auth_recovered':
                        discord_id = self.sender(settings, event["message"], self.token) or discord_id
                except Exception:
                    # Never store response bodies, tokens, or URLs in the activity log.
                    state = "failed" if attempts >= 3 else "pending"
            with self.store.connection() as db:
                db.execute("UPDATE events SET notification=?, attempts=?, retry_at=?, discord_message_id=? WHERE id=? AND message=?",
                           (state, attempts, (now + timedelta(seconds=30 * max(attempts, 1))).isoformat(), discord_id, event["id"], event["message"]))
