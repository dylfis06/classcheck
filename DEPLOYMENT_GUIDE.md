# Class Check-in v0.18 — Pi deployment and Proxmox handoff

Upload **classcheck-v0.18.tar.gz** to another conversation or transfer it to the target using SCP. It contains the complete source, tests and deployment guides without runtime data or credentials. For the new **Debian 13 Proxmox LXC**, follow [deploy/proxmox/README.md](deploy/proxmox/README.md) from container creation through SSH installation, then [MIGRATION.md](deploy/proxmox/MIGRATION.md), [CLOUDFLARE.md](deploy/proxmox/CLOUDFLARE.md) and [OPERATIONS.md](deploy/proxmox/OPERATIONS.md). The following original guide remains the **Raspberry Pi** path. A local path cannot be accessed from another conversation unless uploaded.

No passwords, webhook tokens, school credentials, or API keys are included. Enter secrets privately on the Pi; do not paste `.env` or the browser profile into another conversation.

## 1. Source and current implementation

- Project: Class Check-in, version 0.18.
- Source archive: `classcheck-v0.18.tar.gz`, supplied alongside this guide.
- Original Windows directory: `C:\path\to\classcheck`.
- GitHub repository: **none configured or published**. The local Git repository has no remote URL. Do not invent a clone URL or assume there is a public image/release.
- Intended Pi project directory: `~/classcheck`.
- The archive contains full application source, deployment files, documentation, and tests. It excludes `.env`, runtime data, the authenticated browser profile, and Python caches.

Source layout:

```text
app/
  __init__.py
  server.py          # HTTP server, authentication, API, process startup
  accounts.py        # Hashed accounts, profile IDs and revocable remembered sessions
  profiles.py        # Private stores, schedulers, webhooks and Chromium per account
  webhooks.py       # Admin destinations and durable general-log copies
  admin.html
  admin.js
  login.html
  recovery.html
  auth.js
  theme.js
  core.py            # SQLite, schedules, randomized plans, Discord delivery/warnings
  browser.py         # Chromium/ChromeDriver client, persistent login and join jobs
  maps.py            # Photon building/address lookup
  index.html
  app.js
  style.css
  browser.html
  browser.js
  map-picker.js
tests/
  test_app.py
  test_accounts.py
  test_join_policy.py
  test_course_flow.py
  test_live_updates.py
  test_private_profiles.py
  test_admin_tools.py
  test_feedback_setup.py
  test_webhooks.py
  test_remember_and_end.py
  test_session_end.cjs
  test_browser_controls.cjs
  test_auth.py
  test_existing_session.py
  test_browser.py
  test_features.py
  test_retry_recovery.py
  test_map.cjs
Dockerfile
compose.yaml
.env.example
.dockerignore
.gitignore
README.md
```

The app provides a local dashboard, per-class schedules and switches, optional semester dates/holiday exclusions, school sign-in through an interactive browser view, persistent browser sessions, and Discord notifications. Each meeting can get one saved random first-attempt time, defaulting to 1–3 minutes early. Failed/unavailable joins recheck once per minute within the join window. A separate warning is queued after five minutes without a confirmed join. Each class also supports an optional map pin/browser geolocation override. At startup the app attempts saved-session campus SSO automatically; sign-in is rechecked hourly and warnings are queued if sign-in needs attention or cannot be verified.

New installations start with no classes, automatic joining off, and location overrides off. Semester dates are optional. Existing data is preserved when updating.

## 2. Target, dependencies, and ARM64 status

Target hardware: Raspberry Pi 4B, **64-bit Raspberry Pi OS Lite**, based on Debian Bookworm or Trixie. A desktop environment is unnecessary.

Verify the Pi before installing:

```bash
uname -m
dpkg --print-architecture
cat /etc/os-release
timedatectl status
df -h /
```

Expected architecture: `aarch64` from `uname`, and `arm64` from `dpkg`. A 64-bit CPU with a 32-bit OS does not meet this guide's target. Keep the Pi's clock synchronized; class scheduling uses IANA timezone data and follows Eastern daylight saving changes.

Host requirements:

- Docker Engine and Docker Compose plugin (`docker compose`, with a space).
- SSH for file transfer and the recommended encrypted dashboard tunnel.
- Internet access for image/package downloads, iClicker/campus authentication, Discord, address search, and map tiles.
- Enough free disk for the browser-enabled image, build layers, and browser profile. Chromium makes this larger than a minimal Python image; no measured minimum has been established for this project.

Container dependencies:

| Component | Source / purpose |
|---|---|
| Python 3.13 | `python:3.13-slim-bookworm` base image |
| Python standard library | HTTP server, SQLite, scheduling, JSON, HTTPS, WebDriver client; no pip requirements |
| `chromium` and `chromium-driver` | Installed together from Debian, avoiding separately downloaded/mismatched drivers |
| `tzdata` | IANA timezone database |
| `ca-certificates` | HTTPS trust store |
| `fonts-liberation` | Browser fonts |

There is no Flask, FastAPI, Selenium Python package, Playwright, Node runtime, npm build, Redis, or external SQL server requirement for production. The app talks directly to ChromeDriver using the W3C WebDriver protocol. Node.js is needed only for the optional map mathematics test.

ARM64 intent: build the image **on the Pi**, allowing Docker to select its native base-image architecture and Debian ARM64 browser packages. The supplied Compose file does not force `amd64` and requires no emulation. The Bookworm container can run on a supported newer Debian-based host; container and host releases need not match.

**Verification limit:** the source is intended for ARM64, but the container build and execution on a real Pi have not been verified. Local verification covered 156 Python tests, JavaScript syntax, map projection tests, and the address-search/map UI. Live class joining, school MFA inside the container, and iClicker's acceptance of a location override still need testing on the Pi.

## 3. Install Docker Engine and Compose

Skip installation if `sudo docker version` and `sudo docker compose version` already work. Docker directs 64-bit Raspberry Pi OS users to its Debian ARM64 packages. These commands follow the [official Debian installation guide](https://docs.docker.com/engine/install/debian/); see also Docker's [64-bit Raspberry Pi guidance](https://docs.docker.com/engine/install/raspberry-pi-os/).

For a fresh supported Pi OS installation, run on the Pi:

```bash
. /etc/os-release
classcheck_codename="$VERSION_CODENAME"
case "$classcheck_codename" in
  bookworm|trixie) ;;
  *) echo "Stop: check Docker support for this OS release before continuing."; exit 1 ;;
esac

if [ "$(dpkg --print-architecture)" != "arm64" ]; then
  echo "Stop: this guide requires a 64-bit ARM64 operating system."
  exit 1
fi

sudo apt-get update
sudo apt-get install -y ca-certificates curl openssh-server nano
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/debian/gpg -o /etc/apt/keyrings/docker.asc
sudo chmod a+r /etc/apt/keyrings/docker.asc

sudo tee /etc/apt/sources.list.d/docker.sources > /dev/null <<EOF
Types: deb
URIs: https://download.docker.com/linux/debian
Suites: $classcheck_codename
Components: stable
Architectures: arm64
Signed-By: /etc/apt/keyrings/docker.asc
EOF

sudo apt-get update
sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo systemctl enable --now docker
sudo systemctl enable --now ssh
sudo docker run --rm hello-world
sudo docker compose version
```

If an older/unofficial Docker installation causes package conflicts, inspect it and follow the official guide's conflicting-package instructions before proceeding. Do not indiscriminately remove an existing installation or its data. This guide consistently uses `sudo`; adding a user to the Docker group is unnecessary.

## 4. Transfer and extract the source

Replace `PI_USER` and `PI_IP` in the following commands with the Pi's actual Linux username and LAN IP. No default username is assumed. Run `hostname -I` on the Pi to find its addresses.

On the original Windows PC, in PowerShell:

```powershell
Set-Location "C:\path\to\classcheck"
scp .\classcheck-v0.18.tar.gz PI_USER@PI_IP:~/
ssh PI_USER@PI_IP
```

Or transfer the uploaded archive from another computer using its normal SCP client.

Then, on the Pi:

```bash
mkdir -p ~/classcheck
cd ~/classcheck
tar -xzf ~/classcheck-v0.18.tar.gz
ls app Dockerfile compose.yaml .env.example
```

Always use the same project directory when updating, so Compose continues using the existing project/volume. The archive contains source, not a prebuilt Windows or x86 image.

## 5. Required environment configuration

Prepare the private configuration on the Pi, preserving it if it already exists:

```bash
cd ~/classcheck
if [ ! -f .env ]; then
  cp .env.example .env
fi
chmod 600 .env
nano .env
```

Use this template. The secret fields are intentionally blank:

```dotenv
DASHBOARD_PASSWORD=
DASHBOARD_BIND=127.0.0.1
DASHBOARD_PORT=8080
DISCORD_WEBHOOK_URL=
PHOTON_URL=https://photon.komoot.io/api/
```

| Variable | Required? | Meaning |
|---|---|---|
| `DASHBOARD_PASSWORD` | Yes in Compose | Initial admin password (12–256 characters), used only when accounts.json does not exist. Later password changes use the dashboard account form. Keep the variable in .env for Compose compatibility. |
| `ADMIN_DISCORD_WEBHOOK_URL` | Optional | Bootstrap for requests/feedback; later edited in Admin tools. Requests fall back to General logs when unset. |
| `DASHBOARD_BIND` | Optional | Host interface for port publishing; defaults to loopback `127.0.0.1`. Use the Pi's private LAN IP for direct home-network access. |
| `DASHBOARD_PORT` | Optional | Published host port, default `8080`. Internal container port remains `8080`. |
| `DISCORD_WEBHOOK_URL` | Optional | Enter privately for Discord delivery. The complete webhook URL is a secret. No bot process or Discord client runs on the Pi. |
| `PUBLIC_URL` | Optional on Pi, set on Proxmox | External origin, e.g. https://classcheck.example.com. Fixed CSRF origin and Secure cookies; no arbitrary forwarded-header trust. |
| `TRUSTED_PROXIES` | Optional; set behind Cloudflare | Comma-separated proxy IPs/CIDR ranges allowed to report the visitor's address in `CF-Connecting-IP`, so sign-in limits apply per visitor. Ignored from any other address. |
| `ICLICKER_SCHOOL` | Optional | Exact school name in iClicker's institution list, for automatic campus sign-in. Empty means choose the school manually. |
| `MIGRATION_MODE` | Optional | 1 = staging with no workers or actions except login/logout. Default 0 preserves normal Pi operation. |
| `PHOTON_URL` | Optional | HTTPS Photon-compatible address-search endpoint; public default shown above. No API key is required for that default. |

In `.env`, wrap a locally entered secret in single quotes if it contains `$`, `#`, or spaces, to avoid Compose interpolation/comment surprises. No sample secret is provided here. Do not put school passwords or MFA codes in `.env`.

Other runtime variables are supplied by the Dockerfile or app defaults, not needed in `.env`: `DATA_DIR=/data`, `PORT=8080`, `HOST=0.0.0.0` inside the container, `HOME=/data`, `CHROMIUM_NO_SANDBOX=1`, `PYTHONUNBUFFERED=1`, and `PYTHONDONTWRITEBYTECODE=1`. Adding an arbitrary variable to `.env` alone does not inject it into the container; it must also be declared under Compose `environment`.

Class schedules, timezone preferences, automation switches, map coordinates, and notification enablement are configured through the dashboard and saved in SQLite.

## 6. Exact Dockerfile

The following is the Dockerfile included in the source archive:

```dockerfile
# Native AMD64 and ARM64: Debian supplies matched Chromium/ChromeDriver packages.
ARG PYTHON_IMAGE=python:3.13-slim-bookworm
FROM ${PYTHON_IMAGE}

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 DATA_DIR=/data PORT=8080
RUN apt-get update && apt-get install -y --no-install-recommends tzdata chromium chromium-driver ca-certificates fonts-liberation \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 classcheck \
    && useradd --uid 10001 --gid classcheck --no-create-home classcheck \
    && mkdir -p /data && chown classcheck:classcheck /data
WORKDIR /opt/classcheck
ENV HOME=/data CHROMIUM_NO_SANDBOX=1
COPY --chown=classcheck:classcheck app/ ./app/
USER classcheck
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:'+__import__('os').environ.get('PORT','8080')+'/healthz', timeout=3)"
CMD ["python", "-m", "app.server"]
```

The process runs as UID/GID `10001`. Chromium's own sandbox is disabled for compatibility with this container setup; the container retains non-root execution, dropped capabilities, a read-only application filesystem, and private browser/driver ports. No desktop display, VNC server, or Docker privileged mode is used.

## 7. Exact Compose configuration (`docker-compose.yml` / `compose.yaml`)

The archive names this file **`compose.yaml`**, a supported Docker Compose filename. The same YAML is valid as `docker-compose.yml`. All commands in this guide explicitly select `compose.yaml` to avoid ambiguity; do not create a divergent second configuration.

```yaml
services:
  classcheck:
    build: .
    init: true
    restart: unless-stopped
    ports:
      - "${DASHBOARD_BIND:-127.0.0.1}:${DASHBOARD_PORT:-8080}:8080"
    environment:
      PUBLIC_URL: ${PUBLIC_URL:-}
      MIGRATION_MODE: ${MIGRATION_MODE:-0}
      DASHBOARD_PASSWORD: ${DASHBOARD_PASSWORD:?Set DASHBOARD_PASSWORD in .env}
      ADMIN_DISCORD_WEBHOOK_URL: ${ADMIN_DISCORD_WEBHOOK_URL:-}
      DISCORD_WEBHOOK_URL: ${DISCORD_WEBHOOK_URL:-}
      PHOTON_URL: ${PHOTON_URL:-https://photon.komoot.io/api/}
      ICLICKER_SCHOOL: ${ICLICKER_SCHOOL:-}
      TRUSTED_PROXIES: ${TRUSTED_PROXIES:-}
    volumes:
      - classcheck_data:/data
    read_only: true
    shm_size: 256m
    tmpfs:
      - /tmp:size=256m,mode=1777
    cap_drop:
      - ALL
    security_opt:
      - no-new-privileges:true
    stop_grace_period: 45s
    logging:
      driver: json-file
      options:
        max-size: 5m
        max-file: "3"

volumes:
  classcheck_data:
```

To use the literal filename `docker-compose.yml` instead, rename `compose.yaml` to it before first deployment and replace `-f compose.yaml` with `-f docker-compose.yml` in **every** command below. Preserve that choice during updates.

## 8. Ports and storage

| Resource | Configuration |
|---|---|
| HTTP dashboard and API | Container TCP `8080`; published on `DASHBOARD_BIND:DASHBOARD_PORT` |
| Health check | `/healthz` on container port `8080`; tests scheduler health, not live school authentication |
| SSH tunnel | Uses the Pi's SSH service, usually TCP `22`; not part of the container |
| ChromeDriver | Dynamically selected local-only port inside the container; never published |
| Browser display | Headless Chromium, viewed through the authenticated HTTP dashboard; no VNC/CDP port published |
| Persistent storage | Compose named volume `classcheck_data` mounted at `/data` |
| Database | `/data/classcheck.sqlite3`, including related SQLite WAL/SHM files while running |
| Dashboard accounts | `/data/accounts.json`: usernames, roles and salted PBKDF2-SHA256 password hashes; never serve or share this file |
| Admin browser profile | `/data/browser-profile`, preserved in place from previous releases |
| Member profile data | `/data/users/<opaque-profile-id>/classcheck.sqlite3`, `browser-profile/`, and private `notifications.json` |
| Remembered dashboard sessions | `/data/auth-sessions.sqlite3`, containing token hashes and expiry times |
| Chromium home/config | Under `/data`, also preserved in the volume |
| Temporary files | `/tmp`, 256 MiB tmpfs; discarded when container is removed |
| Shared memory | `/dev/shm`, 256 MiB allocation |
| Container logs | Rotated at 5 MiB per file, maximum three files |

With the default directory/project name, Docker usually names the actual volume `classcheck_classcheck_data`; Compose prefixes the logical name with its project name. Do not hardcode that physical volume name for migration unless verified with Docker.

Normal rebuilds, restarts, and `docker compose down` preserve the named data volume. **Do not run `down -v` or prune volumes if you want to preserve schedules and login state.** Protect volume backups: they contain an authenticated browser profile even though the app does not save school passwords.

The container needs outbound HTTPS for iClicker and its campus identity/MFA providers, Discord, and Photon. The user's dashboard browser loads map tiles from `tile.openstreetmap.org`. Builds also need Docker registry and Debian package repository access.

## 9. Build, start, and validate on the Pi

After privately filling the required configuration:

```bash
cd ~/classcheck
sudo docker compose -f compose.yaml build --pull
sudo docker compose -f compose.yaml up -d
sudo docker compose -f compose.yaml ps
sudo docker compose -f compose.yaml logs --tail=50 classcheck
```

Verify architecture and health without displaying secrets:

```bash
sudo docker compose -f compose.yaml exec -T classcheck uname -m
sudo docker compose -f compose.yaml exec -T classcheck chromium --version
sudo docker compose -f compose.yaml exec -T classcheck chromedriver --version
sudo docker compose -f compose.yaml exec -T classcheck python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=5).read().decode())"
```

Expected: `aarch64`, matching browser/driver release families, and a health response containing `"ok": true`. Health may take a few seconds to become ready. A healthy scheduler does not guarantee the browser is signed in; check the dashboard's browser status separately.

## 10. Open the dashboard and connect iClicker

For the default loopback binding, open a second PowerShell/terminal window on the PC:

```powershell
ssh -N -L 8081:127.0.0.1:8080 PI_USER@PI_IP
```

Keep that SSH session open and visit **http://127.0.0.1:8081** in the PC browser. Port `8081` avoids conflict with a local development preview on port `8080`. Log in as `admin` using the password set privately on the Pi.

Inside the dashboard:

1. Open **Open sign-in browser**.
2. Choose **Start school sign-in**. If `ICLICKER_SCHOOL` is set, the app selects that school at iClicker Student and opens the campus sign-in flow; otherwise choose it in the live view.
3. Enter credentials and complete MFA yourself in that browser view. Click the intended field in the image, then use its text/key controls.
4. Once the Courses page is available, select **Finish & resume automation**.
5. Edit class settings as desired. Enter the exact visible course name. The Courses-first flow discovers and saves the actual overview URL; verify any prefilled details against the account signed in on the Pi.
6. Turn on **Automatically join classes**, save Settings, and enable the desired class schedules.
7. In Admin tools, select the profile, configure its optional webhook and enable notification delivery. Configure General settings and use the test buttons. Check the channels and Activity delivery status.

The viewer opens in Watch mode, which does not pause joins. Explicit manual browser control holds automatic joins until released, or until 15 minutes after the last interaction. The browser/profile remains on the Pi when the laptop or dashboard closes. An expired school session still requires sign-in/MFA again; a persisted profile cannot guarantee indefinite access. Signing in on a PC does not transfer its session to the Pi.

For direct access from home Wi-Fi, set `DASHBOARD_BIND` to the Pi's private LAN address, recreate the container, and visit `http://PI_IP:8080`. An SSH tunnel or HTTPS reverse proxy is preferable when entering school credentials; direct HTTP does not encrypt the browser-to-Pi connection. If binding to a LAN address, the tunnel destination after `8081:` must use that address rather than `127.0.0.1`. Keep this service private; no router port-forwarding is required.

Location overrides must be explicitly enabled per class after choosing a pin or coordinates. They modify browser-reported geolocation only; they do not change network/IP location or bypass school authentication. Acceptance by iClicker is unverified. Missing map service access does not prevent direct coordinate entry.

## 11. Discord setup

Create a webhook in Discord Server Settings → Integrations → Create Webhook, choose the channel and copy its URL. Paste it privately into Admin tools → General settings → User requests & feedback, save, and press Test requests & feedback. Configure General logs there too; the previous DISCORD_WEBHOOK_URL is preserved automatically. Profile destinations and delivery switches are under each selected user. [Official Discord setup guide](https://support.discord.com/hc/en-us/articles/228383668-Intro-to-Webhooks). The Pi sends outbound HTTPS requests to Discord; the webhook endpoint is hosted by Discord. No inbound webhook listener, extra open port, bot token, or separate service is needed.

After changing `.env`:

```bash
cd ~/classcheck
sudo docker compose -f compose.yaml up -d --force-recreate
```

Do not share the webhook URL. Avoid posting output from `docker inspect` or `docker compose config`, because they may include environment secrets. Logs intentionally avoid printing the webhook URL or provider response bodies.

## 12. Updates, backups, and optional tests

For an update, transfer the new source archive, extract into the **same** directory, preserve `.env`, then rebuild/recreate as in section 9. Database migrations run in place. Keep the same Compose project identity so the existing named volume is reused.

For a consistent local backup of all persistent data, on the Pi:

```bash
cd ~/classcheck
classcheck_backup_dir="$HOME/classcheck-backups/$(date +%Y%m%d-%H%M%S)"
mkdir -p "$classcheck_backup_dir"
chmod 700 "$classcheck_backup_dir"
sudo docker compose -f compose.yaml stop classcheck
sudo docker compose -f compose.yaml cp classcheck:/data "$classcheck_backup_dir/data"
sudo docker compose -f compose.yaml start classcheck
sudo chmod -R go-rwx "$classcheck_backup_dir"
```

Back up `.env` separately using a private method. Do not upload it or these data backups to another chat. The backup commands assume the service container has already been created.

Optional source verification on the Pi:

```bash
sudo apt-get install -y python3 tzdata nodejs
cd ~/classcheck
python3 -m unittest discover -s tests -v
node tests/test_map.cjs
```

These tests use browser fixtures and mocked Discord delivery; they do not submit real attendance. Node is only for the map projection test, not application startup. The Docker image intentionally excludes tests through `.dockerignore`.

## 13. Troubleshooting and handoff limits

| Symptom | Check |
|---|---|
| Compose reports missing required variable | Privately set `DASHBOARD_PASSWORD` in `.env`; run from the project directory. |
| Container exits immediately | Password must contain at least 12 characters; a configured webhook must be a valid Discord HTTPS webhook URL. Inspect bounded logs. |
| Dashboard unreachable | With loopback binding, use the SSH tunnel. Check host port, selected LAN IP, container status, and port conflicts. |
| Browser unavailable | Verify Chromium/ChromeDriver versions, available memory/storage, and that the updated Docker image was rebuilt. Scheduler health alone is insufficient. |
| Browser profile cannot be opened | Confirm `/data` volume permissions allow UID `10001`; do not run two containers against the same browser profile. |
| Sign-in required | Open the Pi browser view and complete school authentication/MFA, then release manual control. |
| No join attempt | Check global pause, automatic-join switch, class enablement, timezone, optional date bounds/skip dates, and manual-control hold. |
| Waiting/unverified result | Check the actual class page. The application only clicks a visible, enabled Join button on the configured course. A joined-session indicator may differ from the expected layout. |
| Discord warning only in Activity | In Admin tools, configure General logs or a profile webhook, enable that profile’s delivery, and send a test. |
| Map/search unavailable | Check internet/DNS/HTTPS access and `PHOTON_URL`. Manual coordinates remain available. |

For the next ChatGPT conversation: use the attached source archive as the implementation reference. Do not assume GitHub hosting, an existing Pi deployment, an active MFA session, a working ARM64 build, or verified location acceptance. First establish the Pi's OS/architecture and deployment state, preserve its private configuration/volume, build natively, verify the browser, and supervise the first real class join. Request diagnostic outputs with secrets redacted; never ask the user to paste school passwords, MFA codes, `.env`, webhook URLs, or the authenticated browser profile.



## 14. Startup sign-in and hourly checks (v0.5)

No new environment variables or services are required. Keep the existing named volume: it holds the browser profile needed for automatic session reuse. On every Chromium/app start, the app checks the saved iClicker session and, if signed out, automatically opens the campus SSO flow for `ICLICKER_SCHOOL` (when set). Saved identity-provider cookies may complete the login; password, MFA, and account-selection prompts remain manual.

Hourly checks use the single managed tab. A confirmed class page is inspected without replacement; otherwise Courses is opened in the same tab. Preserving an active checked-in page verifies its rendered state, rather than performing an independent server-backed probe. Manual browser control defers hourly checks; Finish & resume requests a new check. Checks run independently of the automatic-join switch and class pause controls.

Warnings are system Activity entries and use the existing Discord webhook when notifications are enabled. System alerts can still be delivered while class macros are paused. Unresolved sign-in errors switch to one-minute recovery checks, with at most three error notifications per incident; checks then continue quietly. Verified recovery edits the latest error and sends a separate confirmation, then normal hourly monitoring resumes. Incidents persist across restarts; healthy hourly checks remain quiet. Browser failures are reported as unverifiable status rather than falsely asserting that the account is signed out. The dashboard shows the most recent check timestamp and status.

The current source/test suite contains 156 passing Python tests plus the existing JavaScript/map checks. These are fixture tests; saved-cookie SSO inside Chromium on the Pi still needs a live validation. Do not claim password/MFA automation or guaranteed persistent authentication.


## 15. Verified Join/retry and recovery behavior (v0.5)

A live class join was inspected on October 27, 2026. iClicker navigated to `#/class/<course-id>` and displayed “You're checked in!”. The production read-only detector returned checkedIn=true on that real page. Prior versions incorrectly looked for a Leave button on the old course route. This fix verifies the actual checked-in heading for the configured course and leaves that class screen open until its scheduled end or the class is disabled. A click alone is never reported as successful.

Waiting jobs go through Courses and select the matching course again before subsequent attempts to initialize page state and avoid stale controls. The worker selects the unique visible/enabled Join control and records check count, click requests and recent outcomes. Browser command errors are logged in Activity and retried rather than silently disappearing. Merely opening the viewer no longer takes manual control. Explicit manual control still pauses clicking and is reported as a hold.

Retry until class ends is enabled by default. The shorter configured grace window applies only when that option is disabled. Existing live jobs that expired at the old cutoff may resume after the update while the class remains in progress. At the retry deadline, the program explicitly reports that it stopped without success; it does not send a false recovery confirmation.

Only the first three class checks can send failure notifications; later minute checks stay quiet until confirmed success. When a join is positively verified, the latest Discord status (and a legacy warning, if present) are edited to resolved/success, and a separate success message is posted. Message IDs are now persisted from webhook wait=true responses; deleted messages fall back to a new success post. Earlier-version posts without saved IDs cannot be auto-edited, but new resolution messages are sent. No additional API key, bot token, environment variable, container port, or service is needed.

The source has 156 passing Python tests plus JavaScript/map checks. Watch mode was exercised in the actual viewer against a controlled local fixture and sent zero manual-control requests until the button was explicitly clicked. Discord edit/recovery flows were tested with mocked webhook responses; the real webhook and complete Pi Docker/WebDriver deployment still need validation after updating. The live class confirmation was observed in the in-app browser, not by claiming an untested Pi execution was successful.


## 16. Existing-session protection (v0.6)

Every request to begin campus sign-in first inspects the current browser page. Courses, a course homepage, and an already checked-in class are recognized as signed in. In those cases, the app skips SSO and leaves the page, location setting, and manual-control timer alone. It allows briefly for a loading page to render; visible login controls take precedence over a stale course URL.

Chromium startup now requests previous-session restoration and selects an existing iClicker tab before opening Courses. A checked-in class has priority, followed by a class screen, a course homepage, then Courses. The app does not deliberately navigate a recognized restored class page away. Saved tabs and authentication are subject to Chromium and school session policies; an expired session still starts campus SSO, with manual password/MFA entry as needed. Hourly checks now use the existing tab, preserving a checked-in page.

The source has 156 passing Python tests, including the new test_existing_session.py cases, plus JavaScript syntax and map checks. Live Chromium session restoration in the Pi Docker container remains unverified. Install v0.6 directly; earlier archives are not prerequisites. Existing .env and the classcheck_data volume are retained by the usual docker compose up -d --build update.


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

Validation: 168 Python tests and the browser-control, map, session-end and JavaScript syntax checks pass. The v0.14 checks include signup rejection, admin-only configuration, protected delivery flags, recovery fallback/setup, feedback identity/limits, destination deduplication, independent copy retries and mirrored edits. UI verification uses isolated fixture accounts and mocked Discord destinations; real Discord delivery and Pi ARM64 Docker/Chromium still require verification after updating. Install directly from classcheck-v0.18.tar.gz with the existing extraction and docker compose -f compose.yaml up -d --build instructions. Preserve .env and the named volume; no new ports, dependencies, services or volumes are needed.


## v0.15 Proxmox deployment additions

See the four guides in deploy/proxmox. The source includes native multi-architecture Docker builds, HTTPS public-origin configuration, migration staging, local data locking, isolated browser smoke checks and offline restore verification. 175 Python tests pass, with existing Node checks. Actual Linux AMD64/Docker/Chromium, Cloudflare and live service acceptance checks must be run on the target; this Windows workspace cannot certify them. Existing Pi storage and root Compose naming are preserved.


## Readable headers and idle authentication recovery (v0.16)

The signed-in username (and assigned name when present) appears at the far left of the dashboard, admin and browser headers at 20px. It stays visible on mobile. Buttons use at least 44px height, control text is 14px, input text is 16px, and secondary text is enlarged throughout the shared UI. Header rows and actions wrap rather than overflowing; a 390px mobile preview has no horizontal overflow.

After 15 minutes without browser commands, class navigation or an authentication check, the private browser checks an enabled course through the actual Courses/card flow without clicking Join. With no enabled classes it refreshes Courses instead; disabled courses are not selected. A confirmed checked-in screen is preserved, and manual control defers the check. Page screenshots and dashboard polling do not count as browser input. Healthy idle checks remain silent; normal hourly monitoring also remains active.

Startup, hourly, idle and recovery monitoring all attempt existing saved-session campus SSO when they detect logout. Visible login prompts observed after a healthy check advance the next authentication check instead of waiting an hour. If saved sign-in does not finish within the verification window, or remains at login/MFA, the app records the failure and sends its existing sign-in warning when that profile's notifications are enabled. School credentials/MFA remain manual. The existing three-error-notification cap per incident is preserved; minute recovery checks continue quietly afterward and verified recovery sends confirmation. No new ports, dependencies or environment variables are needed.

Validation uses fixture browser states for expiry, automatic SSO success/failure, manual deferral, course routing and checked-in preservation. Desktop/mobile layout was verified in a staging preview. Actual school expiry/SSO and notification delivery on the Pi/Proxmox still require live verification. Update using the existing deployment-specific Compose file, preserving .env and the full volume; Proxmox instructions remain in deploy/proxmox.

Validation for v0.16: 186 Python test cases pass across the full regression and focused authentication runs, plus Node browser-control, map and session-end checks and JavaScript syntax checks. The updated header was inspected at desktop size and 390px mobile width. School SSO/expiry and real Discord remain target-side checks.
