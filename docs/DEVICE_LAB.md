# Device Lab foundation

Use two distinct Google Play-enabled AVDs matching the Mac architecture. Create dedicated Google test accounts and sign in manually. No Google credentials are stored or sent through MCP. Assign AVD names and distinct serials in Device Lab. A serial alone is not proof of the actual running AVD or Google identity; verify manually.

Android verification displays the last fetched SHA and successful matching test/build receipts, package and signing pins, version floor and recorded artifact version, and local SDK/JDK availability. Recorded artifact metadata is not live file verification. Production backend verification requires separate evidence. The existing build gate remains authoritative.

The additive, read-only get_device_lab MCP tool requires an explicitly scoped project and exposes only assigned device identifiers and verification status. Existing write grants, tunnels, scheduler, and release gates are unchanged. The updated MCP process must be loaded before the new tool becomes available. Preserve the existing tunnel configuration. Multi-device execution, emulator streaming, remote device control, account creation and automated cleanup are not part of this foundation.

Validation: run npm run build and python3 -m unittest discover -s worker/tests -v before installing the updated macOS bundle.
