# Unified Android and iOS Device Lab: Phase 2 plan

A general ADM feature for every project. Nothing here is built yet.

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

1. Device model and per-project roles, with Android unchanged.
2. Simulator lifecycle, install, launch, screenshots and logs.
3. View and input prototype, then the embedded view.
4. Appium sessions and recorded scenarios on both platforms.

Each step needs the Mac. Steps 1 and 2 can be written and tested here against a fake `simctl`, but not accepted.
