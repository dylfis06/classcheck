# ClassCheck v0.16 — Proxmox installation

Use this guide for a new **dedicated Debian 13 unprivileged LXC** and Docker Compose. The existing root `compose.yaml` remains the Pi deployment. No Proxmox, Cloudflare or Pi changes have been executed on your behalf. No credentials are included. Read [MIGRATION.md](MIGRATION.md) before moving existing data; do not create an empty production account first.

## Plan and prerequisites

Target: `https://classcheck.example.com`. Traffic: browser → Cloudflare Access/HTTPS → existing cloudflared on the tunnel LXC → loopback Caddy on the tunnel LXC → private IP of the ClassCheck CT port 8080 → Docker → app. There are no public router ports or new tunnels. the tunnel LXC remains necessary for public access, but Pi is no longer needed.

Start with **2 vCPU, 4 GiB RAM, 1 GiB swap, 24 GiB disk**, one private Chromium process per active account. These are starting recommendations, not measured capacity. Increase to 4 vCPU/8 GiB for several simultaneous browsers; monitor `docker stats --no-stream` and Proxmox memory/disk graphs. Reserve space for image builds and backups. Use storage supported by nested Docker; test the actual storage driver. Do not mount the Docker socket, expose TCP 2375/2376, or install Docker on the Proxmox host.

Proxmox supports nesting/keyctl for unprivileged containers, but recommends a QEMU VM for Docker workloads needing stronger isolation or orchestration/live migration. Docker-in-LXC compatibility depends on host kernel, LXC/AppArmor and storage. This package supports the requested LXC route without disabling AppArmor or making it privileged. If current nested Docker fails, update supported host/runtime packages and use a Debian VM with the same application configuration rather than weakening isolation. Sources: [Proxmox features](https://github.com/proxmox/pve-docs/blob/master/generated/pct.conf.5-opts.adoc), [Proxmox FAQ](https://github.com/proxmox/pve-docs/blob/master/pve-faq.adoc).

## 1. Create the LXC through the Proxmox web interface

1. Pick an unused container ID (on the Proxmox host shell, `pvesh get /cluster/nextid` suggests one) and use it wherever the commands below say `<CTID>`. Never reuse the ID of an existing guest.
2. Node → local storage → CT Templates → Templates: download the available official Debian 13 standard AMD64 template. Do not hardcode a template filename that may change.
3. Create CT: ID `<CTID>`; hostname `classcheck`; **Unprivileged container checked**, **Nesting checked**. Use your SSH public key and set any initial password privately.
4. Choose the Debian 13 template; root disk 24 GiB, 2 cores, 4096 MiB memory, 1024 MiB swap. Use vmbr0 or your existing private bridge/VLAN; assign a reserved/static LAN IP, gateway and DNS consistent with the tunnel LXC. This document calls those addresses `CLASSCHECK_LXC_IP` and `TUNNEL_LXC_IP`; replace them with your real addresses.
5. Leave the CT stopped. Options → Features: enable **nesting** and **keyctl**. If keyctl is unavailable in the UI, run on the Proxmox host (for this new CT only):

```sh
pct set <CTID> --features nesting=1,keyctl=1
pct set <CTID> --onboot 1 --startup order=30,up=30,down=60
pct start <CTID>
pct config <CTID>
```

Start order is an example; ensure network/storage and the tunnel LXC are available in your host's order. Configure the Proxmox host to stay running with its lid closed if applicable, using your existing host policy. Automatic startup requires the Proxmox host to be powered on.

6. Use the CT console to establish SSH, then `ssh root@CLASSCHECK_LXC_IP`. All following installation commands run **inside the ClassCheck CT as root**, unless explicitly labeled otherwise. Confirm:

```sh
cat /etc/os-release
dpkg --print-architecture
ip -br address
timedatectl status
```

Expect Debian 13, `amd64` on the Proxmox server, and synchronized time. The Pi uses `arm64`; the Dockerfile has no forced architecture and builds natively on both. Debian publishes [matched browser/driver packages for AMD64 and ARM64](https://packages.debian.org/bookworm/chromium-driver). The application image stays Python 3.13 / Debian Bookworm with distro-matched Chromium and ChromeDriver; the **LXC host OS is Debian 13**. Changing the host does not require changing the image's distro.

## 2. Install Docker inside the new Debian 13 CT

These official repository commands are for a **fresh** CT with no conflicting Docker/containerd packages. [Docker Debian instructions](https://docs.docker.com/engine/install/debian/) cover conflicts/upgrades.

```sh
apt-get update
apt-get install -y ca-certificates curl openssh-server tar python3
systemctl enable --now ssh
install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/debian/gpg -o /etc/apt/keyrings/docker.asc
chmod a+r /etc/apt/keyrings/docker.asc
cat > /etc/apt/sources.list.d/docker.sources <<EOF
Types: deb
URIs: https://download.docker.com/linux/debian
Suites: $(. /etc/os-release && echo "$VERSION_CODENAME")
Components: stable
Architectures: $(dpkg --print-architecture)
Signed-By: /etc/apt/keyrings/docker.asc
EOF
apt-get update
apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
systemctl enable --now docker
docker version
docker compose version
docker run --rm hello-world
docker info --format '{{.Architecture}} {{.Driver}}'
```

If hello-world fails with AppArmor, mount, keyctl, overlay or sysctl errors, stop and fix nested Docker first; see [OPERATIONS.md](OPERATIONS.md). Do not make the CT privileged or disable host security as an automatic workaround.

## 3. Copy and build the source

On your PC, copy the supplied archive (edit paths/user/IP):

```powershell
scp .\classcheck-v0.16.tar.gz root@CLASSCHECK_LXC_IP:/root/
```

In the ClassCheck CT:

```sh
install -d -m 700 /opt/classcheck
cd /opt/classcheck
tar -xzf /root/classcheck-v0.16.tar.gz
cp .env.example .env
chmod 600 .env
nano .env
```

Set privately in `.env`:

```dotenv
DASHBOARD_BIND=CLASSCHECK_LXC_IP
DASHBOARD_PORT=8080
PUBLIC_URL=https://classcheck.example.com
TRUSTED_PROXIES=TUNNEL_LXC_IP
ICLICKER_SCHOOL=Your school exactly as listed in iClicker
MIGRATION_MODE=1
```

Replace the IP placeholder. For a new install set DASHBOARD_PASSWORD privately to a unique value of at least 12 characters. **For migration replace this file with the private Pi .env**, then change the four values above; do not reset existing accounts or secrets. Saved `/data/accounts.json` is authoritative for existing passwords. Other variables retain their existing meanings; no Cloudflare token or Proxmox credential belongs in the app. Never display `docker compose config` or `docker inspect` in shared diagnostics because they can expose environment secrets.

Always run Proxmox Compose commands from `/opt/classcheck` with the explicit env file and deployment file:

```sh
docker compose --env-file .env -f deploy/proxmox/compose.yaml build --pull
docker compose --env-file .env -f deploy/proxmox/compose.yaml run --rm --no-deps --entrypoint python classcheck -m app.smoke
```

The smoke check opens **temporary local fixture pages**, verifies Chromium launch, PNG preview, profile reopen and SQLite writes, and never opens iClicker or uses the restored profile. Keep the output as evidence. Docker/Chromium execution was unavailable in the Windows development workspace; this is a required deployment check, not a claim of a passed server test.

**Migrating? Stop here and follow MIGRATION.md before the first `up`.** The restore utility refuses a nonempty destination volume.

## 4. Private network and Cloudflare setup

Follow [CLOUDFLARE.md](CLOUDFLARE.md), including the Proxmox firewall rules **before publishing**. The ClassCheck CT's port 8080 must be reachable from the tunnel LXC only; SSH from your administration network. No other LAN client or public interface should reach the app directly. Docker-published ports can bypass UFW, so enforce the rule in the Proxmox firewall/upstream network and test it from another LAN machine. Keep health checks local; do not bypass Access for `/api/*`, `/browser`, or `/healthz`.

## 5. Start staging and verify

```sh
cd /opt/classcheck
docker compose --env-file .env -f deploy/proxmox/compose.yaml up -d
docker compose --env-file .env -f deploy/proxmox/compose.yaml ps
curl --fail http://CLASSCHECK_LXC_IP:8080/healthz
```

Expect `{"ok": true, "maintenance": true}`. Login through **https://classcheck.example.com**, complete Cloudflare Access then your existing ClassCheck login. PUBLIC_URL makes dashboard cookies Secure, so HTTP is for local health checks only, not login. Verify users/classes, settings and history. A staging banner appears. No schedulers, auth monitors, Chromium workers, or webhook-copy worker start; all POST actions except dashboard login/logout return 503. GET browser views cannot launch Chromium in staging. Staging can migrate metadata and persist login tokens; it is not a byte-for-byte immutable archive. Keep the cold backup.

## 6. Activate once and verify production

Complete the migration's source fencing first. For a fresh install there is no old instance. Change MIGRATION_MODE to 0 in `.env`, then recreate:

```sh
docker compose --env-file .env -f deploy/proxmox/compose.yaml up -d --force-recreate
```

Perform the acceptance checklist in [OPERATIONS.md](OPERATIONS.md). Data is in Docker volume **classcheck_data**, mounted at `/data`; app code is read-only and disposable. This profile fixes the volume name so extracting an update into a different directory cannot silently create another data volume. The Pi root Compose file retains its previous project-scoped volume name. Do not alternate the two Compose files on the same target and do not run two copies against one volume.

Docker `restart: unless-stopped`, enabled docker.service, and Proxmox onboot cover process crashes, CT reboot and host reboot. An unhealthy container is reported by Docker but **not automatically restarted just for health status**; inspect/fix the cause. A manually stopped container stays stopped until started explicitly. No extra watchdog is installed.
