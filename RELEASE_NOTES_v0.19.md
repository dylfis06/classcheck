# ClassCheck v0.19: public source, private data

The source no longer contains any owner-specific data, so it can be published. Everything personal now lives only on the server, in `.env` and the `/data` volume.

## Changes

- Removed the hard-coded iClicker course links. If a class has no course overview URL, the app finds the course by its exact iClicker name and saves the verified URL. This behavior already existed.
- The school used for automatic campus sign-in now comes from `ICLICKER_SCHOOL` in `.env`. If it is unset, the sign-in browser opens iClicker's login page and you choose the school yourself.
- New installations no longer seed a class schedule. Each account adds its own classes.
- The location map opens on a world view instead of a fixed campus.
- `deploy/proxmox/compose.yaml` now requires `PUBLIC_URL` in `.env` instead of defaulting to a specific domain.
- Docs use `classcheck.example.com` and placeholder container IDs.
- Unexpected faults in the scheduler, browser worker and general-log copy worker are now written to the container log with a traceback. Previously they were swallowed, even though the dashboard said to "check container logs". The browser worker logs at most once per 5 minutes, and the others once per incident, so a persistent fault can't flood the size-capped log. Webhook delivery failures are still tracked in the dashboard, not the log.

## Upgrading an existing server

1. In the server `.env`, add `ICLICKER_SCHOOL=` followed by your school's name exactly as it appears in iClicker's institution list.
2. Make sure `PUBLIC_URL` is set in `.env`. The Proxmox compose file no longer has a default for it and will refuse to start without it.
3. Deploy as usual. Existing accounts, classes and history are untouched.
4. In the dashboard, open each class and confirm its course overview URL is still filled in. Classes saved by older versions keep the URL they stored. If one is blank, the next join resolves it by the exact course name.
