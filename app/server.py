"""Single-process dashboard. Run with python -m app.server."""
import json
import logging
import os
import signal
import threading
import uuid
from http.cookies import SimpleCookie
from concurrent.futures import TimeoutError as FutureTimeout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .core import Scheduler, Store, next_occurrence, now_utc, validate_webhook, send_notification
from .browser import BrowserService, BrowserError
from .maps import PlaceSearch
from .accounts import Accounts
from .profiles import Profiles
from .deployment import public_origin, DataLock, client_key, trusted_proxies

STATIC = Path(__file__).parent
LOG = logging.getLogger("classcheck")


def make_handler(store, scheduler, password, browser=None, accounts=None, admin_webhook="", recovery_sender=send_notification, profiles=None, public_url="", maintenance=False, trusted_proxies=()):
    configured_origin = public_origin(public_url)
    accounts = accounts or Accounts(Path(store.path).parent / "accounts.json", password)
    profiles = profiles or Profiles(Path(store.path).parent,accounts,store,scheduler,browser,requests_webhook=admin_webhook,sender=recovery_sender)
    place_search = PlaceSearch()
    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.connection.settimeout(15)

        def client_ip(self):
            return client_key(self.client_address[0], self.headers.get('CF-Connecting-IP', ''), trusted_proxies)

        def log_message(self, fmt, *args):
            # Do not log paths or headers, which may contain sensitive input.
            LOG.debug("HTTP request")

        def log_request(self, code='-', size='-'):
            # Successful dashboard/image polling and Docker health checks are
            # expected traffic, not useful production INFO messages.
            status=int(code) if str(code).isdigit() else None
            if status is not None and status >= 400:
                LOG.warning('HTTP %s',status)
            else:
                LOG.debug('HTTP %s',status if status is not None else 'request')

        def log_error(self, fmt, *args):
            LOG.warning('HTTP protocol error')

        def respond(self, status, body, content_type="application/json", headers=None):
            # Consume bounded POST bodies before an early denial. Closing with
            # unread bytes can reset the connection instead of delivering 401/403.
            if self.command=='POST' and not getattr(self,'_body_read',False):
                try:length=int(self.headers.get('Content-Length','0'))
                except ValueError:length=0
                if 0<length<=32768:self.rfile.read(length)
                self._body_read=True
            data = json.dumps(body).encode() if content_type == "application/json" else body
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' blob: https://tile.openstreetmap.org; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
            for name, value in (headers or {}).items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(data)

        def session_token(self):
            cookie = SimpleCookie()
            try:
                cookie.load(self.headers.get('Cookie', ''))
                return cookie['classcheck_session'].value if 'classcheck_session' in cookie else ''
            except Exception:
                return ''

        def authorized(self):
            self.user = accounts.identity(self.session_token())
            if self.user:
                self.runtime=profiles.for_user(self.user)
                return True
            if self.command == 'GET' and self.path in ('/', '/browser','/admin'):
                self.respond(303, b'', 'text/plain', {'Location':'/login'})
            else:
                self.respond(401, {'error':'Sign in to the dashboard.'})
            return False

        def do_GET(self):
            if self.path=='/register':
                return self.respond(303,b'','text/plain',{'Location':'/login'})
            if self.path == "/healthz":
                healthy = maintenance or profiles.healthy()
                return self.respond(200 if healthy else 503, {"ok": healthy, "maintenance": maintenance})
            public = {'/login':('login.html','text/html; charset=utf-8'), '/recovery':('recovery.html','text/html; charset=utf-8'),
                      '/auth.js':('auth.js','text/javascript; charset=utf-8'), '/theme.js':('theme.js','text/javascript; charset=utf-8'),
                      '/style.css':('style.css','text/css; charset=utf-8')}
            if self.path in public:
                name,mime = public[self.path]
                return self.respond(200,(STATIC/name).read_bytes(),mime)
            if not self.authorized():
                return
            store,scheduler,browser=self.runtime.store,self.runtime.scheduler,self.runtime.browser
            if (self.path in ('/admin','/admin.js') or self.path.startswith('/api/admin/')) and self.user['role']!='admin':
                return self.respond(403,{'error':'Administrator access is required.'})
            if self.path=='/api/admin/users':
                return self.respond(200,{'users':profiles.public_admin_state()})
            if self.path=='/api/admin/audit':
                return self.respond(200,{'entries':profiles.audit_entries()})
            if self.path=='/api/admin/webhooks':
                return self.respond(200,profiles.hooks.state())
            if self.path == '/api/account':
                return self.respond(200,self.user)
            if self.path == "/api/state":
                now = now_utc()
                courses = [dict(c, next_run=next_occurrence(c, now)) for c in store.classes()]
                return self.respond(200, {"classes": courses, "settings": store.settings(), "events": store.events(),
                                          "maintenance": maintenance, "server_time": now.isoformat(), "last_tick": scheduler.last_tick,
                                          "scheduler_error": scheduler.error, "integration": "automatic" if store.settings()["automatic_join"] else "dry_run",
                                          "browser": browser.public_state() if browser else {"state": "unavailable", "message": "Browser service is not running.", "manual_control": False},
                                          "discord_configured": profiles.hooks.available(scheduler.token)})
            if self.path.startswith("/api/browser/screen"):
                self.runtime.ensure_browser()
                screenshot,width,height = browser.screen_frame() if browser else (None,0,0)
                return self.respond(200, screenshot, "image/png", {'X-Browser-Width':str(width),'X-Browser-Height':str(height)}) if screenshot else self.respond(503, {"error": "Browser is starting or unavailable."})
            if self.path=='/browser':self.runtime.ensure_browser()
            paths = {"/admin":('admin.html','text/html; charset=utf-8'), '/admin.js':('admin.js','text/javascript; charset=utf-8'), "/": ("index.html", "text/html; charset=utf-8"), "/app.js": ("app.js", "text/javascript; charset=utf-8"), "/style.css": ("style.css", "text/css; charset=utf-8"),
                     "/browser": ("browser.html", "text/html; charset=utf-8"), "/browser.js": ("browser.js", "text/javascript; charset=utf-8"), "/map-picker.js": ("map-picker.js", "text/javascript; charset=utf-8")}
            if self.path not in paths:
                return self.respond(404, {"error": "Not found"})
            name, mime = paths[self.path]
            self.respond(200, (STATIC / name).read_bytes(), mime)

        def do_POST(self):
            if maintenance and self.path not in ('/api/login', '/api/logout'):
                return self.respond(503, {'error':'Migration staging mode: changes, browser actions and notifications are disabled.'})
            if self.path=='/api/register':
                return self.respond(403,{'error':'Public registration is disabled. Ask an administrator to create your account.'})
            if self.path not in ('/api/login','/api/recovery','/api/register') and not self.authorized():
                return
            if self.path not in ('/api/login','/api/recovery','/api/register'):
                store,scheduler,browser=self.runtime.store,self.runtime.scheduler,self.runtime.browser
                if self.path.startswith('/api/admin/') and self.user['role']!='admin':
                    return self.respond(403,{'error':'Administrator access is required.'})
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 32768:
                    raise ValueError("Request must contain 1–32768 bytes.")
                payload = self.rfile.read(length)
                self._body_read=True
                origin = self.headers.get("Origin")
                if (self.headers.get("X-App-Request") != "1" or self.headers.get("Sec-Fetch-Site") == "cross-site" or
                        (origin and origin not in ({configured_origin} if configured_origin else {f"http://{self.headers.get('Host')}", f"https://{self.headers.get('Host')}"}))):
                    return self.respond(403, {"error": "Open the dashboard directly to make changes."})
                if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
                    raise ValueError("Send application/json.")
                raw = json.loads(payload)
                if not isinstance(raw, dict):
                    raise ValueError("Expected a JSON object.")
                if self.path == '/api/login':
                    if not accounts.allow(('login',self.client_ip()),10,900) or not accounts.allow(('login-global',),100,900):
                        return self.respond(429,{'error':'Too many sign-in attempts. Try again in 15 minutes.'})
                    remember=raw.get('remember',False)
                    if not isinstance(remember,bool):raise ValueError('Invalid remember-login preference.')
                    token = accounts.login(raw.get('username'),raw.get('password'),remember)
                    if not token:
                        return self.respond(401,{'error':'Username or password is incorrect.'})
                    secure = '; Secure' if (configured_origin or self.headers.get('Origin','')).startswith('https://') else ''
                    expiry='; Max-Age=2592000' if remember else ''
                    return self.respond(200,{'ok':True},headers={'Set-Cookie':f'classcheck_session={token}; HttpOnly; SameSite=Strict; Path=/{expiry}{secure}'})
                elif self.path == '/api/logout':
                    accounts.logout(self.session_token())
                    return self.respond(200,{'ok':True},headers={'Set-Cookie':'classcheck_session=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0'})
                elif self.path == '/api/accounts/save':
                    if self.user['role'] != 'admin':
                        return self.respond(403,{'error':'An administrator account is required.'})
                    if 'display_name' in raw:accounts.validate_name(raw['display_name'])
                    existed=isinstance(raw.get('username'),str) and raw['username'].lower() in accounts.users
                    if existed and raw.get('create_only') is True:
                        raise ValueError('That username already exists. Select it to reset the password.')
                    result = (accounts.register(raw.get('username'),raw.get('password')) if raw.get('create_only') is True
                              else accounts.save_user(raw.get('username'),raw.get('password')))
                    if 'display_name' in raw:accounts.set_name(result['username'],raw['display_name'])
                    profiles.audit(self.user['username'],result['username'],'password_reset' if existed else 'account_created')
                elif self.path=='/api/admin/webhooks/save':
                    result=profiles.hooks.configure(raw)
                    profiles.audit(self.user['username'],'system','global_webhooks_updated')
                elif self.path=='/api/admin/webhooks/retry':
                    profiles.hooks.retry_copies();result=profiles.hooks.state()
                    profiles.audit(self.user['username'],'system','general_log_copies_retried')
                elif self.path=='/api/admin/webhooks/test':
                    destination=raw.get('destination')
                    if destination not in ('general','requests'):raise ValueError('Choose a webhook destination.')
                    try:
                        if destination=='requests':profiles.hooks.request('[admin] User requests and feedback webhook test.')
                        else:
                            if not profiles.hooks.state()['general_configured']:raise ValueError('Configure the General logs webhook first.')
                            profiles.hooks.send({},'[admin] General logs webhook test.')
                    except Exception:
                        return self.respond(503,{'error':'Webhook test could not be delivered. Check the URL in General settings and try again.'})
                    profiles.audit(self.user['username'],'system','webhook_test',destination)
                    result={'ok':True,'message':'Test delivered. Any general-log copy is queued independently.'}
                elif self.path.startswith('/api/admin/'):
                    target=accounts.public_user(raw.get('username'))
                    runtime=profiles.for_user(target)
                    action=None;detail=''
                    if self.path=='/api/admin/user/detail':
                        result={'user':target,'classes':runtime.store.classes(),'settings':runtime.store.settings(),
                                'webhook_configured':bool(runtime.scheduler.token),'general_configured':profiles.hooks.state()['general_configured']}
                    elif self.path=='/api/admin/user/webhook':
                        value=raw.get('url','');clear=raw.get('clear',False);enabled=raw.get('enabled')
                        if not isinstance(value,str) or not isinstance(clear,bool) or not isinstance(enabled,bool):raise ValueError('Invalid profile webhook settings.')
                        if value.strip():runtime.set_webhook(value)
                        elif clear:runtime.set_webhook('')
                        runtime.store.save_settings({**runtime.store.settings(),'notifications_enabled':enabled})
                        result={'ok':True};action='profile_webhook_updated'
                    elif self.path=='/api/admin/user/webhook/test':
                        try:profiles.hooks.send({},f"[{target['username']}] Profile notification webhook test.",runtime.scheduler.token)
                        except Exception:return self.respond(503,{'error':'Profile test could not be delivered. Check the profile webhook or General logs setting.'})
                        result={'ok':True,'message':'Profile test delivered; any general-log copy is queued.'};action='profile_webhook_test'
                    elif self.path=='/api/admin/user/name':
                        result=accounts.set_name(target['username'],raw.get('display_name',''))
                        action='name_updated'
                    elif self.path=='/api/admin/user/password':
                        result=accounts.save_user(target['username'],raw.get('password'))
                        action='password_reset'
                    elif self.path=='/api/admin/user/logout':
                        accounts.revoke_sessions(target['username'])
                        result={'ok':True};action='sessions_revoked'
                    elif self.path=='/api/admin/user/automation':
                        paused=raw.get('paused')
                        if not isinstance(paused,bool):raise ValueError('Paused must be true or false.')
                        result=runtime.store.save_settings({**runtime.store.settings(),'paused':paused})
                        if not paused:
                            for course in runtime.store.classes():
                                if course['enabled']:runtime.browser.request_recheck(course['id'])
                        action='automation_paused' if paused else 'automation_resumed'
                    elif self.path=='/api/admin/classes/save':
                        course=raw.get('course')
                        if not isinstance(course,dict):raise ValueError('Supply a course object.')
                        ident=course.get('id')
                        if ident is not None and not isinstance(ident,str):raise ValueError('Invalid class ID.')
                        before=next((c for c in runtime.store.classes() if c['id']==ident),None)
                        result=runtime.store.save_class(course,ident)
                        if before is None or before['enabled']!=result['enabled']:
                            runtime.store.recheck_class(result['id'],now_utc())
                            runtime.browser.request_recheck(result['id'])
                        action='class_updated' if before else 'class_created';detail=f"{result['name']} ({result['id']})"
                    else:
                        return self.respond(404,{'error':'Not found'})
                    if action:profiles.audit(self.user['username'],target['username'],action,detail)
                elif self.path == '/api/recovery':
                    name = raw.get('name','')
                    kind = raw.get('kind')
                    if not isinstance(name,str) or not 1 <= len(name.strip()) <= 100 or any(ord(c)<32 for c in name):
                        raise ValueError('Enter your name (1–100 characters).')
                    if kind not in ('username','password'):
                        raise ValueError('Choose username or password recovery.')
                    if not profiles.hooks.request_url():
                        return self.respond(503,{'error':'Ask the administrator to configure User requests & feedback or General logs in Admin tools → General settings.'})
                    if not accounts.allow(('recovery',self.client_ip()),3,3600) or not accounts.allow(('recovery-global',),30,3600):
                        return self.respond(429,{'error':'Recovery request limit reached. Try again in an hour.'})
                    try:
                        profiles.hooks.request(f'Dashboard recovery request: {name.strip()} is requesting help with their {kind}. Verify their identity privately before changing account access.')
                    except Exception:
                        return self.respond(503,{'error':'The request could not be delivered. Try again later or contact the administrator.'})
                    result = {'ok':True,'message':'Your request was sent to the administrator. No account details have been disclosed.'}
                elif self.path=='/api/feedback':
                    message=raw.get('message','')
                    if not isinstance(message,str) or not message.strip() or len(message.encode('utf-16-le'))//2>1500:
                        raise ValueError('Enter feedback of 1–1,500 characters.')
                    if not profiles.hooks.request_url():return self.respond(503,{'error':'The administrator must configure User requests & feedback or General logs in Admin tools → General settings.'})
                    if not accounts.allow(('feedback',self.user['username']),5,3600):return self.respond(429,{'error':'Feedback limit reached. Try again in an hour.'})
                    name=self.user.get('display_name') or self.user['username']
                    try:profiles.hooks.request(f"Feedback from {name} ({self.user['username']}):\n{message.strip()}")
                    except Exception:return self.respond(503,{'error':'Feedback could not be delivered. Your text is still here; try again later or contact the administrator.'})
                    result={'ok':True,'message':'Feedback sent to the administrator.'}
                elif self.path == "/api/classes/save":
                    ident = raw.get("id")
                    if ident is not None and not isinstance(ident, str):
                        raise ValueError("Invalid class ID.")
                    before=next((c for c in store.classes() if c['id']==ident),None)
                    result = store.save_class(raw, ident)
                    if before is None or before['enabled']!=result['enabled']:
                        store.recheck_class(result['id'],now_utc())
                        if browser:
                            browser.request_recheck(result['id'])
                elif self.path == "/api/classes/delete":
                    store.delete_class(str(raw.get("id", "")))
                    result = {"ok": True}
                elif self.path == '/api/notifications':
                    return self.respond(403,{'error':'Webhook settings are managed in Admin tools under each profile.'})
                elif self.path == "/api/settings":
                    result = store.save_settings({**raw,'notifications_enabled':store.settings()['notifications_enabled']})
                elif self.path == "/api/places/search":
                    result = {"results": place_search.search(raw.get("query"))}
                elif self.path == "/api/browser/control":
                    if not browser:
                        raise ValueError("Browser service is not running.")
                    self.runtime.ensure_browser()
                    result = browser.submit(raw)
                elif self.path == "/api/test":
                    settings = store.settings()
                    if not profiles.hooks.available(scheduler.token):
                        raise ValueError("Ask the administrator to configure General logs or your profile webhook.")
                    if not settings["notifications_enabled"]:
                        raise ValueError("Ask the administrator to enable notification delivery for your profile.")
                    if settings["paused"]:
                        raise ValueError("Resume the scheduler before sending a test.")
                    store.add_event({"id": None, "name": "Notification test"}, "test-" + uuid.uuid4().hex, now_utc(), settings)
                    result = {"ok": True, "message": "Test queued; delivery status will appear in the activity log."}
                else:
                    return self.respond(404, {"error": "Not found"})
                self.respond(200, result)
            except (ValueError, TypeError, OverflowError, BrowserError) as exc:
                self.respond(400, {"error": str(exc)})
            except FutureTimeout:
                self.respond(503, {"error": "Browser busy. The requested action may still complete; inspect the browser before repeating it."})
            except Exception:
                LOG.exception("Request failed")
                self.respond(500, {"error": "Unable to save. Check the container logs."})
    return Handler


def main():
    root = Path(os.environ.get("DATA_DIR", "data"))
    with DataLock(root):
        run_server()


def run_server():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    origin = public_origin(os.environ.get("PUBLIC_URL", ""))
    proxies = trusted_proxies(os.environ.get("TRUSTED_PROXIES", ""))
    staging = os.environ.get("MIGRATION_MODE", "0")
    if staging not in ("0", "1"):
        raise SystemExit("MIGRATION_MODE must be 0 or 1.")
    maintenance = staging == "1"
    password = os.environ.get("DASHBOARD_PASSWORD", "")
    account_path = Path(os.environ.get('DATA_DIR','data')) / 'accounts.json'
    if not account_path.exists() and len(password) < 12:
        raise SystemExit('Set DASHBOARD_PASSWORD to at least 12 characters to create the initial admin account.')
    accounts = Accounts(account_path,password)
    admin_webhook = os.environ.get('ADMIN_DISCORD_WEBHOOK_URL','')
    if admin_webhook:
        validate_webhook(admin_webhook)
    store = Store(Path(os.environ.get("DATA_DIR", "data")) / "classcheck.sqlite3")
    webhook = os.environ.get("DISCORD_WEBHOOK_URL", "")
    if webhook:
        validate_webhook(webhook)
    scheduler = Scheduler(store, token=webhook)
    browser = BrowserService(store, Path(os.environ.get("DATA_DIR", "data")) / "browser-profile")
    if maintenance:
        browser.status = {"state":"idle", "message":"Migration staging: browser workers are disabled.", "manual_control":False}
        browser.auth_state = "idle"
    profiles=Profiles(Path(os.environ.get('DATA_DIR','data')),accounts,store,scheduler,browser,background=not maintenance,requests_webhook=admin_webhook)
    profiles.initialize()
    if not maintenance: profiles.for_user(next(u for u in accounts.list_users() if u['username']=='admin')).ensure_browser()

    server = ThreadingHTTPServer((os.environ.get("HOST", "0.0.0.0"), int(os.environ.get("PORT", "8080"))), make_handler(store, scheduler, password, browser, accounts, admin_webhook, profiles=profiles, public_url=origin, maintenance=maintenance, trusted_proxies=proxies))
    server.daemon_threads = True

    def shutdown(*_):
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    LOG.info("Dashboard listening on port %s; migration staging=%s", server.server_port, maintenance)
    try:
        server.serve_forever()
    finally:
        server.server_close()
        profiles.stop()


if __name__ == "__main__":
    main()
