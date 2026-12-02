# ClassCheck v0.15

Start here: [Proxmox installation](deploy/proxmox/README.md). It walks through the Proxmox GUI, a Debian 13 CT, Docker installation via SSH, native image build, private networking, staging and activation.

- Existing application and Pi root Compose architecture preserved; native AMD64/ARM64 Dockerfile uses matched Debian Chromium/ChromeDriver.
- Dedicated deploy/proxmox Compose file: persistent classcheck_data volume, non-root read-only app, private port, restart policy and existing per-user data layout.
- PUBLIC_URL provides a fixed external Origin and Secure login cookies behind the HTTPS tunnel. No forwarded-header authentication or public signup is introduced.
- MIGRATION_MODE=1: staging without scheduler/browser/webhook workers; actions disabled except dashboard login/logout. Read-only dashboard banner and idle browser status.
- Local OS file lock prevents simultaneous processes on one data volume. It does not coordinate separate hosts.
- Cold backup fences the original restart policy and stops it before copying the entire data volume and private environment. Restore rejects nonempty volumes and unsafe tar paths; offline SQLite checks and browser-lock reset included.
- Existing Cloudflare Tunnel on the tunnel LXC, optional loopback Caddy site, Access policy, private-origin firewall, subdomain, backup/restore/update/troubleshooting and rollback documented.
- No infrastructure has been changed. No direct Pi, Proxmox or Cloudflare access was assumed. Secrets and runtime state are excluded from this source archive.

Validation: 175 Python tests pass; Node browser controls, map and session-end checks pass; JavaScript syntax and Python compilation pass. A real local staging server starts and serves the staging dashboard without launching Chromium. Native Docker/AMD64/ARM64 builds, actual Chromium/PNG/SSO, Cloudflare Access, production Discord and target persistent-volume recreation are not executable in this Windows workspace. The supplied isolated image smoke command and target acceptance checklist must be completed on the server. ARM64-to-AMD64 browser cookies may require fresh school sign-in/MFA.

Never run the Pi and Proxmox production schedulers simultaneously. Keep the untouched cold backup until the target is verified. Public account creation remains disabled.
