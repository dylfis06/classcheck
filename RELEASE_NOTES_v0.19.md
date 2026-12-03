# ClassCheck v0.19: public source, private data

The source no longer contains any owner-specific data, so it can be published. Everything personal now lives only on the server, in `.env` and the `/data` volume.

## Changes

- Removed the hard-coded iClicker course links. If a class has no course overview URL, the app finds the course by its exact iClicker name and saves the verified URL. This behavior already existed.
- The school used for automatic campus sign-in now comes from `ICLICKER_SCHOOL` in `.env`. If it is unset, the sign-in browser opens iClicker's login page and you choose the school yourself.
- New installations no longer seed a class schedule. Each account adds its own classes.
- The location map opens on a world view instead of a fixed campus.
- `deploy/proxmox/compose.yaml` now requires `PUBLIC_URL` in `.env` instead of defaulting to a specific domain.
- Docs use `classcheck.example.com` and placeholder container IDs.
- Sign-in and recovery limits now apply per visitor behind Cloudflare. Before, every request arrived from the proxy's address, so one person's failed sign-ins could lock everyone out for 15 minutes. Set `TRUSTED_PROXIES` to your tunnel's private IP and the app uses Cloudflare's `CF-Connecting-IP` header from that address only. IPv6 visitors are grouped by /64, and a new 100-per-15-minute cap across all visitors keeps bulk guessing limited. Without the setting, behavior is unchanged.
- "Run full join test" and "Join now" now answer within 90 seconds. Before, they could wait 120 s, past Cloudflare's 100 s limit, so the tunnel returned a 524 error page. If the action is still running at 90 s, the dashboard says so and the result appears in Activity. "Browser busy" now only appears when a request never started, and it's then dropped, not replayed later.
- Browser-control requests with an unknown action, or the internal recheck action, are rejected before reaching the browser. Before, they could start 15 minutes of manual control (pausing automatic joins), or crash and restart Chromium. A click or key press the browser rejects no longer pauses automation either.
- Unexpected faults in the scheduler, browser worker and general-log copy worker are now written to the container log with a traceback. Previously they were swallowed, even though the dashboard said to "check container logs". The browser worker logs at most once per 5 minutes, and the others once per incident, so a persistent fault can't flood the size-capped log. Webhook delivery failures are still tracked in the dashboard, not the log.

## Upgrading an existing server

1. In the server `.env`, add `ICLICKER_SCHOOL=` followed by your school's name exactly as it appears in iClicker's institution list.
2. Behind Cloudflare, add `TRUSTED_PROXIES=` followed by the tunnel LXC's private IP. If it's wrong or missing, the log shows `Ignoring CF-Connecting-IP from <address>` once; that address is the value to use.
3. Make sure `PUBLIC_URL` is set in `.env`. The Proxmox compose file no longer has a default for it and will refuse to start without it.
4. Deploy as usual. Existing accounts, classes and history are untouched.
5. In the dashboard, open each class and confirm its course overview URL is still filled in. Classes saved by older versions keep the URL they stored. If one is blank, the next join resolves it by the exact course name.
