# Unified Android and iOS Device Lab: Phase 2 plan

A general ADM feature for every project.

**Status, 2026-12-25.** Built and tested on Linux against stand-ins for `simctl`, ADB and Appium. It has not run on a Mac yet and is not installed. `scripts/native-live-check.py` is the native test.

## Live screens today

Device Lab → Live screens. Code: `adm_devices.py` (devices, assignment, lifecycle), `adm_touch.py` (screen and input), `adm_live.py` (the helper that keeps screens open).

- **One device model:** `{platform, kind, id}` for iPhone simulators, Android emulators and Android phones. An emulator is known by its name, because its port changes between starts. A device belongs to one project at a time.
- **In the view:** tap, swipe, scroll, type, Home, Back, recent apps, rotate, record up to three minutes, app logs. Recordings go to `~/Movies/ADM`.
- **iPhone input** goes through a private Appium server that ADM starts for that simulator and stops with it. The first start can take minutes, because Appium builds its helper. The picture works before that, and without Appium.
- **Nothing is reset.** Appium runs with `noReset` and is given no app to start or close. Rotation is put back when an Android screen closes. Installing over the same app keeps its data; ADM never uninstalls or erases.
- **ADM shuts down only a simulator it started.**
- **Control:** the owner has it until they hand it over, and can take it back at once. Agents also need the `control_device` grant, which no upgrade gives. Before and after each agent action ADM checks the front app and looks for a password field. Other apps, system screens, password fields and screens it cannot read are refused.
- While a Device Lab job runs, the live view does not send input.

Limits: Android text input takes basic characters only. iPhone has only Enter and Backspace as special keys. A password field that an app draws itself, without marking it as one, is not recognized.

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

1. Device model: done for live screens. The Client and Tasker pair still has fixed roles.
2. Simulator lifecycle, install, launch, screenshots, logs: built, needs the Mac.
3. View and input: built, needs the Mac. Measure the picture rate before changing how it is captured.
4. Recorded scenarios on both platforms: not started.

Each step needs the Mac to be accepted.
