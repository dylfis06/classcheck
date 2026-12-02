# Operations, verification and troubleshooting

Commands run inside the ClassCheck CT as root from `/opt/classcheck`, unless noted. Use the Proxmox Compose file consistently. Source packages contain no private runtime data.

## Acceptance checklist and honest test status

The Windows development tests exercise existing accounts, per-user isolation, schedules, notification limits, recovery, Discord routing/edits, private browser controls, HTTPS Origin/cookie handling, staging action blocking, local process locking and offline SQLite checks. They do **not** demonstrate a working AMD64 Docker build, Proxmox nested Docker, live Chromium/SSO, real Discord delivery, or your Cloudflare policy. Run and record all of these checks on the target before retiring the Pi:

| Check | How / expected result |
|---|---|
| Native image build | `docker compose --env-file .env -f deploy/proxmox/compose.yaml build --pull`; no build errors; image architecture below matches host |
| Chromium/driver/PNG | Run `python -m app.smoke` in the image using README commands; PASS from two isolated launches |
| Consistent restored DBs | Run `python -m app.storage` in a one-off container while app is stopped; all SQLite quick_checks pass |
| HTTPS + Access | Unauthorized incognito challenged; authorized passes Access then app login; wrong app password denied |
| Sessions | Remember me, close/reopen browser, recreate app, sign in remains; logout/revocation/reset works as before |
| Private profiles | Existing names/classes/history visible; non-admin cannot read admin APIs or another browser; no signup |
| Preview + SSO | In production mode open personal browser view; PNG updates; input and same-tab navigation work; manually complete MFA if needed |
| Scheduling | Verify timezone/clock and saved times; enable a suitable test course, use existing full join test; require explicit check-in confirmation; disabled courses stop jobs |
| Discord | Admin test General, requests and profile; feedback and recovery arrive in request channel plus General; no duplicate if same URL |
| Data recreation | Run the persistence probe below; classes/settings/accounts remain after force-recreate and CT reboot |
| Source fence | Pi app exited, restart=no, external launcher disabled; no simultaneous joins or notification copies |
| Network | The tunnel LXC can reach origin; another LAN client cannot; no public forwarding or Docker/ChromeDriver listener |

Useful bounded evidence without environment secrets:

```sh
dpkg --print-architecture
docker image inspect classcheck:local --format '{{.Os}}/{{.Architecture}}'
docker compose --env-file .env -f deploy/proxmox/compose.yaml ps
docker compose --env-file .env -f deploy/proxmox/compose.yaml logs --tail=60 classcheck
```

Do not share logs containing user feedback or URLs/tokens; redact first. Never share docker inspect/config in full, .env, browser PNGs with personal information, private databases, profiles, recovery messages or backups.

### Persistence/restart probe

After safe cutover, preferably outside class time:

```sh
docker compose --env-file .env -f deploy/proxmox/compose.yaml exec -T classcheck \
  python -c "from pathlib import Path; Path('/data/.persistence-probe').write_text('classcheck-volume-survives')"
docker compose --env-file .env -f deploy/proxmox/compose.yaml up -d --force-recreate
docker compose --env-file .env -f deploy/proxmox/compose.yaml exec -T classcheck \
  python -c "from pathlib import Path; assert Path('/data/.persistence-probe').read_text() == 'classcheck-volume-survives'; print('Persistent volume verified')"
```

Also inspect real schedules, account login and configured hook flags after recreation. A probe alone does not validate every account. Reboot the ClassCheck CT once, verify Docker/app healthy and repeat the HTTPS/browser checks. Reboot the Proxmox host only during a planned host maintenance window and verify onboot/start ordering then; no host reboot has been performed by this package.

## Back up

Choose a new absolute private directory each time. A cold backup briefly stops automation and deliberately fences it:

```sh
cd /opt/classcheck
sh deploy/proxmox/backup.sh deploy/proxmox/compose.yaml /root/classcheck-backup-YYYYMMDD-HHMM
cd /root/classcheck-backup-YYYYMMDD-HHMM
sha256sum -c SHA256SUMS
```

The directory holds all /data, env.private and reference Compose; it contains credentials and session cookies. Keep mode 700/600, encrypt off-host copies using your existing backup system, store recovery keys separately, and test restores into an empty staging volume. An unencrypted tar is a private backup, not a shareable source archive. The script leaves the app stopped; after verifying the backup and confirming no other production instance is active:

```sh
cd /opt/classcheck
docker compose --env-file .env -f deploy/proxmox/compose.yaml up -d --force-recreate
```

Force-recreate restores the Compose restart policy after backup's explicit restart=no. `docker start` alone does not restore that policy. If MIGRATION_MODE=1, it restarts staging only; do not accidentally change it during ordinary backups.

Proxmox CT backups are useful in addition to application cold backups. Put the named volume on CT-managed storage included in your Proxmox backup policy. External bind mounts may be excluded; verify inclusion and restore behavior. Live snapshots alone are not this application's cold SQLite/Chromium backup procedure. Never copy /var/lib/docker directly between architectures.

## Restore

Stop/fence the currently active app first, retain its data volume and source version, and create a new empty Docker volume. Change the `classcheck_data` volume's `name:` in deploy/proxmox/compose.yaml to that new name, and use the same name in MIGRATION.md's restore helper command. Preserve the original volume as rollback; do not use `down -v`. Restore data.tar.gz using the supplied restore.py, copy env.private to .env privately, update host-specific IP/PUBLIC_URL, set MIGRATION_MODE=1, run storage checks, then inspect staging through HTTPS. Activate only after confirming all other instances are stopped. If metadata changed after the selected backup, those changes are absent after restore; select the backup deliberately.

## Update

1. Download/transfer a trusted new **source archive** to the CT. Keep its source version separately; never overwrite the private backup with a new source package.
2. Cold-back up using the procedure above, leaving the app stopped/fenced. Preserve .env and the volume. Source updates do not contain .env or runtime files.
3. Extract into /opt/classcheck (or a new directory while keeping the same fixed volume and correct .env), read release notes, set MIGRATION_MODE=1, and build/test before activating:

```sh
cd /opt/classcheck
tar -xzf /root/classcheck-NEXT-VERSION.tar.gz
docker compose --env-file .env -f deploy/proxmox/compose.yaml build --pull
docker compose --env-file .env -f deploy/proxmox/compose.yaml run --rm --no-deps --entrypoint python classcheck -m app.smoke
docker compose --env-file .env -f deploy/proxmox/compose.yaml up -d --force-recreate
```

4. Verify staging data, then set MIGRATION_MODE=0 and force-recreate once more. Check health, HTTPS, browser and notification settings. Do not use `docker volume prune` or remove the named volume as part of updating.
5. If rollback requires an older schema/browser, restore the pre-update cold data backup to a new volume with the matching older source/image. Do not downgrade application/browser binaries against the only copy of upgraded private state.

## Troubleshooting

| Symptom | Action |
|---|---|
| Docker fails inside LXC | Confirm unprivileged CT nesting/keyctl and current supported Proxmox/LXC/containerd/runc. Test hello-world before app. Review host and CT logs locally; do not use privileged/unconfined/AppArmor-off workarounds. Use a Debian VM if the host/storage combination cannot safely run nested Docker. |
| Overlay/storage driver error | Inspect `docker info --format '{{.Driver}}'`, storage support and free disk; do not force overlay on an unsupported backing filesystem. If no supported combination is available, use a VM. Do not move Docker's data-root with a running daemon or edit host storage blindly. |
| Permission denied /data | Restore using UID/GID 10001 inside Docker as documented. Existing Pi volumes already use this UID. Keep profiles private; no chmod 777. Check unprivileged CT mapping for external mounts. |
| Another process uses this data | Stop the other app container/process. The .classcheck.lock file can remain; the OS releases its lock on process exit. Deleting the filename while another process runs defeats the protection. |
| Health true but browser disabled | MIGRATION_MODE=1 intentionally has no workers. Validate restore, fence Pi, then switch to 0 and recreate. Staging health means dashboard ready, not active scheduler. |
| Health unhealthy | Inspect bounded logs, DB permissions/storage, scheduler errors and clock. Docker does not automatically restart on unhealthy alone. Restart after fixing cause; do not repeatedly destroy data. |
| Browser missing / driver mismatch | Use the supplied native image, not copied Pi binaries. Rebuild matched Debian chromium/chromium-driver packages together; run isolated smoke. No manual driver download is needed. |
| Browser startup failure / memory | Run smoke, inspect CT memory/swap and /tmp/free disk; reduce simultaneously active user browsers. Shared memory and tmpfs remain configured; Chromium uses the existing no-sandbox headless mode within the non-root, capability-dropped app container and unprivileged LXC. |
| Profile in use after migration | Stop all app processes; run offline storage --reset-browser-locks. It clears only SingletonLock/Socket/Cookie and DevToolsActivePort in known profile roots. Keep backup; never delete a live profile. |
| iClicker asks for MFA | Expected possible machine/IP/version change or expiry. Complete it manually in that user's browser view; do not copy plaintext school credentials or bypass MFA. |
| 502 from Cloudflare | Check tunnel LXC → ClassCheck CT health, native Caddy loopback listener or actual container-network address, firewall and the selected tunnel's service URL. |
| 403 on save / can't log in | Use HTTPS domain, exact PUBLIC_URL, matching Origin, preserved Host; do not log in over plain origin HTTP with Secure cookies. Keep X-App-Request headers; do not disable CSRF checks. |
| Access loop / signed out | Check Access policy, identity session and app cookie separately; neither replaces the other. Cloudflare may require reauthentication independently of remembered app sessions. |
| Preview stale | Bypass edge caching for entire hostname, keep no-store, check /api/browser/screen HTTP status, correct cookie account and worker state. No WebSocket is required. |
| Discord recovery not configured | Admin tools → General settings: configure requests/feedback or General fallback, Save and Test. Profile delivery flags are under selected users. Secrets in saved webhooks.json override env bootstrap. |
| Duplicate notifications/jobs | Immediately stop/fence one instance. Same-volume local lock cannot prevent independent Pi and CT copies. Do not reset existing notification caps to hide the issue. |
| New empty dashboard | Wrong volume or account. Stop app, inspect only mount name/destination, restore correct volume; never overwrite the original data. |

The API remains authenticated and profiles remain cookie-owner scoped. Cloudflare Access adds a network identity layer, not shared app administration. Dashboard passwords stay hashed; webhook URLs and Chromium cookies remain private in /data. Public registration stays disabled.
