# Standalone App Testing (development preview)

This is separate from signed-APK Device Lab. It does not build, install, clear, or modify the installed app, its source, or another project's releases. It does permit bounded UI input with local consent. Use test accounts; avoid credentials, payment confirmation, personal data and irreversible actions. Hide notifications and close other apps before granting screenshot access.

## Local workflow

1. Select the dedicated ADM/QA project in Environment → Standalone App Testing.
2. Discover connected devices, select the physical phone, and find installed third-party Android packages.
3. Open the target app on the device, select its exact package, choose a 1–60 minute duration, and approve locally.
4. In Settings → MCP access, grant `run_standalone_qa` only to this dedicated project and save the profile. Do not enable it for existing release projects by default.
5. Reconnect/restart the MCP tunnel as required to load the new server tool. An agent can call `standalone_qa` with `status` or `screenshot`, followed by typed input. Screenshot metadata includes the hash for a tap or swipe; changed screens are rejected.
6. Revoke the session when done. Expiry, scope revocation, a different foreground/focused app, or active ADM jobs stop new actions. Android permission and sign-in dialogs remain manual.

The device package inventory is local-only. The remote tool never accepts a different serial or package, arbitrary shell, installation, permission changes, GPS or raw logs. Screenshots may still include data visible within the authorized app; use synthetic accounts and keep notification previews off.

## Tool discovery

Environment → Diagnostics lists known QA CLI availability and known desktop bundles in /Applications and ~/Applications. The MCP diagnostics receipt exposes presence booleans only. A desktop app is not proof that its CLI, driver, service or API integration is ready.

Appium driver execution, Postman/Newman collections, live scrcpy streams and report export remain follow-up integrations; discovery does not start them or install missing software.

## Local validation

From a clean checkout of this branch:

```sh
PYTHONPATH=worker python3 -m unittest discover -s worker/tests
npm ci
npm run build
```

Run the native signed packaging process only after tests and local physical-device acceptance. Do not publish an update from this development branch automatically.
