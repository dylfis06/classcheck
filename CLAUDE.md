# ClassCheck

Self-hosted dashboard that schedules iClicker check-ins (stdlib Python HTTP server + vanilla JS, Docker, Chromium/ChromeDriver). Code map, behavior to preserve and deployment notes: [PROJECT_CONTEXT.md](PROJECT_CONTEXT.md). Per-version changes: `RELEASE_NOTES_v*.md`.

## Rules
- The repo is **public**. Never commit user data: no real course IDs/links, school name, schedules, domains, IPs, container IDs, names or paths. Those belong in the server's `.env` and `/data` volume only. `.preview-data/`, `.env`, `data/` and logs are gitignored for this reason.
- No new dependencies: stdlib only on the server, no frontend build step.
- Bump the version with a new `RELEASE_NOTES_v0.N.md` for user-visible changes, including any new `.env` setting and server upgrade steps.

## Commands (run from the repo root)
- Python tests: `python -m unittest discover -s tests`. On this Windows PC (Python 3.14, no system tzdata), set `PYTHONPATH=.review-deps` first.
- Node checks: `node tests/<name>.cjs`. `test_headless_location.cjs` needs a real Chrome (`CHROME_BINARY`) and is skipped in CI.
- In the Docker image only: `python -m app.smoke`, `python -m app.storage`.
- CI (`.github/workflows/tests.yml`) runs both suites on every push.

## Deployment
- Production runs in Docker on a Proxmox LXC, deployed with `deploy/proxmox/compose.yaml` (see `deploy/proxmox/README.md`). Never run the Pi (root `compose.yaml`) and Proxmox schedulers at the same time.
- Don't touch the production server unless asked. Access details are kept out of the repo.
- Graphify indexes `dylfis06/classcheck`. Prefer its tools for callers, impact and tests once the index is ready.
