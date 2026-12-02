# ClassCheck v0.16


## Readable headers and idle authentication recovery (v0.16)

The signed-in username (and assigned name when present) appears at the far left of the dashboard, admin and browser headers at 20px. It stays visible on mobile. Buttons use at least 44px height, control text is 14px, input text is 16px, and secondary text is enlarged throughout the shared UI. Header rows and actions wrap rather than overflowing; a 390px mobile preview has no horizontal overflow.

After 15 minutes without browser commands, class navigation or an authentication check, the private browser checks an enabled course through the actual Courses/card flow without clicking Join. With no enabled classes it refreshes Courses instead; disabled courses are not selected. A confirmed checked-in screen is preserved, and manual control defers the check. Page screenshots and dashboard polling do not count as browser input. Healthy idle checks remain silent; normal hourly monitoring also remains active.

Startup, hourly, idle and recovery monitoring all attempt existing saved-session campus SSO when they detect logout. Visible login prompts observed after a healthy check advance the next authentication check instead of waiting an hour. If saved sign-in does not finish within the verification window, or remains at login/MFA, the app records the failure and sends its existing sign-in warning when that profile's notifications are enabled. School credentials/MFA remain manual. The existing three-error-notification cap per incident is preserved; minute recovery checks continue quietly afterward and verified recovery sends confirmation. No new ports, dependencies or environment variables are needed.

Validation uses fixture browser states for expiry, automatic SSO success/failure, manual deferral, course routing and checked-in preservation. Desktop/mobile layout was verified in a staging preview. Actual school expiry/SSO and notification delivery on the Pi/Proxmox still require live verification. Update using the existing deployment-specific Compose file, preserving .env and the full volume; Proxmox instructions remain in deploy/proxmox.

Validation for v0.16: 186 Python test cases pass across the full regression and focused authentication runs, plus Node browser-control, map and session-end checks and JavaScript syntax checks. The updated header was inspected at desktop size and 390px mobile width. School SSO/expiry and real Discord remain target-side checks.
