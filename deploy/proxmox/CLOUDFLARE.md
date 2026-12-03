# classcheck.example.com through the existing tunnel on the tunnel LXC

No Cloudflare or LXC configuration has been changed automatically. Use your existing Cloudflare account, tunnel and credentials; do not paste tokens into chat or the ClassCheck source. Record the actual private IPs of the tunnel LXC and the ClassCheck CT. Keep all existing subdomains and ingress routes.

## 1. Restrict the origin before publishing it

In Proxmox, enable the existing Datacenter/node firewall framework if not already enabled, and enable Firewall for the the ClassCheck CT network interface and CT. Preserve your current management, DNS, DHCP and established-connection rules. Add an **IN ACCEPT TCP 8080 from TUNNEL_LXC_IP/32**, then an **IN DROP TCP 8080 from any** below it. Apply equivalent IPv6 restrictions if enabled, or bind the app only to its private IPv4 address. Permit SSH only from your administrative addresses. Do not indiscriminately replace the datacenter's default policy. Verify the rule actually applies in your Proxmox firewall configuration.

From the tunnel LXC, `curl --fail http://CLASSCHECK_LXC_IP:8080/healthz` should work. From another LAN machine the same request should fail. A private IP alone does not enforce that boundary. Docker port publishing can bypass UFW; use the upstream/Proxmox firewall. Never publish ChromeDriver, Docker TCP, or the data volume. No router port forwarding is needed.

The tunnel LXC → ClassCheck CT hop in the examples is private HTTP. Cloudflare encrypts the Internet/tunnel hop, not this LAN hop. Keep it on a trusted private bridge/VLAN with source restrictions. If your LAN transport is untrusted, provide a verified HTTPS origin or another encrypted private transport; do not disable certificate verification to suppress errors.

## 2. Add Cloudflare Access first

In Cloudflare Zero Trust → Access → Applications, add a **Self-hosted application** for the entire hostname **classcheck.example.com**, with no path restriction. Set an Allow policy for your explicit email addresses or existing identity-provider group and a suitable session duration (for example 8 hours). Use your existing identity provider or email one-time PIN configuration. Do not use an Everyone/Bypass policy. All app routes, static files, `/api/*`, `/browser`, screenshots, login and recovery should remain covered.

Test with a private/incognito window: unauthorized people must not reach the ClassCheck login form. Authorized people pass Access, then still use their **own ClassCheck account**; admins create accounts, public signup stays disabled. ClassCheck does not trust Cloudflare identity headers as a dashboard login and does not validate Access JWTs itself. Access protection depends on the tunnel policy and blocking direct origin access. If you additionally enable connector-side JWT validation, use your actual Access team/audience settings in cloudflared, not invented values.

See [Cloudflare self-hosted application setup](https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/self-hosted-public-app/).

## 3. Choose the origin route

### Recommended when both Caddy and cloudflared are native services on the tunnel LXC

Copy only the site block in `Caddyfile.example` into your existing Caddy configuration. Replace CLASSCHECK_LXC_IP. It listens on **127.0.0.1:8089** specifically for the tunnel and sets a fixed external Host and forwarded HTTPS protocol. Choose a different unused loopback port if 8089 is already in use, updating the tunnel service URL too. Back up your existing Caddyfile privately first. Validate and reload on the tunnel LXC, using your real config path:

```sh
caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
systemctl reload caddy
curl --fail -H 'Host: classcheck.example.com' http://127.0.0.1:8089/healthz
```

Do not reuse a listener that redirects the tunnel's HTTP origin to HTTPS; that can create redirect loops. Do not replace Caddy's other sites or request certificates on this internal-only listener. Host remains classcheck.example.com. X-Forwarded-Host and X-Forwarded-Proto are overwritten to the known values. [Caddy reverse proxy headers](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy).

If Caddy/cloudflared are in Docker on the tunnel LXC, their 127.0.0.1 addresses refer to different containers. Use their existing private Docker network and a reachable Caddy service name/listener instead, without exposing that listener to the LAN, or use the direct-origin option below. Do not paste the native-service loopback sample unchanged into a different network namespace.

### Direct-origin alternative (Caddy need not be involved)

Use service **http://CLASSCHECK_LXC_IP:8080** in the existing tunnel, with HTTP Host Header **classcheck.example.com**. The source remains the tunnel LXC, and the same firewall rule applies. Set app PUBLIC_URL to https://classcheck.example.com. This keeps the existing Caddy sites untouched. Do not configure both route options for the same hostname.

## 4. Add the hostname to the existing tunnel

Determine whether your current tunnel is **remotely managed** in the dashboard or **locally managed** by a YAML file. Do not replace its launch command or reveal its token.

For a remotely managed tunnel: in the Cloudflare dashboard's Tunnels/Connectors area, select the **existing tunnel running on the tunnel LXC**, add a published application/public hostname route, subdomain **classcheck**, domain **example.com**, no path, service **HTTP → 127.0.0.1:8089** for the native Caddy route (or the direct-origin address). Under additional HTTP settings, set **HTTP Host Header = classcheck.example.com**. Save. Confirm the proxied DNS record for classcheck was created for this tunnel; resolve any existing classcheck record deliberately rather than deleting an unrelated record.

For a locally managed tunnel: back up its current config privately. Merge the single classcheck ingress rule from `cloudflared-ingress.example.yml` **before the existing catch-all**, retaining the existing tunnel UUID, credentials path and all other ingress rules. Then, on the tunnel LXC:

```sh
cloudflared tunnel --config /etc/cloudflared/config.yml ingress validate
cloudflared tunnel --config /etc/cloudflared/config.yml ingress rule https://classcheck.example.com
```

Use your actual config path. Add the proxied DNS CNAME for classcheck pointing to **YOUR_EXISTING_TUNNEL_UUID.cfargotunnel.com** in Cloudflare DNS, or, if your locally managed installation already has the required account certificate, run:

```sh
cloudflared tunnel route dns YOUR_EXISTING_TUNNEL_NAME classcheck.example.com
systemctl restart cloudflared
```

These placeholders must be replaced; no new tunnel/token is required. Validate first because restarting this service briefly affects its other sites. Dashboard-managed tunnels should be edited in the dashboard rather than modifying an unused local file. [Cloudflare Tunnel setup](https://developers.cloudflare.com/tunnel/get-started/), [origin parameters including httpHostHeader](https://developers.cloudflare.com/tunnel/configuration/).

## 5. App and edge settings

Set PUBLIC_URL=https://classcheck.example.com in the app's .env, keep DASHBOARD_BIND at the ClassCheck CT's private IP, then recreate the app if you changed those variables. The app validates browser Origin against this fixed URL even when the internal Host differs, and sends Secure/HttpOnly/SameSite cookies. It deliberately does not trust arbitrary client X-Forwarded-* headers. Set TRUSTED_PROXIES to the tunnel LXC's private IP so sign-in limits use Cloudflare's CF-Connecting-IP per visitor; the app ignores that header from every other address, and logs the address once if it sees the header from one it doesn't trust. Caddy preserves the public Host/protocol for consistent upstream behavior. Leave PUBLIC_URL empty on an unchanged direct-LAN Pi deployment.

Use HTTPS publicly. Do not use Flexible SSL as a workaround for an origin redirect, or turn off TLS verification for an HTTPS origin. Cloudflare's client edge certificate must be active for classcheck.example.com. In zone cache rules, **bypass cache for the complete classcheck.example.com hostname**, including HTML, API and browser PNGs; preserve the app's no-store headers. Do not apply Cache Everything or page rewriting/optimization to this hostname. The app uses same-origin relative URLs for JavaScript, POST APIs and preview images; it needs no CORS wildcard, base-path rewriting, WebSocket configuration or extra ports.

## 6. End-to-end checks

1. Incognito/unauthorized: Access blocks the app. Authorized: Access → ClassCheck login → dashboard.
2. Sign in, save an allowed setting after staging ends, reload, open browser view, inspect PNG updates, manually interact and finish/resume. No mixed-content warnings, repeated 403 responses or redirects should appear.
3. Remember login, restart only the app, revisit HTTPS: remembered login remains valid unless revoked. Check an ordinary account cannot access Admin tools; public signup remains blocked.
4. A local unauthenticated API/screenshot request returns 401. A public request without Access authentication is challenged by Access. Do not create a public bypass for the health check; Docker checks it locally.
5. From a LAN client other than the tunnel LXC, origin port 8080 remains unreachable. No new WAN router ports should be open.

If you get 502, test tunnel LXC → ClassCheck CT health first, then the Caddy loopback health URL, then the tunnel route. For 403 on app changes, confirm exact PUBLIC_URL, browser origin, Host and no cross-site rewrite. For redirect loops, use the dedicated HTTP loopback listener and remove HTTPS redirect handling from that internal route. See OPERATIONS.md for other failures.
