# Unified Android and iOS Device Lab: Phase 2 plan

A general ADM feature for every project.

**Status, 2026-12-25.** Simulator lifecycle is built and tested against a stand-in for `simctl`. It has not run on a Mac yet and is not installed.

## Simulators today

Device Lab → iPhone simulators. The code is `worker/adm_simulator.py`.

- The owner assigns exact simulators to a project. A simulator belongs to one project at a time.
- Actions: start, shut down, open and close the project's own app, screenshot, light or dark appearance. ADM runs fixed `simctl` commands; an agent never supplies one.
- **ADM shuts down only a simulator it started.** One started by another session, or started again since, is left running.
- **The owner has control until they hand it over.** Agents need the `control_simulator` grant and "Let agents control". Taking control back stops agent actions and screenshots at once, and a screenshot in progress is thrown away. Changing the assignment also takes control back.
- ADM cannot tell when a sign-in screen is open on a simulator, so the owner takes control back before signing in.
- No upgrade grants `control_simulator`. Agent actions are in the host audit log.

Not included: touch and text input, installing an app, video, logs.

To check on the Mac: `lastBootedAt` changes as soon as `simctl boot` returns, the live view keeps up at one frame a second, and starting a simulator from the Claude Desktop connection works.

## What already exists

| Need | Reuse |
| --- | --- |
| Live view, touch, keyboard | `adm_video.py`: H.264 stream, viewer limits, input queue, manual takeover |
| Assignments, app identity checks, evidence | `adm_device_lab.py`: exact serial, APK hash, screenshots, receipts |
| iPhone builds and install | `adm_ios.py`: signed build, exact-device install, runtime errors |
| Appium | `adm_standalone_appium.py`: read-only session access. Session creation is missing. |
| Sign-in | `adm_test_accounts.py` and the credential-form protection that stops recording |

Roles are fixed to Client and Tasker today. They become names set per project.

## Design

- **One device model:** `{platform, kind, id, project, role}` with the same lifecycle for an emulator, simulator or phone. Android keeps its current code behind it. Saved pairs move over unchanged.
- **Simulators:** `xcrun simctl` for list, create, boot, install, launch, relaunch, appearance, status bar, screenshots, video and logs. ADM shuts down only simulators it started.
- **Embedded view:** `simctl` has no input or live stream. Options, in the order to test them on the Mac: Appium's WebDriverAgent for input with its MJPEG stream; ScreenCaptureKit on the Simulator window, which needs Screen Recording permission. The choice follows a measured prototype.
- **Sign-in and CAPTCHA:** the owner takes over. While a sign-in screen is open, streaming to agents, screenshots, recording and logs stop. Agents never type passwords or answer a CAPTCHA.
- **Isolation:** simulator control moves from the host terminal into these typed tools. That also closes the iOS gap listed in SMART_PERMISSIONS.md.

## Order

1. Device model and per-project roles, with Android unchanged. Simulators already use the `{platform, kind, id}` shape; Android does not yet.
2. Simulator lifecycle, launch and screenshots: built, needs the Mac. Install and logs are not started.
3. View and input prototype, then the embedded view.
4. Appium sessions and recorded scenarios on both platforms.

Each step needs the Mac to be accepted.
