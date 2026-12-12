# Device Lab — local Android test orchestration (0.3.0)

ADM uses the installed Android SDK/emulator, ADB and optional Maestro. It does not build a custom emulator, use Expo Cloud Simulator, or create another database. Both desktop and MCP use the existing durable SQLite worker queue. All device actions are serialized with builds and release jobs; the two devices run concurrently, and scenarios alternate their actions. Interrupted device jobs fail instead of replaying side effects.

## Setup

1. Install Android Studio, compatible SDK/platform tools, emulator and compatible Google Play AVD images. Create two different AVDs on the Mac (or connect two dedicated physical Android test phones with authorized ADB). Assign each in Device Lab, selecting blank AVD for a physical serial. The serial/AVD must be unique across projects. Do not assign personal or real customer accounts. Sign in to dedicated Google test accounts manually; ADM does not automate credential entry.
2. Verify package, existing signing certificate pins and version floor in Projects → Android. A test-app action requires a previously successful recorded standalone signed APK. ADM rechecks its checksum, certificate and package and compares the installed APK bytes. It will not downgrade, uninstall or clear data automatically. Boot/stop/wait/network recovery can run without an APK. This does not bypass native compilation when the app changed.
3. Locally click **Authorize test devices** after pairing. This is separate from tunnel authorization. Disabling controls or changing the pair requires active jobs to finish; outstanding offline simulation must be restored first.
4. Install the updated macOS app and restart the worker and both existing tunnel processes; keep their current runtime keys, profiles, tunnel IDs, project grants and health ports. Only on the explicitly authorized project, append `--allow run_device_lab` to the existing MCP server arguments. Do not replace existing flags. Reconnect/refresh discovered tool schemas if needed. Until the new process is loaded, the old tunnel will not expose new tools. A tunnel with multiple granted projects also requires local Device Lab authorization independently for each project.

## MCP

- `get_device_lab(project)`: assigned device status, preflight, available verified APK receipts, recent runs and recovery status.
- `run_device_lab(project,steps,artifact,approved=true)`: queue a scenario of 1–60 typed steps. The response is a durable job ID. Use existing `get_build_status`, `get_build_logs` and `cancel_build` (existing grant) to monitor/cancel.
- `get_device_lab_result(project,job)`: per-step reports, checksum-protected evidence IDs and sanitized crash/Maestro summaries.
- `get_device_lab_screenshot(project,job,artifact)`: image of an explicitly captured test-app screen from that job. Requires the same explicit grant and local authorization. No unrestricted remote shell, arbitrary host file access or unscoped screenshot capture.

Example paired steps (select the actual recorded APK artifact when submitting):

```json
[
  {"role":"client","action":"boot"},
  {"role":"tasker","action":"boot"},
  {"role":"client","action":"install"},
  {"role":"tasker","action":"install"},
  {"role":"client","action":"launch"},
  {"role":"tasker","action":"launch"},
  {"role":"client","action":"screenshot"},
  {"role":"tasker","action":"screenshot"}
]
```

For physical phones, omit boot/stop/GPS/network simulation steps. AVD identity is checked against ADB before each operation. UI selectors match exact accessibility label/text/resource ID, not approximate OCR. Ambiguous or absent views fail. Taps/swipes use physical pixels validated against a screenshot. Input text accepts a small safe alphabet and is intended solely for synthetic values, never credentials or secrets. The app or its system permission dialog must be foreground for interactive actions. External OAuth and secure screens require manual testing; no screen-capture protection bypass.

Actions: boot, stop, install, launch, screenshot, find/tap_view (selector), tap (x,y), swipe (x,y,x2,y2,duration_ms), text (text), back, wait (seconds), gps (latitude,longitude), permission (permission,granted), offline, online, crashes, maestro. Permission types: camera, microphone, location, notifications. Permission changes are explicit test state changes. Simulated GPS and offline changes are emulator-only. Network state is saved durably before modification and restored in a finally block, including on normal cancellation. After a hard interruption or failed restoration use **Restore network** on the original AVD before other work; never reassign it first. GPS simulation is not evidence of real hardware fixes and may persist in the AVD.

Maestro uses only the configured project-relative suite from the exact recorded APK source commit. Its result is a sanitized count summary, not raw private view data. Crash checks return bounded app-specific exception types and stack frames, not full Logcat or private app logs; recent crashes may predate the current run. Screenshots are private local artifacts and should contain synthetic data only. No automated account creation/deletion, broad backend activation, secret capture, real payment or release publication is part of Device Lab.

## Acceptance

Run `npm ci && npm run build` and `python3 -m unittest discover -s worker/tests -v`. Install a signed 0.3.0 macOS bundle, verify both tunnels retain prior tools, test the new scope denial and approval flow, then boot two actual AVDs and run a paired scenario against an exact verified APK. Exercise disconnect, wrong serial/AVD, cancellation, offline restore, permission dialog, screenshots, crash scan and local Maestro. Device-lab and source tests do not certify physical GPS, real camera/OCR, Google sign-in, backend authorization, push receipt, or production launch. Those require separate physical/end-to-end acceptance.

## Desktop additions and signing preflight

Open captured app screenshots from a completed run to compare Client and Tasker side by side. This is captured evidence, not continuous mirroring. Use exact view selectors and the ordered scenario editor to interact; presets are provided for boot, install/launch/capture and Maestro on both devices. A local Google identity checkbox records operator confirmation only; no accounts or tokens are inspected and reassignment clears the confirmation.

Set the actual package, both independently verified release certificate pins, existing local keystore path and alias in Projects → Android. Add ADM_STORE_PASSWORD and ADM_KEY_PASSWORD in Credentials (macOS Keychain). Device Lab → Check local keystore compares the existing private-key entry with the pinned public certificate fingerprints without generating a key or replacing pins. A successful check does not validate the key password or substitute for signed APK inspection. For TSKR, set TSKR_PRODUCTION_ANDROID_PACKAGE and TSKR_PRODUCTION_VERSION_CODE consistently in Pipeline environment; never substitute the preview identifier.

On the Mac run `python3 scripts/validate-device-lab-macos.py` from a clean reviewed checkout. This runs source tests, builds an app bundle and performs an isolated bundled-worker smoke without installing the app, changing tunnels, or publishing a release. GUI, two-device and signed release acceptance remain separate.

## Dedicated Test Account Manager

The desktop Device Lab includes a project-local vault for existing dedicated Google test accounts. Add/edit/remove accounts and assign distinct identities to Client and Tasker. Email/label and assignments are stored in the existing local SQLite settings; passwords are stored in a separate macOS Keychain namespace, never in the build credential table, job request, logs, or MCP tools. Changing credentials/assignment clears identity attestation; changing the device pair clears assignments. Removing a vault entry deletes the saved password only, not the Google account or emulator session.

Use Copy email / Copy password, then paste manually into the official Google login screen in the assigned emulator. Password copy requires local confirmation and uses the macOS clipboard; replace the clipboard contents afterward. Clipboard readers may access copied content. No automated credential injection, arbitrary ADB shell, Google account creation, MFA handling or production authentication bypass is provided. AVD sessions persist normally. Verify actual Google sign-in before confirming the dedicated identity.

## v0.3.1 scoped MCP integration

Restart the installed worker and both existing tunnel services after the signed update. In each existing MCP server's argument list, retain all existing project and operation grants. Add `--allow verify_project_signing` only if remote signing verification is authorized, and `--allow update_project_release_config` only if remote release configuration edits are authorized. Device Lab still requires `--allow run_device_lab` and local device pairing/authorization. Do not recreate the tunnels or put secrets into their argument lists. Refresh the connector's discovered tools after restart.

- `get_adm_capabilities()` returns loaded/installed bundle versions and grants.
- `get_project_release_config(project)` returns revision, certificate pins, typed release variables and credential registration metadata.
- `update_project_release_config(project, expected_revision, patch, approved=true)` only fills unset package/pins, raises the version floor, or adjusts typed production package and version environment variables for an existing production target. It rejects stale revisions, active work, existing identity changes, arbitrary commands, paths, secret values and backend/OTA redirection. Keystore path and alias remain local selections. It does not change credentials.
- `get_credential_status(project)` reports registration, not secret values or proof of validity.
- `verify_project_signing(project)` checks the private-key entry and pins, then attempts a local certificate-request signature to verify key access without modifying the keystore. Returns only safe error codes and messages; a signed APK is still required.
- `get_system_diagnostics(project)` reports tool presence, scoped active jobs, worker and update status without returning raw environment or subprocess output.

Use the exact returned revision for an explicitly approved patch, for example `{"android":{"version_floor":1},"release_env":{"TSKR_PRODUCTION_VERSION_CODE":"1"}}` for a first release. Never replace an existing signing identity from a remote tool. If credentials are rejected, re-enter the original values in local Keychain; do not regenerate a key to fix a password entry.

## v0.4.1 recovery assertions

- `relaunch`: force-stop and restart only the verified application; preserves its APK and data.
- `assert_app_foreground`: confirms the exact verified package is foreground rather than a permission dialog.
- `wait_view` / `wait_absent`: bounded smart assertions for exact labels/resource IDs, with selector and seconds (1–30). A disabled view is not ready. Ambiguous views, foreign foreground apps and ADB failures do not count as absence. Worker timeout and cancellation remain authoritative.
- Desktop and MCP share the typed actions and paired scenario receipts. Existing APK and dedicated-device authorization requirements remain unchanged.

Verified snapshot interaction: select the recorded APK, open an evidence screenshot and click it to queue tap_verified plus screenshot. The current PNG must match the original digest; otherwise the tap is rejected and a fresh capture is needed. This is asynchronous snapshot-based control, not a continuous video stream.

## Continuous local video (0.4.1)

Device Lab → Continuous local video uses the official locally installed scrcpy application (`brew install scrcpy`). Select an exact recorded signed APK and an authorized dedicated emulator; ADM verifies the APK and installed bytes, assigned AVD and initial foreground before opening a bounded 60-second native read-only viewer. No audio, recording, clipboard interaction, remote video feed, or MCP invocation. The entire dedicated display may become visible after launch, so never use a personal account; close the viewer or cancel the job at any time. The durable worker queue serializes preview with other device operations. Actual rendering requires a logged-in macOS GUI session. Existing verified screenshot/tap tools remain available for agent interaction outside preview jobs.

## Remote live preview

A separately granted view_device_live_frames operation and explicit desktop opt-in enable a 10–120 second dedicated emulator preview. Queue remote_preview with the exact verified APK, then poll get_device_live_frame(project,job) while running. The worker verifies the selected AVD, installed APK, current app foreground and local consent. It atomically replaces only the newest ephemeral frame and deletes it when the job ends; reads deny stale frames, completed jobs and revoked consent. A worker crash may leave the last frame on local disk but it is not readable through the preview tool after expiry. This is a polling-based remote preview, not an encoded video transport or remote H.264 stream. Native testing remains required.

## Continuous encoded capture and embedded video (v0.4.1)

Install FFmpeg on the local Mac (`brew install ffmpeg`). Select the previously verified signed APK and authorize live sharing. Start one or both assigned dedicated emulators in the exact test app. The single durable job supervises separate ADB H.264 screenrecord and FFmpeg MJPEG processes per selected role; the desktop displays a continuous multipart HTTP response (12 FPS target, not screenshot polling). Stop/restart each role, tap the displayed stream or send Back; MCP also supports normalized swipe coordinates. Stream session duration is bounded to 120 seconds. Capture recovers a limited number of times and fails closed on changed device identity, APK, foreground or permission. Only use dedicated synthetic accounts; foreground checks are periodic, not a secure Android compositor guarantee. No audio, file recording, or cloud video storage. The listener binds only to 127.0.0.1 with an expiring random capability. The separate manage_device_video grant permits start/status/control and opt-in local viewer URLs; video bytes are not transported through stdio MCP. For remote viewing, configure an independently authorized secure tunnel to the loopback port on the Mac; never expose the listener publicly. Existing snapshot, polling, and scrcpy fallbacks are unchanged. Native FFmpeg/ADB/WebView and tunnel acceptance still must be exercised.

Reconnect and foreground checks run independently for each role. Session-level authorization expires if the worker cannot revalidate the job; HTTP viewers stop receiving frames after revocation/expiry. Input is processed separately from the stream heartbeat. The installed APK is rechecked on reconnect, including Android modern base.apk paths and the read-only ADB pull fallback.


### Two fixed GPS presets (dedicated emulators only)

In Device Lab → UI interaction and simulated GPS, select the exact signed APK and control target (Client or Tasker). Each role has independent Location A (pickup/start) and Location B (drop-off/destination) coordinates. Save & apply either preset; Apply saved A/B reuses it without editing. The existing single seed is Location A, with no migration required. ADM boot/restart restores A only; B is available for explicit use. Simulate A → B uses 11 straight-line synthetic points and a selectable 10–100 second duration, not road routing. A one-time GPS fix or route never overwrites either preset.

Both presets are scoped to the exact project, role and AVD assignment. Clearing both for a role stops future restoration, but does not undo the last simulated fix. Changing assignments clears both presets. Physical phones are excluded. No background polling. An AVD started outside ADM requires explicit ADM boot or GPS apply.

MCP: with the exact verified APK, gps_seed(latitude,longitude) saves/applies A; gps_seed_b(latitude,longitude) saves/applies B; gps_seed_apply(slot: a/b) applies a stored preset without changing A. gps_seed_clear clears both for the selected role without an APK. Inventory returns gps_seed and gps_seed_b; boot reports A restoration. gps_route accepts explicit bounded synthetic points as before. Simulated input does not prove real GPS or application-level location receipt.

## Android diagnostic scenarios

The worker bundles adm_diagnostics.py. Device Lab → Control target → Diagnostics selects one authorized emulator. A profile changes Android pixel geometry and approximates density. Apple entries do not emulate iOS, safe areas or hardware. Profiles contain source URLs. Keep the device booted. Android may recreate activities. Record the pre-test session and navigation state separately.

FastMCP discovers the following contracts from worker/mcp_server.py. Existing profile and local approval requirements are in ADM_PERMISSION_PROFILES.md.

- get_device_lab(project) lists profiles, networks and roles with saved overrides.
- run_device_diagnostic(project, role, action, approved=true, …) returns job, role and action. Use client or tasker. Use get_device_lab_result(project, job) for full receipts or get_diagnostic_timeline(project, role, job, category="", severity="") for scoped diagnostic JSON. Category searches sampled labels. Severity accepts warning, error or fatal. Use existing cancellation with the relevant grant.
- Compose run_device_lab steps using the same actions. Each step needs a role. display_state, display_profile(profile), display_custom(width,height,dpi), font_scale(percent 70–200), display_reset and network_state require no APK. A display baseline survives jobs. Restore it on the original emulator after testing, including failed or cancelled changes. Rotation is independent and uses the existing rotate action. Select automatic rotation separately if appropriate.
- Specify the installed signed APK artifact for all remaining actions. network(profile) uses emulator presets or QA approximations. network_custom(up,down,minimum,maximum) takes integer kbps and ms. In the single-action wrapper include seconds (1–30) for network, network_custom and offline. In a scenario use wait or probes followed by online. Recovery also runs on job exit. Unstable varies delay only. Wi-Fi and 5G are bandwidth and latency approximations.
- runtime_watch(seconds) samples buffered warnings and errors for 1–60 seconds and reads package events at the end. Up to 100 sampled labels and 30 lifecycle records per watch. Use crashes for existing stack evidence. No background process survives the job. Buffered entries can predate the run. Use step timestamps for host chronology.
- speed_test retrieves 1,000,000 bytes from speed.cloudflare.com via emulator curl with TLS verification. Mbps includes setup. backend_test reads a project ID to HTTPS URL mapping in diagnostic-endpoints.json in the local ADM data directory. Use an owner-approved public read-only health path without credentials, query or fragment. No redirects followed. Neither action returns the body. Both require Android curl, use a 12 second timeout and 1 MB cap and share a six-probe limit per job. Inspect outcome separately from step execution status.

### Native validation pending

On an authorized Mac run npm ci, npm run build, and (cd src-tauri && cargo check). After separate approval for a local updated instance, reconnect the existing MCP service and refresh tools. Check get_device_lab and run display_state before any write. Compare before/after screenshots, test original display restoration, test offline recovery including cancellation, then compare speed_test and backend_test with and without shaping. Run runtime_watch against a dedicated synthetic fixture only, check app-specific events and crash evidence, then repeat independently on the other AVD. Do not install over a running owner instance, publish releases or use registered app jobs to compile ADM.

### Extended diagnostics and local acceptance

The following extends the baseline instructions above. The profile inventory contains 49 entries. Apple comparison dimensions cover 26 screen configurations including both iPhone Duo display surfaces. Those are independent geometry presets. OS, hinge behavior, Apple safe areas and hardware density are outside Android simulation. Samsung, Xiaomi, Redmi and POCO additions carry source URLs. Layout changes use Android user 0. Read available cutout overlays before applying one. The returned cutout insets exclude unrelated system bars. Null means the Android display dump did not expose a recognized format.

For the Mac owner, use an isolated Python 3.11+ environment with pytest and worker/requirements-mcp.txt. Run PYTHONPATH=worker python3 -m pytest -q -rs worker/tests and npm ci followed by npm run build. The optional owner-only scripts/validate-device-lab-macos.py additionally builds a native app and checks bundled resources in an isolated data directory. A full JDK with javac and SDK build-tools d8 are required for the no-curl path. No test app is installed by the transfer helper. The worker streams its generated DEX into a temporary randomly named file with shell exit cleanup on the assigned emulator. The helper requires API 26+, timeout and app_process support. It measures total time and byte count, without curl's connection phase breakdown.

After the Owner updates ADM, reconnect the same MCP client, refresh discovery and select a dedicated project. Use get_device_lab to identify the assignment, profile IDs and signed artifacts. Use the existing credentials and approvals. Never pass tokens or URLs through tools.

1. With run_device_diagnostic use project, role and approved=true. Read display_state and display_insets. Apply display_profile with iphone13mini, iphone18promax and iphoneduoinner sequentially. For display_layout choose orientation and an available cutout or keep. Verify actual resolution, font, rotation, capture and app state. Run display_reset and compare both readbacks with the original.
2. Select the installed APK artifact for subsequent app tests. Try jitter with latency=150, variation=50, seconds=10. Compare delay bounds. Exercise intermittent with cycles=2, offline_seconds=3, online_seconds=5. Cancel mid-cycle, read network_state and use online on the original AVD if recovery is pending. gsm_signal accepts asu=0–31 and seconds=1–30 only on a reversible active GSM radio. Arbitrary loss injection and LTE/5G radio changes are unsupported on stock AVDs.
3. Run speed_test, upload_test and ping_test. Use compare_device_network with profile=slow and one probe at a time. Inspect all three results through get_diagnostic_history. Compare before/during/after on both a curl-capable and curl-free image. Ping reports missing ICMP replies and mean absolute successive RTT differences. Filtering can cause missing replies. Use the previously documented local backend mapping for backend_test.
4. runtime_start is the last step of a scenario. Its UID stream runs until cancellation, disconnect or project timeout and occupies the worker. Select another role in a separate run. Poll get_diagnostic_timeline during errors, process restart and relaunch. Stream storage holds 128 recent events and 32 system records, with up to 16 frame positions per event. Android events are correlated by PID, thread, channel and a three-second window. System lifecycle records may predate the session. Use an isolated synthetic fixture to trigger errors. The stream retains numeric frame positions rather than raw payloads. Verify no secrets in evidence. The latest role snapshot is overwritten on the next session. Completed Android receipts follow the regular artifact lifecycle.
5. To opt into up to three automatic screenshots per session, create diagnostic-screens.json in the local ADM data directory with {"PROJECT_ID":{"client":"EXACT_APK_SHA256"}} using the actual values. Use only synthetic screens. Remove the mapping after testing. Structured evidence is captured without screenshot enrollment. Use stop_runtime_monitor(project, role, job, approved=true) or desktop cancellation. A cancelled receipt is expected. Verify recovery and process cleanup.
6. On an already paired iPhone with libimobiledevice, configure the existing iOS project settings. Use start_iphone_monitor(project,device,artifact,approved=true) with the assigned UDID and matching signed iOS archive. Trigger a synthetic error and read_iphone_monitor(project,device,job). Stop using role=iphone. The monitor follows executable-name syslog across PID changes and retains the latest scoped snapshot. It cannot verify installed executable bytes or see private OS logs. Full Apple crash symbolication and source map resolution are unavailable.
