Right now only confirmed way this works is the Duo Mobile Authentication. Others will come later. Working on answering questions right now.

# Class Check-in

**v0.18 cookie and log fixes:** see [release notes](RELEASE_NOTES_v0.18.md). The private browser closes recognized cookie popups before actions and after page changes, including automatic sign-in recovery. Successful HTTP polling now logs at DEBUG; HTTP errors and application warnings remain visible.

**v0.17 join/loading fixes:** see [release notes](RELEASE_NOTES_v0.17.md). Waiting courses now stay open while the worker watches for Join; loading pages no longer produce false MFA instructions. The browser toolbar includes a no-click **Check location** diagnostic.

**v0.16: Pi and Proxmox.** For the dedicated Debian 13 LXC, start with [Proxmox installation](deploy/proxmox/README.md), then [safe Pi migration](deploy/proxmox/MIGRATION.md), [Cloudflare/Access setup](deploy/proxmox/CLOUDFLARE.md), and [operations](deploy/proxmox/OPERATIONS.md). The root Compose file remains compatible with the Pi; use the deployment-specific Compose file on Proxmox.

A private dashboard and scheduler for a Raspberry Pi 4B running 64-bit Raspberry Pi OS Lite. Runs in a single Docker container with persistent SQLite storage. The dashboard works from a phone or computer on your home network.

**Version 0.5 fixes live join confirmation: iClicker changes to `#/class/<course-id>` and displays “You’re checked in!” after a successful Join. The app recognizes that exact visible confirmation, keeps the class screen open, and records check history. The current retry cadence and notification cap are described below. Recovery edits the latest Discord status/warning and sends a separate success confirmation.**

## Included

- No classes are preinstalled; each account adds its own. New classes start disabled. Times follow each class's timezone, including daylight saving changes.
- Create, edit, delete, and enable individual class schedules; pause all schedules globally.
- Configure optional start/end dates, reminder lead time, late-run window, holidays, class links, and class timezones. Leave date limits blank for ongoing weekly schedules; either date can also be set on its own.
- Durable activity log and scheduler heartbeat. Up to 100 recent events displayed.
- Discord webhook notifications with a test button, three delivery attempts, and visible delivery status.
- A password-protected live browser view for school sign-in and MFA, with the Chromium profile persisted on the Pi.
- Startup attempts to reuse an authenticated iClicker session or complete the school SSO redirect with saved session cookies. No school password is stored or entered automatically.
- Sign-in is checked on startup and every hour, independently of class schedules. Signed-out or unverifiable browser sessions start a recovery incident with one-minute checks until sign-in is verified, with at most three error notifications per incident; recovery is confirmed explicitly and normal hourly monitoring resumes.
- Exact course URL and heading checks before clicking the real iClicker `#btnJoin` button. If the course overview URL is left blank, the app finds the course by its exact iClicker name and saves the verified URL.
- Each meeting gets a persisted random first-attempt time, by default 1–3 minutes before class. Turn randomization off for exact class-start joining, or adjust the range per class.
- Failed or unavailable joins recheck at class start, then five minutes after start, followed by quiet minute retries. Waiting course pages stay open while the browser worker watches for an eligible Join control. Retry until class ends is on by default; disabling it restores the shorter late-run window. An uncertain click is reconciled with the actual checked-in screen before any retry.
- The +5-minute check includes the warning if still unconfirmed. Only the first three checks can send failure notifications; later failures stay in Activity.
- Each class has an optional building/address search, clickable/keyboard-accessible map pin, coordinates, and browser location override. It starts off.
- Password-protected dashboard; webhook URLs are managed in Admin tools, bootstrapped from environment values and never returned to the browser.
- Non-root container, read-only application filesystem, persistent named data volume, health check, and automatic restart.

## Run on the Pi

Install Docker Engine and the Compose plugin using the [Docker Debian instructions for ARM64](https://docs.docker.com/engine/install/debian/). Docker's [Raspberry Pi instructions](https://docs.docker.com/engine/install/raspberry-pi-os/) direct 64-bit users to Debian ARM64 packages.

Copy this project to the Pi, then run from its directory:

```sh
cp .env.example .env
nano .env
```

Set `DASHBOARD_PASSWORD` to a unique password of at least 12 characters. Set `DASHBOARD_BIND` to your Pi's private LAN IP (find it with `hostname -I`). Set `DISCORD_WEBHOOK_URL` to your channel webhook if you want notifications. Keep `.env` private. Compose reads this file; direct Python execution does not.

```sh
docker compose up -d --build
docker compose ps
docker compose logs --tail=50 classcheck
```

Open `http://YOUR_PI_LAN_IP:8080` and sign in as `admin` with the dashboard password. Enable each class when ready. Optionally edit its date limits and holidays. Enable notifications under Settings, save, and send a test message.

To connect iClicker, use **Open sign-in browser**, then **Start school sign-in**. If `ICLICKER_SCHOOL` is set in `.env`, the app selects that school and opens the campus portal; otherwise choose your school yourself in the live view. Click a field in the live image and use **Type into the selected field** to enter text. Enter your school password only after selecting the password field. Use the Tab/Enter/arrow controls as needed and complete MFA yourself. The URL origin above the image identifies the site displayed. Once the Courses page appears, click **Finish & resume automation**. Back on the dashboard, turn on **Automatically join classes**, save Settings, and enable the desired class schedules.

The browser viewer opens in read-only Watch mode, which does not pause automatic joining. Take manual control, Start school sign-in, or Show courses explicitly pauses automatic joins for up to 15 minutes after the last interaction. Finish & resume releases the hold immediately. Merely watching the image does not renew the hold. The browser remains running even after the dashboard tab closes. Chromium saves its profile under `/data/browser-profile`; school passwords are not saved by the app or Chrome password manager. Protect the data volume as an authenticated browser profile.

For school sign-in from your PC, use an encrypted SSH tunnel or an HTTPS reverse proxy. With an SSH tunnel, leave `DASHBOARD_BIND=127.0.0.1` on the Pi and run this on your PC:

```powershell
ssh -N -L 8081:127.0.0.1:8080 PI_USER@PI_IP
```

Keep that terminal open, then visit `http://127.0.0.1:8081` to use the dashboard and sign-in view through the tunnel. Port 8081 avoids a conflict with the development preview on port 8080. If the Pi dashboard is bound to the Pi's LAN address instead, replace the destination `127.0.0.1` after `8081:` with that LAN address.

HTTP is intended for your trusted home network. For access across an untrusted network, use an HTTPS reverse proxy or a private VPN. Dashboard sign-in uses an HttpOnly, SameSite=Strict cookie; use HTTPS or an SSH tunnel to protect credentials and sessions in transit. The app is not configured for public internet exposure. If using a reverse proxy, preserve the incoming Host header so the dashboard's same-origin write checks work.

Changing `.env` requires `docker compose up -d --force-recreate`. Changes made through the dashboard take effect within about five seconds. Normal restarts preserve schedules, settings, and activity. `docker compose down` preserves the named volume; **`docker compose down -v` deletes it**.

## Scheduling behavior

The scheduler checks every five seconds. A reminder is due at class start minus the configured lead time. In reminder mode, the late-run window is measured from that reminder time. In automatic mode, the first join attempt is randomized within the class's early range (default 60–180 seconds before start, inclusive), unless randomization is off. A meeting's draw is saved in SQLite and reused after restarts; different meeting dates get separate draws. The job is queued early enough even if reminder lead time is zero. Actual execution can be delayed by browser loading, manual control, or outages. With Retry until class ends enabled (the default), the join deadline is the class end time. Otherwise it is the configured late-run window after class start. Existing live jobs that expired at the old short cutoff can resume after upgrading if the class is still in progress.

After an unsuccessful check or an unavailable browser, the next automatic check is scheduled 60 seconds later. The dashboard refresh is separate from the worker: a selected waiting course is observed about once per second so a newly available Join control can trigger immediately. Following an ambiguous click, the next check first looks for a joined-session indicator. It clicks again only if the configured course's Join button is visibly available and enabled. Checks stop at the join deadline or a confirmed join. Browser error recovery and manual sign-in remain available.

The first three checks occur once in the random early window, at class start, and five minutes after start. Failed checks may each notify once. Later minute retries stay quiet until success or the configured deadline; Activity continues recording results. The third check includes the late warning rather than generating an extra Discord post. A short custom retry window can end before the +5-minute check. Queueing a job does not send an additional message.

Each class can produce at most one scheduled event per local meeting date, including across restarts and schedule edits. Disabling a class or pausing the system suppresses class scheduling and class notification delivery; system sign-in alerts can still be delivered. Re-enabling within the late-run window can trigger today's reminder. Reminder deliveries retry after 30 and 60 seconds, stopping after three attempts. Pending notifications older than one hour expire. Removing or disabling a class cancels its pending notifications when delivery next runs. Network timeouts can cause duplicate Discord messages if Discord accepted a request before the connection failed; scheduled event creation itself is deduplicated.

The application uses IANA timezones per class. Nonexistent times during the spring daylight saving transition are skipped; repeated fall times use the first occurrence. Keep the Pi clock synchronized. Class end time is displayed; reminder and join timing are based on start time. The app records its intent before clicking Join. The visible “You’re checked in!” heading on the matching course/class route confirms a join. A click, disappearance of Join, or Leave button alone is not treated as confirmation. An unfamiliar class layout is reported as **unverified** and rechecked without navigating away from that class screen. The app does not answer questions or enter attendance codes.

## Per-class location

Edit a class and expand **Class location · map pin & browser override**. Search for a building/address and select a result, or drag/zoom the map and click a pin. Latitude/longitude can also be entered directly if maps are unavailable. Enable the override checkbox and save the class to apply it. Disabling it keeps the saved pin without reporting that location.

The worker uses Chromium's [geolocation override](https://chromedevtools.github.io/devtools-protocol/tot/Emulation/#method-setGeolocationOverride), with an origin-scoped location permission for `https://student.iclicker.com`. It applies the selected class's coordinates before navigation/joining, and clears an override for a class that has it turned off. Taking manual browser control or starting school login also clears it. It changes browser-reported coordinates; it does not change the Pi's IP address, GPS hardware, or the school's authentication requirements. Acceptance by iClicker has not been verified and is not guaranteed.

Map tiles load directly from OpenStreetMap under its [tile usage policy](https://operations.osmfoundation.org/policies/tiles/), with visible attribution, a valid origin referrer, normal browser caching, and no prefetch. Explicit address searches go to the [Photon service](https://github.com/komoot/photon#demo-server), which permits reasonable usage but offers no availability guarantee. Searches run only after clicking Search, are serialized/rate-limited to at most one per second, and cache up to 128 queries per server process. Query text and provider response bodies are not written to the app logs. Set `PHOTON_URL` in `.env` to switch to a different HTTPS Photon-compatible endpoint; recreate the container after changing it. Both services need internet access; manually entered coordinates do not.

Discord is notified when a job changes state, including sign-in required or browser unavailable. The activity row shows the latest state of each scheduled meeting. Each unsuccessful retry sends another progress update, even if the state is unchanged. Activity shows check counts, click-request counts, last-check times and recent check details.

Discord requests use the [official webhook payload](https://discord.com/developers/docs/resources/webhook#execute-webhook). Mentions are disabled so a class name cannot ping a server. Webhook failures are deliberately logged without secret URLs or provider response bodies.

## Run locally for development

Python 3.11 or later with IANA timezone data is sufficient for the dashboard and scheduler; no third-party Python packages are required. The browser service additionally requires matching `chromium` and `chromedriver` executables on PATH. The Docker image installs these together from Debian. Without them, the local dashboard shows Browser unavailable and reminder mode remains usable. On Windows, if timezone data is unavailable, install it with `python -m pip install tzdata`.

PowerShell:

```powershell
$env:DASHBOARD_PASSWORD = 'choose-a-unique-local-password'
$env:HOST = '127.0.0.1'
python -m app.server
```

Open `http://127.0.0.1:8080`. To send Discord notifications locally, also set the `DISCORD_WEBHOOK_URL` environment variable.

Run verification:

```sh
python -m unittest discover -s tests -v
node tests/test_map.cjs
```

## Update an existing Pi installation

Copy the updated `app/`, `Dockerfile`, and `compose.yaml` to the existing project directory on the Pi, preserving its `.env` and data volume. Then run:

```sh
sudo docker compose up -d --build
sudo docker compose logs --tail=50 classcheck
```

The browser-enabled image is larger than the first version, and the first build downloads Chromium. SQLite columns are migrated in place; existing schedules, settings and history are kept. Existing installations remain in reminder mode until you turn on automatic joining. No additional ports are exposed for Chromium or ChromeDriver. Chrome runs as the container's unprivileged user with its process sandbox disabled for Docker compatibility; the container retains its read-only filesystem, dropped capabilities, and private browser ports. Keep this container dedicated to iClicker and its campus authentication.

## Integration and verification

School: set `ICLICKER_SCHOOL` to the exact name in iClicker's institution list. Entry point: [iClicker Student](https://student.iclicker.com/#/login), then choose the school/campus sign-in option. The supplied class flow is joining the class without a location check, code, or question.

The browser uses Chromium's headless mode with a private screenshot-and-input view, so no desktop is needed on Raspberry Pi OS Lite. A single worker owns the persistent browser, serializes manual input and scheduled jobs, and resumes queued jobs after app restarts. Authentication cookies and browser storage remain in the profile on the Pi. Keeping the browser open or saving a profile cannot guarantee the school will keep a session valid. When a session expires, complete school sign-in and MFA again in the dashboard browser. Signing in to iClicker on your PC does not connect the independent Pi session.

Verified live on October 26, 2026: school selector, Microsoft campus redirect, authenticated course list, course overview links and exact headings, and the disabled `btnJoin` control outside class. On October 27, 2026, a class was joined live in the in-app browser. The post-Join route was `#/class/<course-id>` and the visible heading was “You're checked in!”. The production read-only detector was executed against that live page and returned checkedIn=true. This verifies the indicator, not a deployed Pi container or its WebDriver execution. Automated fixture tests cover successful/closed/expired sessions, exact course matching, manual MFA recovery, job persistence, notification transitions, and ambiguous click recovery. Container build, Pi ARM64 execution, and school MFA inside the container still require testing on the Pi; Docker is not installed on the development host. Treat the first live class as a supervised validation and review any unverified result in iClicker.

Version 0.3 retains existing class data, enables randomized early joining by default for classes without a previous preference, and leaves location overrides off. Already-created jobs keep their existing first-attempt timestamp; newly queued meetings use the new randomization settings. Current verification includes 156 Python tests plus map projection checks. Location overrides were tested at the driver-command level; the Pi container and iClicker's location acceptance still require live verification.


## Startup and hourly sign-in monitoring

When Chromium starts, the app first checks its saved iClicker session. If it is signed out, it automatically selects the `ICLICKER_SCHOOL` campus SSO flow (when configured) and waits briefly for saved school cookies to complete sign-in. Password/MFA/account-selection prompts still need the owner; the app does not store or type school passwords. It sends a warning if sign-in remains required, or a separate “could not verify” warning when the browser is unavailable.

A sign-in check runs every hour, even when class automation is off or all class schedules are paused. It uses the single managed tab: a confirmed checked-in screen is inspected without navigating it away; otherwise the same tab opens Courses. Preserving a checked-in screen uses its rendered authentication state rather than an independent server-backed probe. Checks are deferred while the owner has manual browser control. Finish & resume automation requests a fresh check immediately.

The dashboard shows the most recent check and its result. Signed-out/unavailable warnings appear in Activity and are sent to Discord when notifications are enabled and the webhook is configured. An unresolved error switches recovery checks to once per minute, with at most three error notifications per incident; checks then continue quietly. On verified recovery, the latest error is edited and a new confirmation is posted; healthy checks then return to the hourly interval without routine success messages. Per-class join warnings remain separate. A scheduler health check still does not prove a valid school login.

Fixture tests cover these behaviors, including preserving the current checked-in page without opening a probe tab and delivery of system alerts while class notifications are paused. Pi Chromium/campus SSO and the complete container deployment still require live verification.


## Retry diagnostics and Discord recovery (v0.5)

The live bug was a false negative: a successful Join navigates from the course overview to `#/class/<course-id>` and has no Leave button. Earlier versions kept reporting unverified and could navigate away on the next retry. The current worker checks the exact successful heading and course ID before refreshing or navigating. A verified class is kept open, as iClicker instructs, and no further Join clicks or page reloads are performed for that job.

A waiting course stays selected through subsequent checks; it is selected through Courses only when the browser is on another page. The worker finds one visible, enabled Join button/link, then re-resolves that same eligible control before clicking; a hidden duplicate element is not selected blindly. It waits up to 15 seconds for the checked-in marker. Browser action errors are recorded instead of being silently swallowed. Viewing the browser does not take manual control; deliberate manual control produces explicit hold updates rather than silently claiming a join attempt.

Checks continue until verified success or the retry deadline. Retry until class ends is enabled by default and can be disabled in the class editor to use the shorter grace window. At the deadline the final status explicitly says retries stopped without success. Each check and click-request count is persisted, and Activity exposes the last five check results. Pause/disable controls still suppress automated joins.

Discord delivery now uses the official webhook `wait=true` response to save message IDs. On success the latest status and any five-minute warning are edited to show recovery, and a separate confirmation is posted so the success can generate a new notification. If an old message was deleted, a new success post is sent instead. The app cannot automatically edit messages posted by versions before message IDs were saved; those get fresh resolution messages. No new bot token or environment variable is required.

Authentication errors get at most three notifications per incident; one-minute checks continue quietly until a fresh signed-in check succeeds, including after a restart. Recovery is confirmed separately from class check-in; being signed in alone does not claim a successful class join. While the owner is using manual control, auth recovery reports that it is waiting rather than interrupting password/MFA entry.


## Existing-session sign-in checks (v0.6)

Before starting campus sign-in, the browser checks whether iClicker already shows Courses, a course homepage, or a checked-in class. An authenticated page is left open, without starting SSO, clearing its location setting, or creating a new manual-control hold. A checked-in marker also counts when the class header is still loading. Visible login controls override an old course URL.

On browser startup, Chromium is asked to restore its previous session. The worker preserves a restored iClicker tab, preferring a checked-in class over a class homepage or Courses. Restoration depends on Chromium and the saved profile; it cannot guarantee that school authentication stays valid. If sign-in is required, the campus SSO flow still runs and password/MFA prompts remain manual. Hourly checks use the existing tab; they no longer open another tab.

Verification: 156 Python tests pass, including authenticated-page guards, delayed rendering, logged-out fallback, and restored-tab selection. JavaScript syntax and map projection checks pass. The new startup/restoration behavior still needs validation in the Pi container.


## Sign-in notification limit (v0.7)

Sign-in failures (including unavailable browser checks and waiting for manual control during recovery) produce at most three error notifications per unresolved incident. The count persists across restarts and includes warnings queued before this upgrade. After the limit, sign-in checks continue every minute without additional error messages. Verified recovery still edits the latest warning and sends one new confirmation, then resumes quiet hourly checks. A later, separate sign-in failure starts a new allowance of three. Class join warnings and retry notifications have their own existing behavior.


## Dashboard accounts, appearance, and resume checks (v0.8)

The browser Basic-auth popup has been replaced by /login. On the first upgraded startup, the existing DASHBOARD_PASSWORD initializes username admin in /data/accounts.json. The file contains usernames, roles, unique salts and PBKDF2-SHA256 hashes (600,000 iterations), not readable passwords. Future startups read that file; changing DASHBOARD_PASSWORD does not overwrite existing accounts. Admin tools → Manage accounts lets an administrator create a username or reset an existing password. Use username admin to reset the initial admin password. Password changes revoke that user's current sessions. Account names are case insensitive.

Accounts now have private schedules, activity, notification settings and persistent iClicker browser profiles. Only administrators can create accounts or access account administration. Public registration is disabled. Sign-out revokes the current browser token. Non-remembered sessions last at most 12 hours and end on server restart. Remembered browser sessions last 30 days across server restarts, unless signed out or the password is reset. Login requests are limited to 10 per IP per 15 minutes. The account file stays inside the existing named volume and is excluded from source archives. Back it up privately with the data volume; do not upload it to another conversation.

Forgot username and Forgot password open /recovery. The person enters their name and chooses which information they need. Configure User requests & feedback in Admin tools → General settings. When unset, General logs is the fallback; configure at least one of these destinations. Existing ADMIN_DISCORD_WEBHOOK_URL is an optional bootstrap value. No bot process or additional port is needed. Recovery sends only the name and request type; it does not reveal usernames or passwords or automatically reset accounts. Requests are limited to three per IP per hour and 30 globally per hour (limits reset on process restart). The administrator verifies the request privately and resets the password through the account form when appropriate. Recovery delivery errors are shown without logging webhook secrets.

Dark mode is available on the dashboard, browser viewer, login and recovery pages. It defaults to the browser's system preference and saves a manual choice in that browser. Signed-in status text is green. Shared UI descriptions no longer name specific courses or a campus; the underlying campus SSO integration and original schedule presets remain as previously configured.

Open sign-in browser navigates in the same tab; Back to dashboard returns without ending manual control. Finish & resume automation releases manual control and immediately runs the startup-style sign-in scan before queued class joins. It preserves an already signed-in or checked-in page, attempts the configured campus sign-in flow only when needed, and resets healthy monitoring to one hour. Hidden login controls no longer falsely classify an authenticated page as signed out. Unresolved errors continue minute checks subject to the existing maximum of three sign-in notifications per incident; verified recovery still confirms success. Class retry notifications remain separate.

Validation: 156 Python tests pass, including cookie login/logout, account-file reload and reset revocation, admin-only account management, recovery limits/delivery, resume rescan and hourly cadence. JavaScript syntax and map checks pass. The local browser exercised form login, logout, dark dashboard rendering, and same-tab browser navigation. Real Discord delivery and Pi ARM64 Chromium/Docker behavior still require validation on the Pi.


## Three-check cadence and manual Join clicks (v0.9)

For the default randomized schedule, each meeting has one persisted random early attempt (1–3 minutes before start), then a check at class start if needed, then a check five minutes after start. There are no additional attempts between those early/start/+5-minute slots. Later attempts continue once per minute until a verified join or the configured deadline, with no further class failure notifications. The first three checks can each send one failure alert; success can always notify. A queued-job message and separate five-minute warning are no longer posted. Pauses, manual-control holds, offline periods, and a shorter configured deadline can defer or prevent a slot; missed slots are not replayed as a burst. Disabling randomization starts at class start instead. Existing job history and timing survive restart; older jobs that already exceeded three checks remain quiet. Sign-in incidents still have their separate three-error-message limit.

Manual clicks that hit the enabled Join button (including its nested label) now use WebDriver's element-click command. Other buttons retain normal pointer input. The browser follows a newly opened iClicker tab after a Join click. Screenshot responses include the matching viewport dimensions, which the viewer uses for coordinate scaling instead of dimensions from a separately polled status. A manual Join click shows a delivery notice, not a claim of attendance; success still requires iClicker's checked-in marker for the matching course. Disabled or ambiguous Join controls are not force-clicked.

Validation covers the early/start/+5 schedule, quiet later retries across restarts, success notification after silence, unavailable-browser cadence, expiry, older-job timing, Join hit targeting, ordinary pointer controls, new session tabs, and disabled/ambiguous controls. 156 Python tests plus JavaScript syntax/map checks pass. The reported no-response Join case was not reproduced against live Pi Chromium in this workspace; the updated click path needs validation in that environment. No new environment variables, accounts, volumes or ports are required. Install v0.9 directly using the usual source extraction and docker compose up -d --build update.


## Courses-first joining, full test button, and cleanup (v0.10)

Manual control is a toggle: Take manual control changes to Stop manual control while active. Stop releases the hold, performs the startup-style authentication rescan, and keeps the viewer open. Finish & resume automation still rescans and returns to the dashboard.

Every new automated Join attempt now navigates to Courses, waits for it to load, finds a uniquely named visible course control, and clicks it through WebDriver. The exact configured name must match the course name in iClicker. After selection, the app verifies the course route and visible heading, including secondary headings, and saves the resolved overview URL. This replaces direct navigation to a stale URL and an h1-only heading check. An overview URL can be left blank for discovery. Duplicate names or an unverified page stop the attempt with an actionable error; the app does not choose an arbitrary course. Existing confirmed class screens are checked before navigation to avoid joining twice.

To test on the Pi after updating:

1. Create and start the test session in iClicker as appropriate for that test course.
2. Add or edit the intended class in this dashboard. Set Exact name in iClicker to its visible course name and enable the class. The saved overview URL is optional.
3. Stop manual control if it is active.
4. Click Run full join test on that class card, or select the class in the browser viewer and click Run full join test there.
5. Review Activity → Full test report. The one-time script checks authentication, opens Courses, selects/verifies the course, inspects Join, clicks it when enabled, and waits for the matching checked-in marker. It can run outside meeting hours even when scheduled automation is off; it does not enable scheduled automation. A click alone is a failure to confirm, not a passing result.

The test records each step and the outcome in SQLite. When a clicked Join remains unconfirmed, the report also captures visible iClicker error alerts and the browser's geolocation permission state. It never records passwords, cookies, network payloads or grades. Native browser permission prompts are not part of the live screenshot; a reported location problem requires reviewing that class's location configuration. A successful full test keeps the checked-in page open. An unsuccessful test returns to Courses if authentication is valid. It is intended for a test class and performs a real Join request.

For scheduled classes, the app keeps a confirmed session open until the configured class end time, then returns to Courses and clears its location override. Disabling the matching class also returns to Courses. Cleanup runs independently of the global scheduler switch and reconstructs end time from the persisted meeting record after restart. A short retry deadline does not prematurely close a confirmed ongoing class. Saved schedules, accounts, webhook configuration and browser profile remain in the existing volume.

Validation: 156 Python tests pass, including Courses-first card selection, stale/missing URL discovery, secondary headings, duplicate-name refusal, complete test outcomes, visible-error reporting, class-end cleanup and disabled-class cleanup. Node checks exercise the manual toggle, stopping without navigation, test-class selection, and failed-test notices; map checks and JavaScript syntax checks also pass. The reported live Pi Join failure still requires running this new diagnostic button against the user's active test class. This workspace has no working Pi Chromium session; do not claim a live test passed based only on fixtures. If the test does not confirm a join, share its Full test report with secrets removed.

No new environment variables, dependencies, volumes or exposed ports are required. Install v0.10 directly with the usual source extraction and docker compose up -d --build command. Keep .env and the named data volume; the new test-report column migrates automatically.


## Live toggles, retry button, single tab, and preserved check-in (v0.11)

A successful full join test now leaves the checked-in page open. Earlier test cleanup navigated back to Courses even after success, hiding the confirmed screen. The successful session is associated with the class in SQLite so disabling the class still returns to Courses after restart. Tests during the scheduled day retain the configured future end time; a successful after-hours test without a future end time stays open until the owner leaves it or disables the class. Scheduled classes retain their normal end-time cleanup.

The worker publishes screenshots at navigation and selection steps, after a Join click, and while waiting for confirmation. Previously it updated the cached screenshot only after the long test returned. The viewer therefore shows the page being used during the workflow, rather than appearing frozen until completion.

Each account’s managed Chromium session retains a single active tab. Startup closes extra restored tabs after selecting the appropriate session, iClicker window.open and blank-target links are routed into the current tab, and the worker removes extra site-created tabs while selecting the active destination. Authentication monitoring no longer creates a temporary probe tab. The dashboard browser viewer remains separate from Chromium but uses the same single managed page for screenshots and input.

Back to dashboard is now in the viewer header, above the introductory text. A Join current class button is enabled during manual control. For a saved enabled class, it runs the same Courses-first test/Join pipeline, keeps a successful checked-in screen open, and restores the manual-control hold afterward. This bypasses screenshot-coordinate targeting. Manual control and image clicks also apply the matching class's saved location settings; taking control previously cleared those settings, creating a difference from the successful test path. Unknown classes use the currently visible enabled Join control without guessing an identity or location.

Class enable/disable saves reconcile durable jobs immediately and wake the browser worker. Disable cancels pending retries and notifications and returns the matching page to Courses. Enable queues a fresh check for an ongoing scheduled meeting, including one whose earlier short retry window expired. Re-enabling before class restores a previously cancelled daily job at its planned time. With automatic joining on and the scheduler unpaused, enabling also checks for an instructor-opened session outside the saved meeting times; a closed session stays quiet, while a verified join can notify. Manual control defers those enabled-class checks until it is released. Pre-click and confirmation-loop checks stop further work when a class is disabled; an already-issued browser command must return before the worker can navigate away.

Refresh warnings & retry appears in Activity and in the viewer. It releases manual control, rescans authentication, queues fresh scheduled-class checks, and checks other enabled classes for an open session. If the browser is unavailable, it requests an immediate restart/check. Old warning history is retained; warnings resolve only when recovery or joining is actually verified. Failure-notification counters are not reset, so the existing three-message limits remain in effect. Global pause and automatic-joining settings continue to control class attempts.

Validation: 156 Python tests pass, including preservation after successful tests, single-tab adoption and authentication checks, live enable/disable reconciliation, re-enabling cancelled jobs, after-hours open-session checks, quiet closed-session checks, explicit retry behavior, and shared manual/test location settings. Node browser-control checks cover the toggle, manual Join and retry buttons, with syntax and map checks passing. The owner reported a successful live test; the new viewer, single-tab and manual-control behavior still require validation on the Pi. No new ports, environment variables or services are required; SQLite columns migrate automatically. Update directly to v0.11 using the usual source extraction and docker compose up -d --build command, preserving .env and the named data volume.


## Private accounts, Remember me, and early class endings (v0.12)

Existing admin credentials, classes, history, settings and iClicker cookies are preserved. The admin keeps the original /data/classcheck.sqlite3 and /data/browser-profile paths; files are not moved or recreated. accounts.json gains stable opaque profile IDs without changing password hashes. Any older non-admin accounts now receive their own empty private profile rather than inheriting the former shared admin data.

Public account creation is disabled. /register redirects to /login, and POST /api/register returns 403. Only an administrator can create an account using Admin tools; existing accounts are preserved. The existing admin account opens its personal dashboard normally; Admin tools links to the separate /admin dashboard for account creation/reset and basic scheduler/browser health. Regular users cannot access those admin endpoints. Resetting a password preserves the owner's data/profile ID and revokes all their dashboard sessions.

Each account has an independent SQLite store, scheduler, browser worker, Chromium cookie/storage directory, class enable/pause state, activity and notification settings. New members start with no classes. Browser screenshots and controls always resolve from the authenticated cookie; a profile_id or another person's class ID in a request cannot switch accounts. The administrator dashboard lists account names and health and now provides authorized class management. Other people's iClicker browser screens and cookies are not exposed through the admin tools. All accounts share one HTTP port and container volume, but each active user has one private browser tab.

Regular-user files live under /data/users/<opaque-profile-id>/. Only administrators can set profile webhooks and delivery switches under Admin tools → select a user → Profile webhook settings. DISCORD_WEBHOOK_URL bootstraps General logs for every profile. ADMIN_DISCORD_WEBHOOK_URL bootstraps requests; requests fall back to General logs. Saved UI configuration takes precedence over environment bootstrap values. No new environment variables, ports or Python dependencies are required. Per-account notifications.json files, browser profiles, account files and auth-sessions.sqlite3 must stay out of source uploads and shared diagnostics.

Remember me on this browser for 30 days uses a random HttpOnly, SameSite=Strict cookie, with Secure on HTTPS requests. The server persists only a SHA-256 digest of the token, its account and expiry in /data/auth-sessions.sqlite3. Remembered sessions survive app/Pi restarts. Leaving it unchecked uses a browser-session cookie with a maximum 12-hour server lifetime; those sessions are not persisted across server restarts. Signing out revokes this browser's token; resetting the password revokes all remembered and non-remembered tokens for that account. No password is stored in browser local storage. Browser session-restoration behavior can retain session cookies, so explicit Sign out is the reliable way to end access on a shared browser.

Opening a member's browser view starts that member's private Chromium process. Their configured automatic joining also starts it after an app restart. New idle profiles do not launch Chromium merely because an administrator creates an account. The admin browser continues starting at boot as before. Closing a dashboard or signing out does not delete the owner's iClicker cookies or stop their configured automation. School MFA and session expiration remain controlled by the school; saved profiles cannot guarantee indefinite sign-in. Each simultaneously active profile consumes Chromium memory, so validate concurrent use on the Pi 4B before enabling many accounts.

Early-end detection requires a previously confirmed session, an explicit visible iClicker ended/closed status, no checked-in marker or login prompt, and confirmation in a second scan at least five seconds later. Missing Join buttons or a loading page alone do not count. On confirmed early ending, the current run becomes session_ended, retries stop, the browser returns to Courses, and the location override clears. The weekly class remains enabled for the next scheduled meeting. It does not send a new error notification or disable the entire schedule. The detector's phrase coverage must be validated against the actual iClicker end screen on the Pi; it deliberately avoids inferring an early ending from an ambiguous page.

Validation: 156 Python tests pass. Tests cover cross-account class access, cookie-owner routing of screenshots and controls, rejecting profile/role spoofing, preserving admin credentials and profile paths, private webhook storage, profile persistence, remembered-token expiry/logout/reset, registration protections, and conservative early-end transitions. Node checks cover the actual end-detection script, existing browser controls, maps and JavaScript syntax. The local browser verified the remember-login form, separate admin dashboard and an ordinary member dashboard with no inherited admin classes. Concurrent live Pi Chromium/school SSO sessions and the actual early-end screen remain to be validated on the Pi.

Update directly to v0.12 using the normal source extraction and docker compose up -d --build command. Preserve .env and the entire named volume. Back up the volume privately before upgrading; it now contains all member databases, browser profiles and remembered-session hashes. The shareable source archive contains none of that runtime data.


## Admin user directory and class tools (v0.13)

Admin tools now has a searchable users list. Select a username to view its assigned name, account role, creation time (when recorded), last successful sign-in, class count, valid dashboard-session count, browser state and scheduler status. Names are optional display labels; they do not replace or change the username used to sign in. Older accounts may show Not recorded for historical timestamps. Assigning a name is reflected on the owner's personal dashboard after refresh/reload.

For the selected user, the administrator can add/edit classes, meeting days and times, timezone, optional semester dates, skipped dates, enable state, early-join range, reminder lead, retry settings and saved location coordinates. The selected username is shown in the editor. Saving uses the same server-side validation as the personal dashboard and writes only to that user's existing private database. Enable/disable changes trigger the owner's live script recheck; global pause and automatic-joining settings still apply. The admin editor does not switch into the other person's iClicker browser or expose school credentials. User browser controls remain cookie-owner scoped.

Password tools include a new-password field, Show new password toggle, Generate password button and Reset password action. Existing passwords cannot be viewed: only salted PBKDF2 hashes are stored, and password hashes/salts are never returned by the admin APIs. Generated or typed new passwords are not saved in browser storage and are cleared from the form after reset. Password resets preserve the account's name, role, classes, profile ID and iClicker cookie directory, and revoke its dashboard sessions. Use the separate Create account form for a new username; it rejects existing names instead of silently resetting them.

Sign out all dashboard sessions revokes remembered and ordinary dashboard tokens for the selected user without deleting their classes or iClicker cookies. Pause automation / Resume automation changes only that profile's scheduler pause state; it does not enable automatic joining if the owner left it off. The owner's dashboard can also resume their automation. These controls do not delete accounts or browser profiles.

Recent admin actions shows the last 50 account creations, name changes, password resets, session revocations, pause/resume operations and class edits. The audit table is stored in the original admin database. Records contain actor, target, action, timestamp and class identifiers/names where applicable; never password values, hashes, salts, cookies or webhook URLs. Only admin-authenticated requests can use the new /api/admin/* routes. Regular users remain limited to their own profiles, and providing another user's class ID under the wrong selected account is rejected.

Validation: 156 Python tests pass, including selected-user class updates, cross-user ID rejection, regular-user denial of every admin tool, name/profile preservation through resets, token revocation, automation pause isolation, duplicate-account protection and secret-free admin responses/audit entries. Existing browser controls, map and session-end checks and JavaScript syntax checks pass. The local browser verified user selection, class editor prefill, saving a fixture class and its audit entry. These tests do not claim a new live iClicker join or a deployed Pi container.

No new environment variables, dependencies, ports or volumes are needed. Install v0.13 directly with the usual source extraction and docker compose up -d --build command. Keep .env and the named volume; metadata and the admin audit table initialize automatically without changing existing credentials or profile paths. Back up the volume privately before upgrading.


## Admin-only accounts, webhook routing and feedback (v0.14)

Public sign-up is removed from the login page and blocked at the API. Only an administrator can create accounts. Existing accounts, password hashes, private classes, browser profiles and remembered sessions remain intact.

All webhook URLs and notification delivery switches are administrator-managed. Under Admin tools → select a user → Profile webhook settings, save a private destination, enable/disable delivery, or send a profile test. Blank URL fields preserve the saved value; use Remove to clear it. Regular users cannot change webhook destinations or delivery flags through the API.

Admin tools → General settings contains General logs and User requests & feedback. The old DISCORD_WEBHOOK_URL becomes General logs automatically. All successful outgoing profile/request/feedback messages and their edits are copied there, labeled with the originating account. Identical destinations receive one copy. This covers webhook messages, not every internal Activity entry; existing class and sign-in notification caps remain unchanged. Without a personal URL, enabled profile notifications go directly to General logs.

Recovery and feedback use User requests & feedback when configured, otherwise General logs. This resolves the previous missing ADMIN_DISCORD_WEBHOOK_URL setup when the existing general webhook is available. To use a separate channel, create its webhook through Discord Server Settings → Integrations → Create Webhook, select the text channel, copy its URL, paste it into User requests & feedback, Save global webhooks, then Test requests & feedback. The test should reach both channels. Never paste webhook URLs into chat. No bot process, new port or dependency is required. Configuration changes apply live.

Every signed-in user has Feedback: one large text box and Send feedback. Messages include the authenticated username and optional assigned name, use the requests destination, and are copied to General logs even if that profile’s ordinary class notifications are off. The limit is 1,500 browser characters (UTF-16 units), five submissions per account per hour. Failed submissions preserve the text. Recovery retains name/request-type fields, three requests per IP per hour and 30 globally; it requests administrator assistance without revealing or resetting credentials automatically.

Private /data/webhooks.json stores global destination secrets. Environment variables bootstrap initial values; once this file exists, saved configuration is authoritative. Existing per-profile notifications.json destinations remain intact. /data/webhook-delivery.sqlite3 stores general-copy message bodies, hashed destination identifiers and Discord message IDs, without webhook URL tokens. A successful primary send is never repeated merely because its general copy failed. Copies retry independently up to three attempts; General settings shows pending/failed counts and Retry failed log copies. Copies queued while General logs is absent remain pending until it is configured. Keep both files and the entire volume private; they are excluded from source packages.

Validation: 168 Python tests and the browser-control, map, session-end and JavaScript syntax checks pass. The v0.14 checks include signup rejection, admin-only configuration, protected delivery flags, recovery fallback/setup, feedback identity/limits, destination deduplication, independent copy retries and mirrored edits. UI verification uses isolated fixture accounts and mocked Discord destinations; real Discord delivery and Pi ARM64 Docker/Chromium still require verification after updating. Install directly from classcheck-pi-v0.14.tar.gz with the existing extraction and docker compose -f compose.yaml up -d --build instructions. Preserve .env and the named volume; no new ports, dependencies, services or volumes are needed.


## Proxmox and HTTPS deployment (v0.15)

The existing application is adapted without replacing its scheduling, per-account storage, authentication or browser workflows. Native AMD64/ARM64 builds use Debian-matched Chromium/ChromeDriver packages. Proxmox uses an unprivileged Debian 13 LXC with nesting/keyctl, persistent fixed-name Docker volume, private published port and the existing the tunnel LXC Cloudflare tunnel. There are no Cloudflare credentials in the application.

PUBLIC_URL fixes the expected external browser Origin and sets Secure login cookies even when a reverse proxy speaks HTTP internally. Client-supplied forwarded headers do not grant authentication or change this origin. Leave it empty for an unchanged LAN Pi deployment. MIGRATION_MODE=1 starts a read-only staging dashboard with no browser/scheduler/webhook workers and rejects all POST actions except dashboard login/logout. The Proxmox guide explicitly enables staging before restoring. The production/Pi default remains 0.

An OS-held data-directory lock prevents concurrent app processes using the same volume. It does not coordinate independent hosts: the cold-backup helper stops the original and disables its automatic restart, and the migration guide requires fencing Pi before activating Proxmox. Restore checks refuse nonempty volumes, filter unsafe archive paths and discard stale browser host locks. Offline SQLite checks and an isolated Chromium/PNG smoke command are included. Migration may still require school MFA because cookies are not guaranteed portable across versions or machines.

Validation: the 168 existing Python tests and seven deployment tests pass (175 total), together with browser-control, map, session-end and JavaScript syntax checks. Docker is unavailable in this Windows workspace: native image build/start, real Chromium preview, target volume recreation, Cloudflare Access, actual Discord and school SSO remain target acceptance steps documented in deploy/proxmox/OPERATIONS.md.


## Readable headers and idle authentication recovery (v0.16)

The signed-in username (and assigned name when present) appears at the far left of the dashboard, admin and browser headers at 20px. It stays visible on mobile. Buttons use at least 44px height, control text is 14px, input text is 16px, and secondary text is enlarged throughout the shared UI. Header rows and actions wrap rather than overflowing; a 390px mobile preview has no horizontal overflow.

After 15 minutes without browser commands, class navigation or an authentication check, the private browser checks an enabled course through the actual Courses/card flow without clicking Join. With no enabled classes it refreshes Courses instead; disabled courses are not selected. A confirmed checked-in screen is preserved, and manual control defers the check. Page screenshots and dashboard polling do not count as browser input. Healthy idle checks remain silent; normal hourly monitoring also remains active.

Startup, hourly, idle and recovery monitoring all attempt existing saved-session campus SSO when they detect logout. Visible login prompts observed after a healthy check advance the next authentication check instead of waiting an hour. If saved sign-in does not finish within the verification window, or remains at login/MFA, the app records the failure and sends its existing sign-in warning when that profile's notifications are enabled. School credentials/MFA remain manual. The existing three-error-notification cap per incident is preserved; minute recovery checks continue quietly afterward and verified recovery sends confirmation. No new ports, dependencies or environment variables are needed.

Validation uses fixture browser states for expiry, automatic SSO success/failure, manual deferral, course routing and checked-in preservation. Desktop/mobile layout was verified in a staging preview. Actual school expiry/SSO and notification delivery on the Pi/Proxmox still require live verification. Update using the existing deployment-specific Compose file, preserving .env and the full volume; Proxmox instructions remain in deploy/proxmox.

Validation for v0.16: 186 Python test cases pass across the full regression and focused authentication runs, plus Node browser-control, map and session-end checks and JavaScript syntax checks. The updated header was inspected at desktop size and 390px mobile width. School SSO/expiry and real Discord remain target-side checks.
