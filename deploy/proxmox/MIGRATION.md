# Pi → Proxmox migration and rollback

Use [README.md](README.md) to prepare the ClassCheck CT, Docker, the source and image first. Build and run the isolated smoke check while the Pi is still serving. Configure the private firewall and Access-protected subdomain without enabling production on the ClassCheck CT. Pick a time outside a class meeting. **Do not run both schedulers.** A filesystem lock prevents two app processes on the same local volume, not two independent computers; the operational fencing below is required.

All commands use a root shell inside the relevant machine, obtained through SSH and `sudo -i` if needed. Replace Pi project paths, IPs and backup paths with your actual values. Keep archives, .env, database, cookies and profiles private. No Docker images, virtualenvs, Chromium binaries or /var/lib/docker contents are copied across CPU architectures.

## A. Prepare and make the cold source backup

1. On the Pi, note the current project directory and Compose invocation. For the supplied Pi deployment this is `~/classcheck/compose.yaml`; Docker service name is `classcheck`. Confirm the actual mounted data volume without displaying environment variables:

```sh
cd /ACTUAL/PI/PROJECT
docker compose -f compose.yaml ps
docker inspect -f '{{range .Mounts}}{{println .Destination .Name}}{{end}}' "$(docker compose -f compose.yaml ps -q classcheck)"
```

`/data` is the complete private state. It includes admin classcheck.sqlite3, accounts.json, auth-sessions.sqlite3, webhooks.json, webhook-delivery.sqlite3, notifications.json if present, browser-profile/, and users/<opaque-id>/ with all member databases/notifications/browser profiles. Copy the **entire volume**, not just one database. Optional date settings and notification counters survive as part of that state.

2. Copy only the new `deploy/proxmox/backup.sh` script to the Pi (from your PC or prepared CT) if the Pi does not have it yet. This does not require updating/running the new app on the Pi. Example from the ClassCheck CT:

```sh
scp /opt/classcheck/deploy/proxmox/backup.sh PI_USER@PI_IP:~/classcheck-backup.sh
```

3. In the actual Pi project directory, run the script as root, substituting the script path and a **new absolute backup directory**:

```sh
umask 077
sh /home/PI_USER/classcheck-backup.sh compose.yaml /root/classcheck-cutover-backup
```

It records the current image, sets the existing container restart policy to **no**, stops the app with 45 seconds for Chromium/SQLite shutdown, reads `/data` from the stopped container, and writes data.tar.gz plus env.private, a reference Compose file and SHA256SUMS with restrictive permissions. It intentionally leaves the Pi app **stopped**, even if backup fails. Check disk space and the command's exit status. Do not use compose down -v or delete the volume. Do not run `compose up` on the Pi after this point unless rolling back.

This temporary stop is necessary for a consistent SQLite/WAL and Chromium copy; it is not permanent decommissioning. The original deployment and volume remain available until the replacement is verified.

4. Check the backup and fence other startup paths on the Pi:

```sh
cd /root/classcheck-cutover-backup
sha256sum -c SHA256SUMS
cd /ACTUAL/PI/PROJECT
docker inspect -f '{{.State.Status}} {{.HostConfig.RestartPolicy.Name}}' "$(docker compose -f compose.yaml ps -aq classcheck)"
systemctl list-unit-files | grep -i classcheck || true
```

Expect `exited no`. If you created a systemd/cron/watchdog job that runs Compose, stop and disable that **specific identified job** and record how to restore it. Do not disable Docker globally if other Pi applications use it. For the strongest fence, power the Pi off after copying the backup, or block its iClicker/Discord egress while retaining rollback access. A stopped container with restart=no survives a Docker/Pi restart without automatically starting, unless an external job recreates it.

## B. Transfer secrets and data over SSH

From the Pi, as root (or through your private administrative transfer path):

```sh
scp -r /root/classcheck-cutover-backup root@CLASSCHECK_LXC_IP:/root/
```

If root SSH is intentionally disabled, use your existing sudo-capable account and move/chmod the files locally. Do not enable broad root access simply for transfer. Verify the SSH host key. SCP is encrypted; no third-party upload is involved.

On the ClassCheck CT:

```sh
chmod 700 /root/classcheck-cutover-backup
chmod 600 /root/classcheck-cutover-backup/*
cd /root/classcheck-cutover-backup
sha256sum -c SHA256SUMS
cd /opt/classcheck
cp /root/classcheck-cutover-backup/env.private .env
chmod 600 .env
nano .env
```

Preserve all secrets. Change DASHBOARD_BIND to the new CT IP, PUBLIC_URL to https://classcheck.example.com and **MIGRATION_MODE=1**. Keep the port at 8080 unless you also update the proxy/firewall. Do not reuse the Pi's old LAN IP. The copied DASHBOARD_PASSWORD is bootstrap-only; existing account hashes and remembered sessions come from the volume.

## C. Restore into an empty target volume

On the ClassCheck CT, ensure the new application has **never started against this volume**. If you already started it, stop it and retain that volume separately; choose a new volume name in the Proxmox Compose file and these commands. The restore script refuses to overwrite nonempty state.

```sh
cd /opt/classcheck
docker volume create classcheck_data
docker run --rm -i --network none --user 0 --read-only \
  --mount type=volume,source=classcheck_data,target=/data \
  --mount type=bind,source=/opt/classcheck/deploy/proxmox,target=/tools,readonly \
  --entrypoint python classcheck:local /tools/restore.py \
  < /root/classcheck-cutover-backup/data.tar.gz
docker compose --env-file .env -f deploy/proxmox/compose.yaml run --rm --no-deps \
  --entrypoint python classcheck -m app.storage --reset-browser-locks
```

Only restore your own trusted cold backup. The tar reader rejects traversal/device/escaping-link entries and skips stale browser host locks and the old process lock. It applies container UID/GID 10001 with private directory/file permissions. In an unprivileged LXC, host-side UIDs are mapped; perform ownership work **inside the CT/Docker helper**, not by guessing Proxmox host IDs. If a partial restore fails, preserve its volume for inspection and restore into a new empty volume; do not start it.

The storage check tests all restored `*.sqlite3` files with SQLite quick_check without launching browsers or workers. Copying all WAL/SHM files from a stopped volume is safe; never copy a live database with cp or omit WAL files while writes are active. Keep the original cold tar unchanged.

## D. Validate in staging, then activate

Start staging with the Proxmox README commands. Verify /healthz reports maintenance true; login through Access/HTTPS, inspect every account's class count, schedules, enabled/paused settings, timezones, activity and configured webhook flags. Verify remembered-login behavior; the new hostname requires a fresh dashboard login because the old Pi browser cookie is hostname-scoped. Persisted server-side tokens alone do not transfer a browser cookie to a new domain.

Keep Pi stopped/fenced. After read-only checks pass, set MIGRATION_MODE=0 and recreate the ClassCheck CT's app. Existing settings resume immediately, including due jobs and queued notifications; activate outside class times and inspect those settings first. Then use your private browser view to inspect iClicker, complete MFA if prompted, and perform the OPERATIONS.md acceptance checks. Send a webhook test intentionally through Admin tools. Do not claim attendance merely because a test clicked Join; wait for the existing positive check-in confirmation.

### ARM64 → AMD64 browser profile caveat

The image rebuilds native browser/driver packages; only user-data is restored. Chromium's Linux profile format is often portable, but cookies can depend on OS keyring/encryption state and browser versions. An existing school session may expire, fail to decrypt, or be rejected on a new machine/IP. Never promise cookie portability or copy passwords/keyring secrets from another service. The migrated dashboard and schedules work independently of a reusable school session.

If Chromium refuses a profile version or shows corruption: stop ClassCheck, keep the private backup and the failing target profile, and move **only the affected browser-profile directory** to a private sibling backup using a one-off offline helper. Let Chromium create a fresh profile and complete school SSO/MFA. Do not delete accounts.json, any SQLite database or the whole volume. Avoid downgrading Chromium against a newer written profile; test with the same/current browser first. Browser caches can stay in the cold backup; they need not be copied into a rebuilt clean profile.

## E. Commit and rollback

After successful checks, leave the Pi app stopped with restart=no and its external launcher disabled, retain its untouched volume and backup privately, and use the ClassCheck CT exclusively. Retire the Pi deployment only when satisfied. Keep a second private backup outside the Proxmox server.

If rollback is needed **before any production writes**: stop/fence the ClassCheck CT first, confirm its app is exited and restart policy no, then explicitly restart the unchanged Pi instance. Do not boot both with active schedulers. On the ClassCheck CT:

```sh
cd /opt/classcheck
docker update --restart=no "$(docker compose --env-file .env -f deploy/proxmox/compose.yaml ps -aq classcheck)"
docker compose --env-file .env -f deploy/proxmox/compose.yaml stop -t 45 classcheck
```

Then on the Pi, from its actual project directory:

```sh
docker compose -f compose.yaml up -d
```

Verify its restart policy and restore only the specific external launcher you previously disabled. Use the Pi's LAN dashboard again, or deliberately change the existing tunnel/Caddy origin to the Pi IP and update PUBLIC_URL if running v0.16. Do not remove Cloudflare Access to make rollback easier.

If the ClassCheck CT has received new classes, account resets, webhook edits or history, rolling back the untouched Pi **loses those changes**. First cold-back up the fenced target using backup.sh. Prefer repairing the target. For reverse data migration, restore that backup to a new empty Pi volume and the matching v0.16 code/image; validate in staging, expect possible Chromium version/cookie incompatibility, then activate only the Pi. Do not merge live SQLite files or run older code against an upgraded database without a verified compatibility path. Keep both backups and label which state you selected.
