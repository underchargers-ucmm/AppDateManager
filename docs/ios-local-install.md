# Local iPhone install (development-only)

Configure the locally approved project environment in ADM Projects:
IOS_BUNDLE_IDENTIFIER (matching the pinned source), IOS_DEVELOPMENT_TEAM,
IOS_DEVICE_UDID, IOS_SCHEME, and optionally IOS_ALLOW_PROVISIONING_UPDATES=true
(default false; true permits Apple development provisioning/device registration).

Requires full Xcode, valid Apple Development identity, paired Developer Mode
device, CocoaPods where applicable, and configured prepare/test commands.
Expo requires ios.bundleIdentifier in source; the worker does not guess it.

Use start_build(project, sha, format="ios-app") through MCP. This creates
a checksum-recorded ZIP of the signed .app, not an IPA. Inspect its receipt,
then call install_ios_app(project, artifact, device, approved=true). The
existing assigned-device grant and exact local device configuration apply.
No mirroring, launch, OTA, or store submission. Existing Android defaults
are unchanged. Desktop build controls remain Android-oriented in this phase.
A packaged ADM update and tunnel restart are required before using the new tool.
