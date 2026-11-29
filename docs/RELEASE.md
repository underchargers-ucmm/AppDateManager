# Android and Expo release setup

## Android

- Enter the existing Android package ID and both certificate fingerprints. Use `apksigner verify --print-certs path/to/existing.apk` against the approved installed or shipped APK and verify the keystore alias with `keytool -list -v -keystore /path/to/key.jks -alias ALIAS`.
- Enter the absolute existing keystore path and alias. Use **Credentials** for `ADM_STORE_PASSWORD` and `ADM_KEY_PASSWORD`. Default Gradle builds use an init script for release signing. Custom build commands can read `ADM_KEYSTORE`, `ADM_KEY_ALIAS`, and the two passwords from their environment if a keystore is configured.
- Pin your minimum Android version code from the last shipped version and set the next version through the project's existing Gradle or Expo configuration. ADM validates artifacts against recorded versions and rejects version-code reuse across different commits under the same signing identity. Capture the installed Expo baseline to include its version in the comparison.
- Configure bundletool for AAB inspection. Play App Signing can use distinct upload and installed APK keys. Use separate ADM targets for different pinned Android signing identities.
- Optional GitHub distribution uploads an accepted artifact to an existing draft pinned to its exact build commit. A manually pre-created draft and an explicit upload approval are required.

## Expo OTA

Install the release tooling on the Mac with `npm install -g eas-cli@27.11.0`. Use the project and profile already configured by the app, pin the exact Expo project UUID and channel, and add `EXPO_TOKEN` in **Credentials**. ADM uses the Android **fingerprint** runtime policy and expects the installed APK to embed the fingerprint asset. For tracked native Android projects, the release channel has to come from the existing native configuration. For CNG, ADM only applies the configured channel to the generated manifest in its own work directory.

1. Connect the device running the approved baseline and run `adb devices`. In **OTA Updates**, select the project and capture the installed APK using its device serial. ADM verifies the APK signer, package, embedded fingerprint/runtime, and project URL/channel.
2. Fetch the target commit. A matching release can use OTA after the configured tests pass. With Maestro configured, ADM compiles, inspects, installs, and runs tests against a matching APK first. If native identity changes, build and physically verify the replacement APK, then capture the new installed baseline.
3. Authorize publication for a specific commit/channel or configure automatic OTA after manual acceptance. Use a rollout percentage below 100 for an initial update-based rollout. The default is 100%. Use **Advance rollout** on the active update to increase its percentage. ADM checks the live channel mapping and guards the actual EAS runtime resolution before a group is created. Current automated publication supports Android on a single branch mapped to an active channel, with standard Expo Updates signing configuration. Any different setup needs an explicitly supported workflow.
4. Use **Reconcile** for a release with unknown outcome. ADM searches the configured branch for its unique marker or verifies a supplied group UUID. If a matching Expo record cannot be verified, the target remains blocked. Avoid resubmitting the update outside ADM while its outcome is uncertain.
5. **Roll back to this update** republishes a prior verified group for the same project, channel, branch, and runtime. Set active rollout changes in Expo's dashboard before republishing when required by EAS. Physical-device acceptance is separate from automated tests.

## TSKR templates

The TSKR Android template uses the existing company Expo project, production build profile/channel, and canonical Supabase URL from TSKR source. The production package and signing pins are operator inputs. Enter the verified package in Android settings and as `TSKR_PRODUCTION_ANDROID_PACKAGE`, and set `TSKR_PRODUCTION_VERSION_CODE` in the project environment. Enter the existing Mapbox and canonical publishable environment values using the project credential screen. Authenticate private GitHub fetches with a repository-scoped `GITHUB_TOKEN` or an existing Git credential helper. Keep watch and OTA authorization disabled until the actual installed baseline and Android signing identity are verified.

The TSKR Admin template builds the existing `react-admin` app to a local artifact with that repository's test and production build commands. The templates do not provision a backend or configure a hosted deployment.

## ADM desktop software releases

See [Desktop updates](DESKTOP_UPDATES.md) for the local signed release and recovery procedure. This does not publish Expo updates.
