# Class Check-in: recovered project context

Reviewed November 2, 2026 from the copied source, tests, and deployment guides. The original Codex conversation is unavailable. Deployment details below describe intended configuration, not verified server state.

## Purpose and current version

Version 0.19 is a private multi-user dashboard that schedules iClicker class joins or reminders. No classes are preinstalled; new classes start disabled and automatic joining defaults off. The school used for automatic campus sign-in comes from `ICLICKER_SCHOOL` in the server `.env`. See RELEASE_NOTES_v0.17.md for join/loading and location fixes RELEASE_NOTES_v0.18.md for cookie-banner dismissal and quiet HTTP logging, and RELEASE_NOTES_v0.19.md for the public-source cleanup.

## Code map

- `app/server.py`: standard-library threaded HTTP server, authenticated API, static pages, startup and shutdown. Entry point: `python -m app.server`.
- `app/core.py`: SQLite schema/migrations, schedule validation, timezone/DST handling, persisted randomized join plans, activity records, scheduler and Discord delivery.
- `app/browser.py`: direct W3C WebDriver client for matched Chromium/ChromeDriver, persistent single-tab browser, screenshot/input controls, campus SSO, authentication monitoring and join state machine.
- `app/accounts.py`: administrator-created accounts, PBKDF2 password hashes, 12-hour ordinary sessions and persisted 30-day remembered sessions, revocation and rate limits.
- `app/profiles.py`: independent SQLite stores, schedulers, browser profiles and notification configuration per account; admin audit log. Admin retains the original root data layout; members use `users/<opaque-profile-id>/`.
- `app/webhooks.py`: administrator-owned general/request destinations, per-profile routing, durable general-log copies and independent retry handling.
- `app/maps.py` and `app/map-picker.js`: Photon address search and OpenStreetMap picker for optional per-class browser geolocation overrides.
- `app/app.js`, `admin.js`, `browser.js` and accompanying HTML/CSS: dashboard, account administration and private browser viewer. Vanilla JavaScript, no frontend build step.
- `app/deployment.py`, `storage.py`, `smoke.py`: data-directory process lock, offline SQLite checks and isolated browser smoke test.

## Behavior to preserve

- The scheduler ticks every five seconds. Default first join is randomized 1–3 minutes before class and persisted across restarts. Later notification/retry slots occur at start, +5 minutes, then each minute until class end (or a custom shorter cutoff). A waiting selected course is also observed in place about once per worker loop, allowing a newly available Join button to trigger immediately.
- Joins require the intended course identity and a visible checked-in confirmation on the matching route. A click alone is not success. Intent is saved before clicking so ambiguous results can be reconciled.
- Enabling a class while automatic joining is enabled can check for an open session outside its saved schedule. Full join tests can also actually join.
- The browser stays on a confirmed class until its end or a recognized session-ended message. Screenshot viewing does not pause automation; manual control does, with a 15-minute timeout or explicit release.
- Authentication is checked at startup, hourly, and after 15 minutes of browser inactivity. Failures start minute recovery checks, capped at three error notifications per incident. Saved campus cookies may complete SSO; school credentials and MFA remain manual.
- Accounts have private browser sessions. Admin account/class tools do not grant access to another user's school browser.
- Webhook URLs are not returned to the browser. Profile messages route to personal destinations or general logs; general copies retry separately. Feedback and account-recovery requests go to administrators; recovery does not automatically reset credentials.

## Deployment and state

Docker packages Python with Debian Chromium/ChromeDriver. Root `compose.yaml` is the Pi route; `deploy/proxmox/compose.yaml` is the Proxmox route, with staging enabled by default. The guides describe a dedicated Debian 13 LXC, a proposed ClassCheck CT, and an existing Cloudflare tunnel in a separate LXC. Actual infrastructure and migration completion are unknown.

`PUBLIC_URL` sets the external origin and HTTPS cookie handling. `MIGRATION_MODE=1` disables background workers and rejects changes except login/logout. Never activate Pi and Proxmox schedulers simultaneously.

Source archives intentionally omit production `.env` and runtime state. The entire server `/data` volume contains accounts, schedules, event history, webhook configuration and authenticated browser profiles. Restoring source does not restore those records. `.preview-data` is not evidence of production state.

## Review environment

The copied `.venv` references a Python installation removed by the factory reset. The current system Python is 3.14 and initially lacked IANA timezone data. Review-only timezone data was installed into `.review-deps`; use that directory on `PYTHONPATH` for review tests. The initial familiarization did not change application behavior; v0.17 subsequently changes loading detection, in-place Join waiting and location/error diagnostics. The owner confirmed the active deployment is a Proxmox container. It has not been accessed or updated from this workspace.

All 186 Python tests passed after supplying timezone data and allowing local HTTP test access (49.665 seconds). The three Node checks cover browser control UI, map projection and session-end detection; they also passed. Full Python verification is recorded in `test-review.log`; Python 3.14 emitted resource-cleanup warnings in HTTP error fixtures. Real school SSO, Discord delivery and target Docker/Chromium behavior require separate live verification; fixture tests do not prove those integrations.

For v0.17, all 194 Python tests pass (`test-join-review.log`), as do four Node fixture/UI checks and the isolated real-headless-Chrome location test (`tests/test_headless_location.cjs`). The latter uses localhost and a temporary browser profile and verifies readback, changing the override, and denied permission. The production Chromium image and iClicker attendance acceptance remain unverified.

For v0.18 (November 7), all 200 Python tests passed (`test-v0.18.log`), with four Node fixture/UI checks and real-headless-Chrome checks also passing. Cookie banners are closed via recognizable X/Close controls, observed after navigation/delayed rendering and checked before browser interactions, including automatic sign-in. Accept buttons and unrelated MFA/password dialogs are left alone. Successful HTTP access logs moved from INFO to DEBUG; HTTP errors and protocol failures remain warnings. The production Proxmox container has not been updated from this workspace.

For v0.19 (December 2, 2026), personal data was removed so the source can be public: hard-coded course IDs, the school name, the seeded class schedule, hometown map defaults, the deployment domain and container IDs. User data (accounts, classes, browser profiles, webhooks, `.env`) lives only in the server's `/data` volume and `.env`. The source is on GitHub as `dylfis06/classcheck`.
