# ClassCheck v0.17: wait for Join and expose location failures

## Changes

- A loading iClicker route without a rendered heading no longer falls through to the campus-login classification. The browser viewer shows loading rather than an MFA instruction until an actual sign-in page is detected.
- Scheduled joining keeps the selected course open. While waiting, the worker observes its Join control about once per worker loop (normally one second). When one eligible button appears on the intended course, the job runs immediately rather than waiting for the next notification slot. Pausing, disabling a class, manual control, and the configured join deadline still stop automatic clicks. Failure notifications retain their existing cap.
- Authentication probes preserve an open course, including a loading or waiting page, rather than navigating away. Explicit Show courses and school sign-in remain available.
- Full join tests allow up to 30 seconds for a delayed Join control. An unsuccessful test leaves the current page open for inspection. A one-time test ends after that bounded wait; ongoing watching requires scheduled automation to be enabled.
- Native JavaScript dialogs use WebDriver's dismiss-and-notify behavior. iClicker dialog text is retained for the browser status/activity instead of being reduced to a generic action failure. Visible web dialogs and modal errors are included in failed-join diagnostics. Native browser permission bubbles remain outside screenshots; their permission state is reported separately.
- Location overrides are reapplied if Join opens a new tab. The browser's actual Geolocation API response can now be compared with the configured latitude, longitude and accuracy; logs contain the comparison result rather than raw coordinates.
- **Check location** in the browser toolbar applies the enabled class's saved location settings and reads the browser API without clicking Join or navigating. Open the enabled class first. A verified override proves the browser returned the configured location; it does not prove iClicker accepted attendance.

## Verification

All 194 Python regression tests pass, along with the four Node fixture/UI checks, JavaScript syntax checks and Python compilation. Python 3.14 emits resource-cleanup warnings in existing HTTP error fixtures; the suite completes successfully.

Regression tests cover delayed Join rendering, waiting without repeated navigation, false MFA warnings, real logout detection, paused/wrong-course click prevention, native alert reporting, new-tab location propagation, and the no-click diagnostic action. Node tests cover location match/mismatch and all standard geolocation errors. The isolated real-headless-browser test passed using the installed Windows Chrome with a temporary profile and localhost fixture: configured location readback, changing the override, and denied permission.

The deployment Chromium image, school SSO and a live iClicker location-restricted Join have not been tested from this computer. No production server was modified. To check the actual image without school credentials or production data, run the existing isolated smoke command from `deploy/proxmox/OPERATIONS.md`; it now also checks geolocation readback.

## Update

Transfer `classcheck-v0.17.tar.gz` to the existing server and extract it in the existing project directory. Preserve `.env` and the entire Docker data volume. Use the Compose file already used for that installation:

```sh
# Proxmox, from the project root:
docker compose -f deploy/proxmox/compose.yaml up -d --build

# Raspberry Pi, from the project root:
docker compose -f compose.yaml up -d --build
```

These are alternatives; run only the command for the active deployment. Existing `MIGRATION_MODE` settings remain authoritative; a staging deployment must remain staged until its migration is complete. No new environment variables or data migrations are required.

After updating, open an enabled course in the private browser, click **Check location**, then run a supervised join when the instructor opens the session. Review Activity for the actual confirmation or error. A browser-reported location is separate from server IP, OS location services and iClicker's own acceptance checks.

## References

- [iClicker attendance overview](https://learn.iclicker.com/rs/122-CFG-317/images/IC.FILE-PRE.IntroducingiClickerAttendance.pdf): instructors can require location; device geolocation is checked against the allowed range before attendance is marked. This is an older vendor overview, not proof of the current site's exact implementation.
- [iClicker attendance geolocation tips](https://mhe.my.site.com/iclicker/s/article/Attendance-Geolocation-Tips): vendor support link; its article content failed to render during this review.
- [WebDriver user prompts](https://www.w3.org/TR/webdriver/#user-prompts): native prompt handling differs from DOM dialogs and page screenshots.
- [Chromium geolocation emulation](https://chromedevtools.github.io/devtools-protocol/tot/Emulation/#method-setGeolocationOverride): underlying browser override mechanism.
