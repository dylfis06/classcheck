# ClassCheck v0.18: dismiss cookie banners and quiet polling logs

The private browser closes recognized cookie banners using their visible X/Close control before browser interactions and authentication detection. This includes automatic sign-in recovery, school selection, typing, course navigation, Join clicks and browser screenshots. It also checks immediately after navigation or switching windows. A document observer watches for delayed banners and is installed again on new pages, including the school SSO flow.

The handler supports OneTrust and recognizable cookie banner/consent dialogs. It does not click Accept, change consent preferences, or dismiss unrelated MFA/password dialogs. Dismissal does not renew manual control or reset the idle-monitoring timer. An unfamiliar banner without a recognizable Close control remains available for manual inspection.

Successful dashboard polling, browser-image requests and Docker health checks now log at DEBUG instead of INFO. These requests often happen every two seconds and are not useful in normal `docker compose logs` output. HTTP failures (400 and above) and protocol errors remain warnings; startup messages, browser warnings and application exceptions remain visible. Request URLs, headers and payloads are not added to logs.

## Validation

All 200 Python tests passed (84.188 seconds), along with all four Node fixture/UI checks, Python compilation and the isolated real-headless-browser checks described below.

Focused Python tests cover dismissal before commands, after navigation, before typing/authentication detection, transient navigation recovery, unchanged interaction timers, successful-request suppression and visible error logging. An isolated real headless Chrome test covers OneTrust X dismissal, refusing Accept, generic cookie dialogs, MFA/password-form preservation, hidden/delayed banners and dismissal after navigating to a signed-out fixture page. The same run also rechecks actual browser geolocation override behavior.

The production Proxmox container and its live cookie banner have not been accessed from this workspace.

## Update the existing Proxmox installation

Copy `classcheck-v0.18.tar.gz` into the existing project directory on the container and extract it there. Preserve `.env` and the Docker data volume. From that directory:

```sh
tar -xzf classcheck-v0.18.tar.gz
docker compose -f deploy/proxmox/compose.yaml up -d --build
docker compose -f deploy/proxmox/compose.yaml logs --since=5m --tail=50
```

`--since=5m --tail=50` avoids printing the full history of the old noisy logs. The rebuild recreates the application container; saved accounts, classes and browser profiles remain in the existing volume. No new environment settings, dependencies or data migrations are needed. Keep the existing migration/staging setting.
