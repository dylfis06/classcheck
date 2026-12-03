"""Persistent Chromium, an owner-controlled login view, and bounded join jobs.

ChromeDriver and Chromium come from the same Debian repository. The small client
uses the W3C WebDriver protocol; no downloaded drivers or school passwords.
"""
import base64
import http.client
import json
import logging
import math
import os
import queue
import re
import shutil
import signal
import socket
import subprocess
import threading
import time
import uuid
from contextlib import contextmanager
from concurrent.futures import Future, TimeoutError as FutureTimeout
from datetime import datetime, timedelta, timezone, time as daytime
from zoneinfo import ZoneInfo
from pathlib import Path
from urllib.parse import urlsplit

LOGIN = "https://student.iclicker.com/#/login"
COURSES = "https://student.iclicker.com/#/courses"
ELEMENT = "element-6066-11e4-a52e-4f735466cecf"
ACTIVE_JOB_STATES = "'queued','waiting','sign_in_required','joining','browser_unavailable','unverified','configuration_required','manual_control'"
LOG = logging.getLogger("classcheck.browser")
CONTROL_SCRIPT = """
  const visible=e=>!!(e && e.getClientRects().length && getComputedStyle(e).visibility!=='hidden');
  const enabled=e=>!e.disabled && e.getAttribute('aria-disabled')!=='true';
  const label=e=>(e.innerText || e.getAttribute('aria-label') || '').replace(/\\s+/g,' ').trim();
  const joins=[...document.querySelectorAll('button,a,[role=button]')].filter(e=>visible(e) &&
    (e.id==='btnJoin' || /^join(?: class| session)?$/i.test(label(e))));
  const ready=joins.filter(enabled);
  const leaves=[...document.querySelectorAll('button,a,[role=button]')].filter(e=>visible(e) && enabled(e) &&
    /^(leave|leave class|leave session|exit session)$/i.test(label(e)));
"""
# Actions the dashboard may request. class_changed is internal (request_recheck) and never accepted from users.
USER_ACTIONS = frozenset({'take_control', 'release', 'login', 'courses', 'run_test', 'manual_join', 'check_location',
                          'retry_warnings', 'click', 'text', 'key', 'select_all', 'scroll'})
KEYS = {"Enter": "\ue007", "Tab": "\ue004", "Backspace": "\ue003", "Escape": "\ue00c",
        "ArrowLeft": "\ue012", "ArrowUp": "\ue013", "ArrowRight": "\ue014", "ArrowDown": "\ue015", "Delete": "\ue017"}

# Close the banner rather than accepting cookies or changing consent settings.
# Runs in every document (including SSO) and before browser interactions.
COOKIE_DISMISS_SCRIPT = r"""
return (() => {
  if (window.__classcheckDismissCookies) return window.__classcheckDismissCookies();
  const visible=e=>!!(e && e.getClientRects().length && getComputedStyle(e).visibility!=='hidden');
  const closeLabel=e=>(e.getAttribute('aria-label') || e.getAttribute('title') || e.textContent || '').trim();
  const dismiss=()=>{
    const panels=[...document.querySelectorAll('#onetrust-banner-sdk,#onetrust-pc-sdk,[id*="cookie" i][role="dialog"],'+
      '[class*="cookie-banner" i],[id*="cookie-banner" i],[class*="cookie-consent" i],[id*="cookie-consent" i],'+
      '[role="dialog"],dialog[open],.modal.show,.modal.in')];
    let closed=0;
    for(const panel of panels){
      if(!visible(panel) || panel.querySelector('input[type=password],input[autocomplete="one-time-code"]')) continue;
      const heading=panel.querySelector('h1,h2,h3,[role=heading]');
      const labelled=document.getElementById(panel.getAttribute('aria-labelledby') || '');
      const known=/^(onetrust-banner-sdk|onetrust-pc-sdk)$/.test(panel.id) || /cookie/i.test(panel.id+' '+panel.className);
      const title=panel.getAttribute('aria-label') || labelled?.textContent || heading?.textContent || '';
      if(!known && !/cookies?|cookie consent/i.test(title)) continue;
      const buttons=[...panel.querySelectorAll('button,[role=button],a')];
      const close=buttons.find(e=>visible(e) && !e.disabled && e.getAttribute('aria-disabled')!=='true' &&
        (e.matches('.onetrust-close-btn-handler,.ot-close-icon,[data-action="close"]') ||
         /^(?:[×✕✖x]|close|dismiss|close (?:cookie|cookies|banner|dialog|notice)(?: banner| notice| dialog)?|dismiss (?:cookie|cookies|banner|dialog|notice))$/i.test(closeLabel(e))));
      if(close){close.click();closed++;}
    }
    return closed;
  };
  window.__classcheckDismissCookies=dismiss;
  let pending=false;
  new MutationObserver(()=>{
    if(pending) return;
    pending=true;setTimeout(()=>{pending=false;dismiss();},50);
  }).observe(document,{childList:true,subtree:true,attributes:true,attributeFilter:['class','style','hidden','aria-hidden']});
  return dismiss();
})();
"""


class BrowserError(Exception):
    """A sanitized error safe to show on the dashboard."""


class BrowserActionError(BrowserError):
    """A transient page/action error; do not discard the authenticated browser."""


def validate_location(raw):
    if raw is None:
        raw = {}
    if not isinstance(raw, dict) or not isinstance(raw.get("enabled", False), bool):
        raise ValueError("Supply valid location settings.")
    result = {"enabled": raw.get("enabled", False), "label": str(raw.get("label", "")).strip()[:200]}
    for key, low, high, default in (("latitude", -90, 90, None), ("longitude", -180, 180, None), ("accuracy_m", 1, 1000, 20)):
        value = raw.get(key, default)
        if value is None and key != "accuracy_m" and not result["enabled"]:
            result[key] = None
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not low <= value <= high:
            raise ValueError(f"{key} must be a number from {low} to {high}.")
        result[key] = float(value)
    return result


def validate_course_url(value):
    parts = urlsplit(value)
    if (parts.scheme != "https" or parts.netloc != "student.iclicker.com" or parts.path not in ("", "/") or
            parts.query or not re.fullmatch(r"/course/[a-zA-Z0-9-]+/overview", parts.fragment)):
        raise ValueError("Use the exact iClicker course overview URL: https://student.iclicker.com/#/course/COURSE-ID/overview")
    return value


def course_identity(snapshot, course):
    """A heading alone cannot prove we are in the intended course."""
    target = urlsplit(validate_course_url(course["course_url"]))
    actual = urlsplit(snapshot.get("url", ""))
    prefix = target.fragment.rsplit("/", 1)[0] + "/"
    return (actual.scheme == "https" and actual.netloc == target.netloc and actual.fragment.startswith(prefix)
            and any(" ".join(h.split()).casefold() == " ".join(course["iclicker_name"].split()).casefold()
                    for h in snapshot.get('headings',[snapshot.get('heading','')])))


def joined_course(snapshot, course):
    # A successful session may replace the course heading with a poll/session title.
    target = urlsplit(validate_course_url(course["course_url"]))
    actual = urlsplit(snapshot.get("url", ""))
    prefix = target.fragment.rsplit("/", 1)[0] + "/"
    course_id = target.fragment.split('/')[2]
    path_matches = actual.fragment.startswith(prefix) or actual.fragment == '/class/' + course_id or actual.fragment.startswith('/class/' + course_id + '/')
    return (actual.scheme == "https" and actual.netloc == target.netloc and path_matches
            and not snapshot.get("login") and bool(snapshot.get("checkedIn")))


def active_class_page(snapshot, course):
    target = urlsplit(validate_course_url(course['course_url']))
    actual = urlsplit(snapshot.get('url',''))
    path = '/class/' + target.fragment.split('/')[2]
    return (actual.scheme=='https' and actual.netloc==target.netloc and (actual.fragment==path or actual.fragment.startswith(path+'/')))


def join_deadline(course, meeting):
    if not course.get("retry_until_end", True):
        return meeting + timedelta(minutes=course.get("grace_minutes", 10))
    local = meeting.astimezone(ZoneInfo(course["timezone"]))
    return datetime.combine(local.date(), daytime.fromisoformat(course["end_time"]), tzinfo=local.tzinfo).astimezone(timezone.utc)


def authentication_state(snapshot):
    url = urlsplit(snapshot.get("url", ""))
    if snapshot.get("login"):
        return "sign_in_required"
    if url.scheme == "https" and url.netloc == "student.iclicker.com":
        heading = snapshot.get("heading", "").strip()
        if url.fragment.startswith('/class/') and snapshot.get('checkedIn'):
            return 'signed_in'
        if (url.fragment == "/courses" and heading == "Courses") or ((url.fragment.startswith("/course/") or url.fragment.startswith('/class/')) and heading):
            return "signed_in"
        if url.fragment.startswith("/login"):
            return "sign_in_required"
        # An iClicker SPA route with no rendered heading is still loading.
        # Do not fall through to the external campus-login classification.
        return "unavailable"
    if url.scheme == "https" and url.netloc:
        return "sign_in_required"
    return "unavailable"


def next_join_check(event, now):
    """One early check, the start check, +5 minutes, then quiet minute retries."""
    meeting = datetime.fromisoformat(event['meeting_at']) if event['meeting_at'] else now
    if now < meeting:
        due = meeting
    elif now < meeting + timedelta(minutes=5):
        due = meeting + timedelta(minutes=5)
    else:
        due = now + timedelta(minutes=1)
    return min(due,datetime.fromisoformat(event['action_deadline']) + timedelta(seconds=1)) if event['action_deadline'] else due


class Chrome:
    def __init__(self, profile):
        self.profile = Path(profile).resolve()
        self.process = None
        self.session = None
        self.port = None
        self.location_key = object()
        self.location_raw = None
        self.last_dialog = ''
        self.iclicker_context = False
        self.cookie_guard_enabled = False

    def request(self, method, path, data=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        try:
            connection.request(method, path, body=json.dumps(data) if data is not None else None,
                               headers={"Content-Type": "application/json"})
            response = connection.getresponse()
            result = json.loads(response.read())
            value = result.get("value")
            if response.status >= 400 or isinstance(value, dict) and value.get("error"):
                # ChromeDriver errors can contain school URLs, field values, and tokens.
                error = value.get("error") if isinstance(value, dict) else ""
                if error == 'unexpected alert open' and self.iclicker_context:
                    detail = value.get('data', {}).get('text', '')
                    self.last_dialog = ' '.join(str(detail).split())[:250]
                    raise BrowserActionError('iClicker dialog: ' + (self.last_dialog or 'A browser dialog interrupted the action.'))
                error_type = BrowserError if error == "invalid session id" else BrowserActionError
                raise error_type("Browser action failed. Check the live browser and try again.")
            return value
        except (OSError, ValueError, http.client.HTTPException):
            raise BrowserError("The browser is not responding. It will be restarted automatically.") from None
        finally:
            connection.close()

    def command(self, method, path, data=None):
        guard = self.cookie_guard_enabled and ((method=='POST' and path not in ('/timeouts','/goog/cdp/execute')) or path=='/screenshot')
        if guard:
            self.dismiss_cookie_popup()
        result = self.request(method, f"/session/{self.session}{path}", data)
        if self.cookie_guard_enabled and method=='POST' and path in ('/url','/back','/forward','/refresh','/window'):
            self.dismiss_cookie_popup()
        if method == 'POST' and (path in ('/url', '/back', '/forward', '/refresh', '/actions') or path.endswith('/click')):
            callback = getattr(self, 'on_activity', None)
            if callback:
                callback()
        return result

    def dismiss_cookie_popup(self):
        # Bypass command() to avoid recursion and avoid renewing manual control
        # or idle timers just because a cookie banner appeared.
        try:
            return self.request('POST',f'/session/{self.session}/execute/sync',{'script':COOKIE_DISMISS_SCRIPT,'args':[]})
        except BrowserActionError:
            # Navigation may temporarily destroy the execution context. The
            # document observer and next command try again once it is ready.
            return 0

    def start(self):
        binary = shutil.which("chromium") or shutil.which("chromium-browser")
        driver = shutil.which("chromedriver")
        if not binary or not driver:
            raise BrowserError("Chromium is not installed here. The Docker image includes Chromium and ChromeDriver.")
        self.profile.mkdir(parents=True, exist_ok=True)
        if os.name == "posix":
            self.profile.chmod(0o700)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port = sock.getsockname()[1]
        self.process = subprocess.Popen([driver, f"--port={self.port}", "--allowed-ips=127.0.0.1", "--log-level=OFF"],
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=os.name == "posix")
        for _ in range(40):
            try:
                if self.request("GET", "/status").get("ready"):
                    break
            except BrowserError:
                time.sleep(0.1)
        else:
            raise BrowserError("ChromeDriver could not start.")
        args = ["--headless=new", f"--user-data-dir={self.profile}", "--window-size=1100,850",
                "--no-first-run", "--no-default-browser-check", "--disable-dev-shm-usage", "--restore-last-session"]
        if os.environ.get("CHROMIUM_NO_SANDBOX") == "1":
            args.append("--no-sandbox")
        result = self.request("POST", "/session", {"capabilities": {"alwaysMatch": {
            "browserName": "chrome", "pageLoadStrategy": "eager", "unhandledPromptBehavior": "dismiss and notify", "goog:chromeOptions": {"binary": binary, "args": args,
                "prefs": {"credentials_enable_service": False, "profile.password_manager_enabled": False}}}}})
        self.session = result["sessionId"]
        self.command("POST", "/timeouts", {"pageLoad": 15000, "script": 10000, "implicit": 0})
        self.command('POST','/goog/cdp/execute',{'cmd':'Page.addScriptToEvaluateOnNewDocument',
                     'params':{'source':'(function(){'+COOKIE_DISMISS_SCRIPT+'})();'}})
        self.cookie_guard_enabled = True
        self.dismiss_cookie_popup()
        if not self.select_existing_iclicker_page():
            self.navigate(COURSES)
        self.single_tab()
        same_tab_script="""
          if(location.origin==='https://student.iclicker.com') {
            window.open=(url)=>{if(url) location.assign(new URL(url,location.href).href);return window;};
            document.addEventListener('click',event=>{const a=event.target.closest?.('a[target]');if(a && a.target==='_blank') a.target='_self';},true);
          }
        """
        self.command('POST','/goog/cdp/execute',{'cmd':'Page.addScriptToEvaluateOnNewDocument','params':{'source':same_tab_script}})
        self.script(same_tab_script)

    def single_tab(self, newest=False):
        handles=self.command('GET','/window/handles')
        current=self.command('GET','/window')
        added=[handle for handle in handles if handle!=getattr(self,'_kept_handle',current)]
        # WebDriver does not guarantee handle ordering. Follow the added tab,
        # not the last entry in the list, when a site opens a destination.
        keep=added[0] if newest and added else current
        for handle in handles:
            if handle!=keep:
                self.command('POST','/window',{'handle':handle})
                self.command('DELETE','/window')
        self.command('POST','/window',{'handle':keep})
        if getattr(self, '_kept_handle', keep) != keep and self.location_raw is not None:
            self.set_location(self.location_raw, force=True)
        self._kept_handle=keep

    def publish_frame(self):
        callback=getattr(self,'on_frame',None)
        if callback:
            callback()

    def script(self, source, *args):
        return self.command("POST", "/execute/sync", {"script": source, "args": list(args)})

    def navigate(self, url):
        self.command("POST", "/url", {"url": url})
        self.publish_frame()

    def refresh(self):
        self.command("POST", "/refresh", {})

    def select_existing_iclicker_page(self):
        """Prefer a restored class tab; never navigate a recognized app page."""
        original = self.command('GET','/window')
        chosen, best = original, 0
        for handle in self.command('GET','/window/handles'):
            try:
                self.command('POST','/window',{'handle':handle})
                snapshot=self.snapshot(False)
                url=urlsplit(snapshot.get('url',''))
                if url.scheme!='https' or url.netloc!='student.iclicker.com':
                    continue
                score = (40 if snapshot.get('checkedIn') else 30) if url.fragment.startswith('/class/') else 20 if url.fragment.startswith('/course/') else 10 if url.fragment=='/courses' else 0
                if score>best:
                    chosen,best=handle,score
            except BrowserActionError:
                continue
        self.command('POST','/window',{'handle':chosen})
        return best>0

    def snapshot(self, include_join=True):
        # Observe rendered controls only; do not return cookies, storage or grades.
        controls = CONTROL_SCRIPT if include_join else "const joins=[],ready=[];const visible=e=>!!(e&&e.getClientRects().length&&getComputedStyle(e).visibility!=='hidden');const leaves=[...document.querySelectorAll('button,a,[role=button]')].filter(e=>visible(e)&&!e.disabled&&/^(leave|leave class|leave session|exit session)$/i.test((e.innerText||e.getAttribute('aria-label')||'').trim()));"
        result = self.script(controls + r"""
          const checkedIn=[...document.querySelectorAll('h2')].some(e=>visible(e) && /^you['’]re checked in!?$/i.test(e.innerText.trim()));
          const sessionEnded=[...document.querySelectorAll('h1,h2,h3,p,[role=alert],.class-status,.session-status')].filter(visible).some(e=>/^(?:your instructor (?:has )?(?:ended|stopped) (?:the )?class|(?:the |this |your )?(?:class|session) (?:has )?(?:ended|finished|is over)|your instructor (?:has )?not started (?:the )?class|no active (?:class|session)(?: is running)?)[.!]?(?:\s+(?:return|go back|view|thank you)\b.*)?$/i.test(e.innerText.replace(/\s+/g,' ').trim()));
          return {url:location.href, heading:document.querySelector('h1')?.innerText || '',
            headings:[...document.querySelectorAll('h1,h2,h3,h4,[role=heading],.course-name,.course-title,[class*="course-name"],[class*="course-title"],ion-title,ion-nav-title,.toolbar-title,header,nav')].filter(visible).map(e=>e.innerText.trim()),
            login:[...document.querySelectorAll('#federationList, #sign-in-button, input[type=password]')].some(visible),
            joinVisible:joins.length>0, joinEnabled:ready.length===1, joinCandidates:ready.length,
            checkedIn:checkedIn, sessionEnded:sessionEnded, joined:checkedIn || leaves.length>0, width:innerWidth, height:innerHeight};
        """, include_join)
        self.iclicker_context = urlsplit(result.get('url', '')).netloc == 'student.iclicker.com'
        return result

    def set_location(self, raw=None, force=False):
        location = validate_location(raw)
        key = (location["latitude"], location["longitude"], location["accuracy_m"]) if location["enabled"] else None
        self.location_raw = location
        if key == self.location_key and not force:
            return
        def cdp(cmd, params):
            return self.command("POST", "/goog/cdp/execute", {"cmd": cmd, "params": params})
        if location["enabled"]:
            cdp("Browser.setPermission", {"permission": {"name": "geolocation"}, "setting": "granted", "origin": "https://student.iclicker.com"})
            cdp("Emulation.setGeolocationOverride", {"latitude": location["latitude"], "longitude": location["longitude"], "accuracy": location["accuracy_m"]})
        else:
            cdp("Emulation.clearGeolocationOverride", {})
            cdp("Browser.setPermission", {"permission": {"name": "geolocation"}, "setting": "prompt", "origin": "https://student.iclicker.com"})
        self.location_key = key

    def start_login(self):
        """Return True if already signed in; otherwise begin the campus SSO flow."""
        # This guard also covers the explicit dashboard sign-in button.
        for attempt in range(10):
            if authentication_state(self.snapshot(False))=='signed_in':
                return True
            if attempt==0:
                self.select_existing_iclicker_page()
            time.sleep(0.2)
        if authentication_state(self.snapshot(False))=='signed_in':
            return True
        self.set_location(None)
        self.navigate(LOGIN)
        school = os.environ.get("ICLICKER_SCHOOL", "").strip()
        if not school:
            return False
        # The institution selector and button were verified against the real page.
        for _ in range(30):
            ready = self.script("""
              const select=document.querySelector('#federationList');
              const option=select && [...select.options].find(o=>o.textContent.trim()===arguments[0]);
              if(!option) return false;
              select.value=option.value; select.dispatchEvent(new Event('change',{bubbles:true}));
              return true;
            """, school)
            if ready:
                # Let Angular enable the actual Go button before using WebDriver click.
                for _ in range(10):
                    button = self.script("return [...document.querySelectorAll('button')].find(b=>!b.disabled && b.innerText.replace(/\\u00a0/g,' ').trim()==='Go') || null;")
                    if button:
                        self.command("POST", f"/element/{button[ELEMENT]}/click", {})
                        return False
                    time.sleep(0.2)
                return False
            time.sleep(0.2)
        return False

    @contextmanager
    def auth_probe(self):
        """Use one tab; preserve a confirmed class rather than opening a probe."""
        snapshot=self.snapshot(False)
        url = urlsplit(snapshot.get('url', ''))
        on_course = url.netloc == 'student.iclicker.com' and url.fragment.startswith(('/course/', '/class/'))
        if not (on_course and authentication_state(snapshot) != 'sign_in_required'):
            self.navigate(COURSES)
        yield

    @contextmanager
    def idle_auth_probe(self, course=None):
        """Exercise a real course route without joining or leaving a checked-in class."""
        snapshot = self.snapshot(False)
        url = urlsplit(snapshot.get('url', ''))
        on_course = url.netloc == 'student.iclicker.com' and url.fragment.startswith(('/course/', '/class/'))
        if not (on_course and authentication_state(snapshot) != 'sign_in_required'):
            if course:
                try:
                    self.open_course(course)
                except BrowserActionError:
                    # A redirect can interrupt course loading. Let the monitor
                    # handle that login instead of treating it as a bad course.
                    if authentication_state(self.snapshot(False)) not in ('sign_in_required', 'signed_in'):
                        raise
            else:
                self.navigate(COURSES)
        yield

    def click_join(self):
        # Use the same visible/enabled candidate as the scan, not the first hidden ID.
        element = self.script(CONTROL_SCRIPT + "return ready.length===1 ? ready[0] : null;")
        if not element:
            raise BrowserActionError("No single enabled Join control is available.")
        self.click_join_element(element)

    def open_course(self, course):
        """Initialize the SPA through Courses and click the actual matching card."""
        self.navigate(COURSES)
        for _ in range(40):
            snapshot=self.snapshot(False)
            if snapshot.get('login'):
                raise BrowserActionError('School sign-in is required before the course list can load.')
            if authentication_state(snapshot)=='signed_in' and urlsplit(snapshot['url']).fragment=='/courses':
                break
            time.sleep(.25)
        else:
            raise BrowserActionError('Courses did not load. Open the browser and complete school sign-in, then test again.')
        for _ in range(20):
            match=self.script("""
              const visible=e=>e && e.getClientRects().length && getComputedStyle(e).visibility!=='hidden';
              const norm=s=>s.replace(/\\s+/g,' ').trim().toLowerCase();
              const wanted=norm(arguments[0]);
              const controls=[...document.querySelectorAll('a,button,[role=button],[ng-click],[data-ng-click],[ui-sref]')].filter(visible);
              const matches=controls.filter(e=>norm(e.innerText||e.getAttribute('aria-label')||'')===wanted ||
                [...e.querySelectorAll('h1,h2,h3,h4,[role=heading],.course-name,.course-title,span,p')].some(h=>visible(h)&&norm(h.innerText)===wanted));
              const unique=matches.filter(e=>!matches.some(other=>other!==e && e.contains(other)));
              return {count:unique.length,element:unique.length===1?unique[0]:null};
            """,course['iclicker_name'])
            if match['count']>1:
                raise BrowserActionError('Multiple courses have the exact configured name. Rename the test course or set a unique exact name.')
            if match['element']:
                self.command('POST',f"/element/{match['element'][ELEMENT]}/click",{})
                for _ in range(120):
                    current=self.snapshot(False)
                    try:
                        parts=urlsplit(current['url'])
                        if parts.scheme=='https' and parts.netloc=='student.iclicker.com' and re.fullmatch(r'/class/[a-zA-Z0-9-]+(?:/.*)?',parts.fragment):
                            resolved=validate_course_url('https://student.iclicker.com/#/course/'+parts.fragment.split('/')[2]+'/overview')
                        else:
                            resolved=validate_course_url(current['url'])
                    except ValueError:
                        time.sleep(.25)
                        continue
                    candidate={**course,'course_url':resolved}
                    if course_identity(current,candidate) or joined_course(current,candidate):
                        self.publish_frame()
                        return resolved
                    time.sleep(.25)
                seen=' | '.join(current.get('headings',[current.get('heading','')]))[:200]
                raise BrowserActionError(f"The course opened, but its name could not be verified. Expected: {course['iclicker_name']}. Visible headings: {seen or '(none)'}. Check Exact name in iClicker.")
            time.sleep(.25)
        raise BrowserActionError('The exact course name was not found on Courses. Copy its visible name into Exact name in iClicker.')

    def click_join_element(self, element):
        handles = set(self.command('GET','/window/handles'))
        self.command('POST',f'/element/{element[ELEMENT]}/click',{})
        # Some versions open the session in a new tab. Keep the viewer and
        # success detector attached to that tab rather than the old overview.
        original = self.command('GET','/window')
        for _ in range(10):
            for handle in self.command('GET','/window/handles'):
                if handle in handles:
                    continue
                self.command('POST','/window',{'handle':handle})
                url = urlsplit(self.command('GET','/url'))
                if url.scheme == 'https' and url.netloc == 'student.iclicker.com':
                    self.single_tab()
                    self.publish_frame()
                    return
                self.command('POST','/window',{'handle':original})
            time.sleep(.2)
        self.publish_frame()

    def join_diagnostics(self):
        # Only rendered iClicker errors and a permission state; never cookies,
        # form fields, network payloads, grades, or campus authentication URLs.
        return self.script("""
          if(location.origin!=='https://student.iclicker.com') return {error:'The browser left iClicker; inspect sign-in.'};
          const visible=e=>e.getClientRects().length && getComputedStyle(e).visibility!=='hidden';
          const alerts=[...document.querySelectorAll('[role=alert],[role=dialog],dialog[open],.modal.show,.modal.in,.alert-danger,.error-message')].filter(visible).map(e=>e.innerText.trim().slice(0,250)).filter(Boolean).slice(0,3);
          if(!navigator.permissions) return {alerts,geolocation:'unavailable'};
          return navigator.permissions.query({name:'geolocation'}).then(p=>({alerts,geolocation:p.state})).catch(()=>({alerts,geolocation:'unavailable'}));
        """) | {'native_dialog': self.last_dialog}

    def location_diagnostics(self):
        """Read back the browser API; never log the returned coordinates."""
        expected = self.location_key if isinstance(self.location_key, tuple) else None
        return self.script("""
          if(location.origin!=='https://student.iclicker.com') return {state:'wrong_origin'};
          if(!navigator.geolocation) return {state:'unavailable'};
          const expected=arguments[0];
          return new Promise(resolve=>navigator.geolocation.getCurrentPosition(p=>resolve({
            state:'available', override_matches:expected ?
              Math.abs(p.coords.latitude-expected[0])<0.00001 && Math.abs(p.coords.longitude-expected[1])<0.00001 && Math.abs(p.coords.accuracy-expected[2])<1 : null,
            accuracy_m:p.coords.accuracy
          }),e=>resolve({state:({1:'permission_denied',2:'position_unavailable',3:'timeout'})[e.code]||'unavailable'}),
          {timeout:5000,maximumAge:0,enableHighAccuracy:true}));
        """, expected)

    def screenshot(self):
        return base64.b64decode(self.command("GET", "/screenshot"))

    def input(self, data):
        action = data.get("action")
        if action == "click":
            x, y = data.get("x"), data.get("y")
            if any(isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= 2000 for v in (x, y)):
                raise ValueError("Invalid click coordinates.")
            target = self.script(CONTROL_SCRIPT + """
                const hit=document.elementFromPoint(arguments[0],arguments[1]);
                return ready.find(e=>e===hit || e.contains(hit)) || null;
            """, x, y)
            if target:
                self.click_join_element(target)
                return {'message':"Join button clicked. Check the class screen for iClicker's checked-in confirmation."}
            self.command("POST", "/actions", {"actions": [{"type": "pointer", "id": "mouse", "parameters": {"pointerType": "mouse"}, "actions": [
                {"type": "pointerMove", "duration": 0, "x": x, "y": y, "origin": "viewport"},
                {"type": "pointerDown", "button": 0}, {"type": "pointerUp", "button": 0}]}]})
            self.command("DELETE", "/actions")
        elif action in ("text", "key"):
            value = data.get("text", "") if action == "text" else KEYS.get(data.get("key"))
            if not isinstance(value, str) or not 0 < len(value) <= 2000:
                raise ValueError("Enter text or choose a supported key.")
            active = self.command("GET", "/element/active")
            self.command("POST", f"/element/{active[ELEMENT]}/value", {"text": value})
        elif action == "select_all":
            self.command("POST", "/actions", {"actions": [{"type": "key", "id": "keyboard", "actions": [
                {"type": "keyDown", "value": "\ue009"}, {"type": "keyDown", "value": "a"},
                {"type": "keyUp", "value": "a"}, {"type": "keyUp", "value": "\ue009"}]}]})
            self.command("DELETE", "/actions")
        elif action == "scroll":
            delta = data.get("delta")
            if not isinstance(delta, int) or not -1000 <= delta <= 1000:
                raise ValueError("Invalid scroll distance.")
            self.script("window.scrollBy(0, arguments[0]);", delta)
        else:
            raise ValueError("Unknown browser input action.")

    def close(self):
        if self.session:
            try:
                self.command("DELETE", "")
            except BrowserError:
                pass
            self.session = None
        if self.process:
            try:
                if os.name == "posix":
                    os.killpg(self.process.pid, signal.SIGTERM)
                else:
                    self.process.terminate()
                self.process.wait(timeout=5)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    if os.name == "posix":
                        os.killpg(self.process.pid, signal.SIGKILL)
                    else:
                        self.process.kill()
                except OSError:
                    pass
            self.process = None


class BrowserService:
    def __init__(self, store, profile, factory=Chrome):
        self.store, self.profile, self.factory = store, profile, factory
        self.commands = queue.Queue(maxsize=30)
        self.stopped = threading.Event()
        self.lock = threading.Lock()
        self.status = {"state": "starting", "message": "Starting persistent Chromium…", "manual_control": False}
        self.image = None
        self.snapshot_at = 0
        self.interactive_until = 0
        self.driver = None
        self.thread = None
        self.boot_id = uuid.uuid4().hex
        self.boot_monotonic = time.monotonic()
        self.auth_due = 0
        self.last_browser_activity = time.monotonic()
        self.idle_auth_seconds = 15 * 60
        self.auth_last_check = None
        self.auth_next_check = None
        self.auth_state = "starting"
        self.pending_enabled_checks = set()
        self.ended_samples = {}

    def start(self):
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def public_state(self):
        with self.lock:
            return dict(self.status, auth_state=self.auth_state, auth_last_check=self.auth_last_check, auth_next_check=self.auth_next_check)

    def screen(self):
        with self.lock:
            return self.image

    def screen_frame(self):
        with self.lock:
            return self.image, self.status.get('width',1100), self.status.get('height',711)

    def submit(self, data):
        if data.get('action') not in USER_ACTIONS:
            raise ValueError("Unknown browser action.")
        future = Future()
        try:
            self.commands.put_nowait((data, future))
        except queue.Full:
            raise BrowserError("Browser busy. Wait a moment and try again.") from None
        try:
            # Cloudflare drops proxied requests after 100 s, so answer well before that.
            return future.result(timeout=90 if data['action'] in ('run_test','manual_join') else 60 if data['action'] in ('release','retry_warnings') else 25)
        except FutureTimeout:
            if future.cancel():  # Never started: drop it so stale input (e.g. typed credentials) is not replayed later.
                raise
            return {'ok': True, 'message': 'Still working. The result will appear in Activity and the browser view.'}

    def request_recheck(self, class_id):
        try:
            self.commands.put_nowait(({'action':'class_changed','class_id':class_id},Future()))
        except queue.Full:
            pass  # Durable state already changed; the worker's regular loop sees it.

    def update(self):
        if hasattr(self.driver,'single_tab'):
            self.driver.single_tab(newest=True)
        snapshot = self.driver.snapshot(False)
        url = urlsplit(snapshot["url"])
        state = authentication_state(snapshot)
        signed_in = state=='signed_in'
        if authentication_state(snapshot)=='sign_in_required' and self.auth_state=='signed_in':
            self.auth_due = min(self.auth_due, time.monotonic())
        image = self.driver.screenshot()
        with self.lock:
            self.image = image
            self.status = {"state": "signed_in" if signed_in else "sign_in_required" if state=='sign_in_required' else 'loading',
                           "message": ('iClicker dialog: '+self.driver.last_dialog) if getattr(self.driver,'last_dialog','') else "iClicker session available" if signed_in else "Complete school sign-in and MFA in the browser view." if state=='sign_in_required' else 'Waiting for iClicker to finish loading; sign-in has not been determined.',
                           "origin": f"{url.scheme}://{url.netloc}", "width": snapshot["width"], "height": snapshot["height"],
                           "manual_control": time.monotonic() < self.interactive_until}

    def wait_for_auth(self, seconds, settle_login=False):
        started = time.monotonic()
        deadline = started + seconds
        last, stable = "unavailable", 0
        while not self.stopped.is_set():
            state = authentication_state(self.driver.snapshot(False))
            stable = stable + 1 if state == last else 1
            last = state
            if stable >= 2 and (state == "signed_in" and time.monotonic() - started >= 2 or state == "sign_in_required" and not settle_login):
                return state
            if time.monotonic() >= deadline:
                return last
            self.stopped.wait(0.5)
        return "unavailable"

    def resume_automation(self, now=None, monotonic=None):
        self.interactive_until = 0
        # Use the startup path on the current page before running any queued joins.
        # A stale recovery state must not schedule another minute of false alerts.
        self.check_auth(startup=True, now=now, monotonic=monotonic)

    def apply_current_location(self):
        snapshot=self.driver.snapshot(False)
        actual=urlsplit(snapshot.get('url',''))
        for course in self.store.classes():
            if not course['enabled'] or not course.get('course_url'):
                continue
            course_id=urlsplit(course['course_url']).fragment.split('/')[2]
            if actual.scheme=='https' and actual.netloc=='student.iclicker.com' and (
                actual.fragment.startswith('/course/'+course_id+'/') or actual.fragment=='/class/'+course_id or actual.fragment.startswith('/class/'+course_id+'/')):
                self.driver.set_location(course.get('location'))
                return course
        self.driver.set_location(None)

    def join_current_class(self):
        if time.monotonic()>=self.interactive_until:
            raise BrowserActionError('Take manual control before joining manually.')
        course=self.apply_current_location()
        if course:
            self.interactive_until=0
            try:
                return self.run_full_test(course['id'])
            finally:
                self.interactive_until=time.monotonic()+900
        self.driver.click_join()
        return {'message':"Join button clicked. Look for iClicker's checked-in confirmation."}

    def check_location(self):
        course=self.apply_current_location()
        if not course:
            raise BrowserActionError('Open an enabled class before checking its location settings.')
        location=self.driver.location_diagnostics()
        diagnostics=self.driver.join_diagnostics()
        override=('verified' if location.get('override_matches') is True else 'DOES NOT MATCH' if location.get('override_matches') is False else 'not enabled')
        return {'ok':location.get('state')=='available' and location.get('override_matches') is not False,
                'message':'Browser location: '+location.get('state','unknown')+'. Permission: '+diagnostics.get('geolocation','unknown')+'. Configured override: '+override+'. This does not confirm iClicker attendance acceptance.'}

    def retry_warnings(self, now=None):
        self.resume_automation()
        now=now or datetime.now(timezone.utc)
        queued=sum(self.store.recheck_class(course['id'],now) for course in self.store.classes())
        self.pending_enabled_checks.update(c['id'] for c in self.store.classes() if c['enabled'])
        return {'message':f'Warnings refreshed; {queued} active scheduled class(es) queued. Other enabled classes will be checked for an open session. Notification limits remain in effect.'}

    def process_enabled_checks(self, now=None):
        settings=self.store.settings()
        if not self.pending_enabled_checks or settings['paused'] or not settings['automatic_join']:
            return
        ident=self.pending_enabled_checks.pop()
        course=next((c for c in self.store.classes() if c['id']==ident and c['enabled']),None)
        if not course:
            return
        now=now or datetime.now(timezone.utc)
        if not self.store.recheck_class(ident,now):
            # Enabling is an explicit request to check for an instructor-opened
            # session even outside the saved schedule. Closed sessions stay quiet.
            self.run_full_test(ident,now,automatic_probe=True)

    def check_idle_auth(self, now=None, monotonic=None):
        monotonic = time.monotonic() if monotonic is None else monotonic
        if (not self.driver or self.auth_state != 'signed_in' or
                monotonic < self.interactive_until or
                monotonic - self.last_browser_activity < self.idle_auth_seconds):
            return
        self.check_auth(idle=True, now=now, monotonic=monotonic)

    def mark_browser_activity(self):
        self.last_browser_activity = time.monotonic()

    def check_auth(self, startup=False, now=None, monotonic=None, idle=False):
        now = now or datetime.now(timezone.utc)
        monotonic = time.monotonic() if monotonic is None else monotonic
        if not startup and not idle and monotonic < self.auth_due:
            return
        if not startup and monotonic < self.interactive_until:
            if self.store.auth_incident_active():
                self.store.report_auth('sign_in_required','⚠ Sign-in recovery is waiting for manual browser control to finish. Complete school sign-in/MFA, then Finish & resume automation; status will be checked again.',now)
                self.auth_due=monotonic+60
            return
        state = "unavailable"
        try:
            if self.driver:
                if startup:
                    state = self.wait_for_auth(30)
                else:
                    course = next((c for c in self.store.classes() if c['enabled']), None) if idle else None
                    probe = self.driver.idle_auth_probe(course) if idle else self.driver.auth_probe()
                    with probe:
                        state = self.wait_for_auth(8, settle_login=True)
                if state == "sign_in_required":
                    # All monitor paths try saved SSO before alerting, not only boot.
                    self.driver.start_login()
                    state = self.wait_for_auth(15, settle_login=True)
        except BrowserError:
            state = "unavailable"
        completed = now
        self.last_browser_activity = monotonic
        with self.lock:
            self.auth_state = state
            self.auth_last_check = completed.isoformat()
            self.auth_next_check = (completed + timedelta(hours=1)).isoformat()
        self.auth_due = monotonic + (3600 if state=='signed_in' else 60)
        with self.lock:
            self.auth_next_check = (completed + timedelta(seconds=3600 if state=='signed_in' else 60)).isoformat()
        if state != "signed_in":
            message = ("⚠ iClicker is not signed in. Automatic sign-in could not complete; open the dashboard browser and finish school sign-in/MFA."
                       if state == "sign_in_required" else
                       "⚠ iClicker sign-in status could not be verified because the browser is unavailable or not responding. Check the dashboard.")
            self.store.report_auth(state,message+' Sign-in checks continue every minute; at most three error notifications are sent until recovery is confirmed.',completed)
        else:
            self.store.report_auth('signed_in','✅ iClicker sign-in recovered and verified. The program is signed in again; normal hourly monitoring has resumed. Class joins are confirmed separately.',completed)

    def run(self):
        retry_after = 0
        error_logged_at = float('-inf')
        while not self.stopped.is_set():
            if not self.driver and time.monotonic() >= retry_after:
                candidate = self.factory(self.profile)
                try:
                    candidate.start()
                    self.driver = candidate
                    self.driver.on_frame = self.update
                    self.driver.on_activity = self.mark_browser_activity
                    self.check_auth(startup=True)
                    self.update()
                except Exception as exc:
                    candidate.close()
                    self.driver = None
                    message = str(exc) if isinstance(exc, BrowserError) else "Browser startup failed; check container permissions and browser packages."
                    LOG.warning("%s", message)
                    with self.lock:
                        self.status = {"state": "unavailable", "message": message, "manual_control": False}
                    retry_after = time.monotonic() + 60
            try:
                data, future = self.commands.get(timeout=1)
            except queue.Empty:
                data = future = None
            try:
                if data is not None:
                    if not future.set_running_or_notify_cancel():
                        continue
                    if data.get("action") == "release" and not self.driver:
                        self.resume_automation()
                        with self.lock:
                            self.status["manual_control"] = False
                        future.set_result({"ok": True})
                        continue
                    if data.get('action') in ('class_changed','retry_warnings') and not self.driver:
                        retry_after=0
                        if data['action']=='class_changed':
                            self.pending_enabled_checks.add(data['class_id'])
                        if data['action']=='retry_warnings':
                            self.retry_warnings()
                        future.set_result({'ok':True,'message':'Browser restart and script check requested.'})
                        continue
                    if not self.driver:
                        raise BrowserActionError("Browser unavailable. Deploy the updated Docker image on the Pi.")
                    action = data.get("action")
                    self.last_browser_activity = time.monotonic()
                    feedback = {}
                    if action == 'courses':
                        self.driver.set_location(None)
                    if action == "take_control":
                        self.apply_current_location()
                        self.interactive_until = time.monotonic() + 900
                    elif action == "release":
                        self.resume_automation()
                    elif action == "login":
                        already_signed_in = self.driver.start_login()
                        if already_signed_in:
                            self.check_auth(startup=True)
                        else:
                            self.interactive_until = time.monotonic() + 900
                    elif action == "courses":
                        self.interactive_until = time.monotonic() + 900
                        self.driver.navigate(COURSES)
                    elif action == 'run_test':
                        feedback = self.run_full_test(data.get('class_id'))
                    elif action == 'class_changed':
                        self.pending_enabled_checks.add(data['class_id'])
                        self.cleanup_course()
                    elif action == 'manual_join':
                        feedback=self.join_current_class()
                    elif action == 'check_location':
                        feedback=self.check_location()
                    elif action == 'retry_warnings':
                        feedback=self.retry_warnings()
                    else:
                        if action=='click':
                            self.apply_current_location()
                        feedback = self.driver.input(data) or {}
                        # Only a successful input takes manual control; a rejected one must not pause automation.
                        self.interactive_until = time.monotonic() + 900
                    self.update()
                    future.set_result({"ok": True, **feedback})
                if self.driver:
                    self.cleanup_course()
                if self.driver and time.monotonic() >= self.interactive_until:
                    self.process_enabled_checks()
                    self.process_job()
                elif self.driver:
                    self.process_job(manual=True)
                elif not self.driver:
                    self.process_unavailable()
                self.check_auth()
                self.check_idle_auth()
                if self.driver and time.monotonic() - self.snapshot_at >= 2:
                    self.update()
                    self.snapshot_at = time.monotonic()
            except (ValueError, BrowserActionError) as exc:
                if future and not future.done():
                    future.set_exception(exc)
            except Exception:
                # At most one traceback per 5 minutes so a persistent fault cannot flood the capped log.
                if time.monotonic() - error_logged_at >= 300:
                    LOG.exception("Browser worker error; restarting the browser.")
                    error_logged_at = time.monotonic()
                if future and not future.done():
                    future.set_exception(BrowserError("Browser action failed. Retry after the browser restarts."))
                if self.driver:
                    self.driver.close()
                    self.driver = None
                with self.lock:
                    self.status = {"state": "unavailable", "message": "Browser disconnected; restarting shortly.", "manual_control": False}
                    self.image = None
                retry_after = time.monotonic() + 15
        if self.driver:
            self.driver.close()

    def process_job(self, now=None, manual=False):
        now = now or datetime.now(timezone.utc)
        settings = self.store.settings()
        if settings["paused"] or not settings["automatic_join"]:
            return
        # Observe a selected waiting course between notification/retry slots.
        # This never navigates or clicks; a newly available button makes the
        # durable job due immediately, rather than missing its opening window.
        ready_id = None
        if not manual:
            with self.store.connection() as db:
                waiting = db.execute("SELECT * FROM events WHERE action_state IN ('waiting','unverified') AND action_deadline>=? ORDER BY created_at LIMIT 1", (now.isoformat(),)).fetchone()
            if waiting:
                course = next((c for c in self.store.classes() if c['id']==waiting['class_id'] and c['enabled']), None)
                if course and course.get('course_url'):
                    snapshot = self.driver.snapshot()
                    if joined_course(snapshot, course) or (waiting['action_state']=='waiting' and (course_identity(snapshot, course) or active_class_page(snapshot, course)) and not snapshot.get('login') and snapshot.get('joinEnabled')):
                        ready_id = waiting['id']
                        with self.store.connection() as db:
                            db.execute('UPDATE events SET action_retry_at=? WHERE id=?', (now.isoformat(),ready_id))
        with self.store.connection() as db:
            event = db.execute(f"SELECT * FROM events WHERE action_state IN ({ACTIVE_JOB_STATES}) AND action_retry_at<=? ORDER BY created_at LIMIT 1", (now.isoformat(),)).fetchone()
            if event:
                # Enforce the new cadence for jobs persisted by previous versions too.
                if event['job_last_check'] and event['id'] != ready_id:
                    due = next_join_check(event, datetime.fromisoformat(event['job_last_check']))
                    if now < due and now <= datetime.fromisoformat(event['action_deadline']):
                        db.execute('UPDATE events SET action_retry_at=? WHERE id=?',(due.isoformat(),event['id']))
                        return
                db.execute("UPDATE events SET action_retry_at=?,job_checks=job_checks+1,job_last_check=?,immediate_check=0 WHERE id=?", (next_join_check(event,now).isoformat(),now.isoformat(), event["id"]))
        if not event:
            return
        courses = {c["id"]: c for c in self.store.classes()}
        course = courses.get(event["class_id"])
        if not course or not course["enabled"]:
            self.finish(event, "cancelled", "Automatic join cancelled: class disabled or removed.", now)
            return
        if now > datetime.fromisoformat(event["action_deadline"]):
            self.finish(event, "expired", "Retry window ended without a confirmed join. Automatic retries have stopped; this is NOT a success. Check iClicker manually.", now)
            return
        if manual:
            self.finish(event,'manual_control','Retry is on hold because manual browser control is active. Finish & resume automation to allow the next join attempt.',now,retry=True)
            return
        try:
            self.attempt_join(event,course,now)
        except ValueError:
            self.finish(event,'configuration_required','Set the exact course URL/name before automatic joining. Checking again at the next scheduled check.',now,retry=True)
        except BrowserActionError as exc:
            self.finish(event,'waiting',f'Browser action failed: {exc} No join was confirmed; retrying at the next scheduled check.',now,retry=True)
        except BrowserError:
            self.finish(event,'browser_unavailable','Browser connection failed during the check. Restarting it; next retry at the scheduled check.',now,retry=True)
            raise

    @staticmethod
    def loading_target(snapshot, course):
        target=urlsplit(course['course_url'])
        actual=urlsplit(snapshot.get('url',''))
        return actual.scheme=='https' and actual.netloc==target.netloc and actual.fragment.startswith(target.fragment.rsplit('/',1)[0]+'/') and not snapshot.get('login')

    def attempt_join(self,event,course,now,test=False,steps=None):
        steps = steps if steps is not None else []
        snapshot = self.driver.snapshot(False)
        if course.get('course_url') and joined_course(snapshot,course):
            self.finish(event,'joined',"✅ Success: iClicker confirms you're checked in. Keeping the class screen open.",now)
            return
        parsed = urlsplit(snapshot["url"])
        if snapshot["login"] or parsed.netloc != "student.iclicker.com" or parsed.fragment.startswith("/login"):
            self.finish(event, "sign_in_required", "School sign-in required. Open the dashboard browser and complete MFA.", now, retry=True)
            return
        try:
            self.driver.set_location(course.get("location"))
            on_target = course.get('course_url') and (course_identity(snapshot,course) or active_class_page(snapshot,course) or self.loading_target(snapshot,course))
            if on_target:
                steps.append('Keeping the selected course open while its Join control loads.')
                resolved=course['course_url']
            else:
                steps.append('Opening Courses and finding the exact course name.')
                self.last_browser_activity = time.monotonic()
                resolved=self.driver.open_course(course)
            steps.append('Course selected from Courses; checking its URL and visible heading.')
            if resolved != course.get('course_url'):
                current=next((c for c in self.store.classes() if c['id']==course['id']),None)
                if not current or not current['enabled']:
                    self.finish(event,'cancelled','Class disabled or removed during course selection.',now)
                    self.driver.navigate(COURSES)
                    return
                course=self.store.save_class({**current,'course_url':resolved},course['id'])
            for _ in range(20):
                snapshot = self.driver.snapshot(False)
                if joined_course(snapshot,course):
                    self.finish(event,'joined',"✅ Success: iClicker confirms you're checked in. Keeping the class screen open.",now)
                    return
                if course_identity(snapshot, course) or active_class_page(snapshot,course):
                    break
                time.sleep(0.25)
            if not (course_identity(snapshot, course) or active_class_page(snapshot,course)):
                self.finish(event, "waiting", "Waiting on the selected course for its heading and Join control to load. No sign-in prompt was detected.", now, retry=True)
                return
        except ValueError:
            self.finish(event, "configuration_required", "Set the exact iClicker course overview URL and course name before automatic joining.", now)
            return
        snapshot = self.driver.snapshot()
        # Give a delayed control up to 30 seconds without reloading the SPA.
        # Scheduled jobs continue observing this same page in the worker loop.
        for poll in range(60 if test else 0):
            if snapshot.get('joinEnabled') or snapshot.get('checkedIn') or snapshot.get('login') or self.stopped.is_set():
                break
            current = next((c for c in self.store.classes() if c['id']==course['id']),None)
            settings = self.store.settings()
            if not current or not current['enabled'] or (not test and (settings['paused'] or not settings['automatic_join'])):
                return
            if poll % 4 == 0 and hasattr(self.driver,'publish_frame'):
                self.driver.publish_frame()
            time.sleep(0.5)
            snapshot = self.driver.snapshot()
        steps.append(f"Course verified. Visible Join: {bool(snapshot.get('joinVisible',snapshot.get('joinEnabled')))}; enabled: {bool(snapshot.get('joinEnabled'))}.")
        if joined_course(snapshot,course):
            self.finish(event, "joined", "✅ Success: iClicker confirms you're checked in. Keeping the class screen open.", now)
        elif snapshot.get('login') or authentication_state(snapshot)=='sign_in_required':
            self.finish(event,'sign_in_required','A visible sign-in page appeared. Complete school sign-in/MFA.',now,retry=True)
        elif not (course_identity(snapshot,course) or active_class_page(snapshot,course)):
            self.finish(event,'waiting','Course identity changed while waiting. No Join click was made.',now,retry=True)
        elif event["action_state"] == "joining":
            # A crash or ambiguous click must not cause another click blindly.
            self.finish(event, "unverified", "Join was attempted, but confirmation is unavailable. Rechecking at the next scheduled check.", now, retry=True)
        elif not snapshot["joinEnabled"]:
            reason = 'Join is visible but disabled' if snapshot.get('joinVisible') else 'No visible Join control is available'
            if snapshot.get('joinCandidates',0)>1:
                reason = 'Multiple enabled Join controls are visible; cannot safely choose one'
            self.finish(event, "waiting", reason + '. Keeping this course open and watching for Join until the retry deadline.', now, retry=True)
        else:
            latest = self.store.settings()
            current = next((c for c in self.store.classes() if c["id"] == course["id"]), None)
            if self.stopped.is_set() or (not test and (latest["paused"] or not latest["automatic_join"])) or not current or not current["enabled"]:
                return
            # Persist intent before clicking. Restart resumes verification, never repeats an ambiguous click.
            self.finish(event, "joining", "Join requested; verifying the session…", now, retry=True, notify=False)
            with self.store.connection() as db:
                db.execute('UPDATE events SET job_clicks=job_clicks+1 WHERE id=?',(event['id'],))
            if hasattr(self.driver,'last_dialog'):self.driver.last_dialog=''
            try:
                self.driver.click_join()
            except BrowserActionError as exc:
                self.finish(event,'unverified','Browser action failed: '+str(exc)+' No join was confirmed; keeping the course open.',now,retry=True)
                return
            steps.append('WebDriver Join click completed; checking for the matching checked-in confirmation.')
            confirmed = False
            for poll in range(60):
                current=next((c for c in self.store.classes() if c['id']==course['id']),None)
                if not current or not current['enabled']:
                    self.finish(event,'cancelled','Class disabled or removed; join verification stopped.',now,notify=False)
                    self.driver.navigate(COURSES)
                    return
                check = self.driver.snapshot(False)
                if joined_course(check,course):
                    confirmed = True
                    break
                if poll%8==0 and hasattr(self.driver,'publish_frame'):
                    self.driver.publish_frame()
                time.sleep(0.25)
            details=[]
            if not confirmed:
                diagnostics=self.driver.join_diagnostics()
                details.extend('iClicker error: '+a for a in diagnostics.get('alerts',[]))
                if diagnostics.get('native_dialog'):details.append('iClicker dialog: '+diagnostics['native_dialog'])
                details.append('Browser geolocation permission: '+diagnostics.get('geolocation','unknown'))
                if hasattr(self.driver,'location_diagnostics'):
                    location=self.driver.location_diagnostics()
                    details.append('Browser location: '+location.get('state','unknown')+'; override matches: '+str(location.get('override_matches')))
                steps.extend(details)
            self.finish(event, "joined" if confirmed else "unverified",
                        "✅ Success: iClicker confirms you're checked in. Keeping the class screen open." if confirmed else
                        "Join clicked, but confirmation is unavailable. Keeping the course open. "+' · '.join(details), now, retry=not confirmed)
            if test and not confirmed:
                diagnostics=self.driver.join_diagnostics()
                for alert in diagnostics.get('alerts',[]):
                    steps.append('iClicker error: '+alert)
                if diagnostics.get('error'):
                    steps.append(diagnostics['error'])
                steps.append('Browser geolocation permission: '+diagnostics.get('geolocation','unknown')+'. Native permission prompts are not part of the screenshot; review location settings if this class requires location.')

    def run_full_test(self, class_id, now=None, automatic_probe=False):
        if time.monotonic() < self.interactive_until:
            raise BrowserActionError('Stop manual control before running a full join test.')
        course=next((c for c in self.store.classes() if c['id']==class_id and c['enabled']),None)
        if not course:
            raise ValueError('Choose an enabled class to test.')
        now=now or datetime.now(timezone.utc)
        ident=uuid.uuid4().hex
        with self.store.connection() as db:
            db.execute("INSERT INTO events (id,class_id,class_name,occurrence,created_at,message,notification,retry_at,action_state,meeting_at,action_deadline,job_checks,test_class_id) VALUES (?,NULL,?,?,?,?,?,?,?,?,?,1,?)",
                       (ident,course['name']+(' · Enabled-class check' if automatic_probe else ' · Full join test'),('enablecheck:' if automatic_probe else 'test:')+ident,now.isoformat(),'Running authentication, Courses navigation, course selection, Join and confirmation checks.','disabled',now.isoformat(),'test_running',now.isoformat(),(now+timedelta(minutes=2)).isoformat(),course['id']))
        steps=['Checking the saved iClicker login.']
        try:
            self.check_auth(startup=True)
            if self.auth_state != 'signed_in':
                raise BrowserActionError('School sign-in is required. Complete MFA and test again.' if self.auth_state=='sign_in_required' else 'iClicker is still loading or unavailable. Sign-in has not been determined; inspect the current page and test again.')
            steps.append('Signed in. Checking for an open session following the class-enable request.' if automatic_probe else 'Signed in. This one-time test can join outside the class schedule; it does not enable scheduled automation.')
            with self.store.connection() as db:
                event=db.execute('SELECT * FROM events WHERE id=?',(ident,)).fetchone()
            self.attempt_join(event,course,now,test=True,steps=steps)
            if hasattr(self.driver,'location_diagnostics'):
                location=self.driver.location_diagnostics()
                steps.append('Browser location: '+location.get('state','unknown')+'; override matches: '+str(location.get('override_matches')))
        except (BrowserError,ValueError) as exc:
            with self.store.connection() as db:
                event=db.execute('SELECT * FROM events WHERE id=?',(ident,)).fetchone()
            self.finish(event,'test_failed',str(exc),now)
        finally:
            with self.store.connection() as db:
                result=db.execute('SELECT * FROM events WHERE id=?',(ident,)).fetchone()
            success=result['action_state']=='joined'
            steps.append(result['message'])
            if success:
                steps.append('Join confirmed. Keeping the checked-in page open in the single browser tab.')
            elif self.auth_state=='signed_in':
                steps.append('No join confirmed. Keeping the current course screen open for inspection; scheduled automation continues watching when enabled.')
            with self.store.connection() as db:
                end=join_deadline({**course,'retry_until_end':True},now)
                db.execute('UPDATE events SET action_state=?,test_report=?,keep_open_until=? WHERE id=?',('test_passed' if success else 'test_failed',json.dumps(steps),end.isoformat() if success and end>now else None,ident))
                if automatic_probe and not success:
                    db.execute("UPDATE events SET notification='quiet' WHERE id=?",(ident,))
        return {'ok':success,'message':('Test passed: iClicker confirmed the join.' if success else 'Test failed: no join was confirmed.')+' See Activity for the full test report.','test_steps':steps}

    def cleanup_course(self, now=None):
        """Return only finished or disabled course pages to Courses, even if paused."""
        now=now or datetime.now(timezone.utc)
        snapshot=self.driver.snapshot(False)
        for course in self.store.classes():
            if not course.get('course_url'):
                continue
            actual=urlsplit(snapshot.get('url',''))
            target=urlsplit(course['course_url'])
            course_id=target.fragment.split('/')[2]
            if actual.scheme!='https' or actual.netloc!='student.iclicker.com' or not (
                    actual.fragment.startswith('/course/'+course_id+'/') or actual.fragment=='/class/'+course_id or actual.fragment.startswith('/class/'+course_id+'/')):
                continue
            ended=False
            with self.store.connection() as db:
                event=db.execute("SELECT id,action_state,meeting_at,test_class_id,keep_open_until FROM events WHERE (class_id=? OR (test_class_id=? AND action_state IN ('test_passed','session_ended'))) AND meeting_at IS NOT NULL ORDER BY created_at DESC,rowid DESC LIMIT 1",(course['id'],course['id'])).fetchone()
            if event:
                ended=(bool(event['keep_open_until']) and now>=datetime.fromisoformat(event['keep_open_until'])) if event['test_class_id'] else now>=join_deadline({**course,'retry_until_end':True},datetime.fromisoformat(event['meeting_at']))
                if event['action_state']=='session_ended':
                    ended=True
                closed=(event['action_state'] in ('joined','test_passed') and snapshot.get('sessionEnded')
                        and not snapshot.get('checkedIn') and not snapshot.get('login'))
                if closed:
                    first=self.ended_samples.setdefault(course['id'],now)
                    if (now-first).total_seconds()>=5:
                        with self.store.connection() as db:
                            db.execute("UPDATE events SET action_state='session_ended',notification='quiet',action_retry_at=NULL,message=? WHERE id=?",
                                       (course['name']+': iClicker reports that the session ended. Returned to Courses; the next scheduled meeting remains enabled.',event['id']))
                        ended=True
                else:
                    self.ended_samples.pop(course['id'],None)
            if not course['enabled'] or ended:
                self.driver.navigate(COURSES)
                self.driver.set_location(None)
                self.interactive_until=0
            return

    def process_unavailable(self, now=None):
        now = now or datetime.now(timezone.utc)
        settings = self.store.settings()
        if settings["paused"] or not settings["automatic_join"]:
            return
        with self.store.connection() as db:
            event = db.execute(f"SELECT * FROM events WHERE action_state IN ({ACTIVE_JOB_STATES}) AND action_retry_at<=? ORDER BY created_at LIMIT 1", (now.isoformat(),)).fetchone()
            if event:
                if event['job_last_check']:
                    due = next_join_check(event,datetime.fromisoformat(event['job_last_check']))
                    if now < due and now <= datetime.fromisoformat(event['action_deadline']):
                        db.execute('UPDATE events SET action_retry_at=? WHERE id=?',(due.isoformat(),event['id']))
                        return
                db.execute('UPDATE events SET job_checks=job_checks+1,job_last_check=?,immediate_check=0 WHERE id=?',(now.isoformat(),event['id']))
        if event:
            course=next((c for c in self.store.classes() if c['id']==event['class_id'] and c['enabled']),None)
            if not course:
                self.finish(event,'cancelled','Automatic retry cancelled: the class was disabled or removed.',now)
            elif now > datetime.fromisoformat(event["action_deadline"]):
                self.finish(event, "expired", "Retry window ended while the browser was unavailable. Retries stopped without success; check iClicker manually.", now)
            elif event["action_state"] == "joining":
                self.finish(event, "unverified", "Browser disconnected during a join attempt. Rechecking at the next scheduled check before another attempt.", now, retry=True)
            else:
                self.finish(event, "browser_unavailable", "Pi browser unavailable; retrying at the next scheduled check within the join window. Check the dashboard.", now, retry=True)

    def finish(self, event, state, message, now, retry=False, notify=True):
        changed = event["action_state"] != state
        notifications = self.store.settings()["notifications_enabled"]
        error = state not in ('joined','joining','cancelled')
        announce = notify and (changed or retry)
        with self.store.connection() as db:
            current=db.execute('SELECT * FROM events WHERE id=?',(event['id'],)).fetchone()
            announce = announce and (state == 'joined' or current['job_checks'] <= 3)
            if state!='joined' and event['occurrence'].startswith('enablecheck:'):
                announce=False
            # All later failures, cancellations, and deadline notices stay in Activity.
            if error and current['job_checks'] == 3:
                message += ' Further failed checks will be quiet; a confirmed join will still notify you.'
            if error and event['meeting_at'] and now >= datetime.fromisoformat(event['meeting_at']) + timedelta(minutes=5):
                message = '⚠ No confirmed join after class start. ' + message
            if not announce and state != 'joined' and current['job_checks'] > 3:
                db.execute("UPDATE events SET notification='quiet' WHERE id=?",(event['id'],))
            db.execute("UPDATE events SET action_state=?, action_retry_at=?, message=?, notification=CASE WHEN ? THEN ? ELSE notification END, attempts=CASE WHEN ? THEN 0 ELSE attempts END, retry_at=CASE WHEN ? THEN ? ELSE retry_at END, notification_created_at=CASE WHEN ? THEN ? ELSE notification_created_at END,job_error_seen=MAX(job_error_seen,?) WHERE id=?",
                       (state, next_join_check(event,now).isoformat(), f"{event['class_name']} · Check #{current['job_checks']}: {message}",
                        announce, "pending" if notifications else "disabled",
                        announce, announce, now.isoformat(), announce, now.isoformat(),int(error), event["id"]))
            if notify:
                db.execute('INSERT OR REPLACE INTO job_checks VALUES (?,?,?,?,?)',(event['id'],current['job_checks'],now.isoformat(),state,message))
        if state=='joined' and current['discord_message_id']:
            self.store.add_system_event('join-confirmed:'+event['id'],event['class_name']+' confirmation',f"✅ {event['class_name']}: program successful — iClicker confirms you're checked in. The latest status message is being updated to success; the class screen will stay open.",now,'join_confirmed')
        if state=='joined':
            with self.store.connection() as db:
                db.execute("UPDATE events SET action_state='warning_resolved',message=?,notification=?,attempts=0,retry_at=?,notification_created_at=?,edit_target=id WHERE class_id=? AND occurrence=? AND action_state='warning'",
                           (f"✅ Resolved: {event['class_name']} is now confirmed checked in. The five-minute warning is cleared.",'pending' if notifications else 'disabled',now.isoformat(),now.isoformat(),event['class_id'],'warning:'+event['occurrence']))

    def stop(self):
        self.stopped.set()
        if self.thread:
            self.thread.join(timeout=30)
