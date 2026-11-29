# ADM v0.4.0

## Build and install once

On the ADM Mac, use the existing AppDateManager checkout and the existing updater key pair. Allow jobs to finish before installing. Use Xcode Command Line Tools, Rust/Cargo, Node/npm, and Python 3.11 or later.

```zsh
git switch main
git pull --ff-only origin main
git rev-parse HEAD

adm_notes="$(mktemp -t adm-release-notes)"
printf '%s\n' 'ADM 0.4.0 adds scoped desktop control, Device Lab, MCP permissions, and build recovery.' > "$adm_notes"
export TAURI_SIGNING_PRIVATE_KEY="$HOME/.adm-updater.key"
read -s 'TAURI_SIGNING_PRIVATE_KEY_PASSWORD?Existing ADM updater password: '
export TAURI_SIGNING_PRIVATE_KEY_PASSWORD
printf '\n'
python3 scripts/build-desktop-release.py --public-key "$HOME/.adm-updater.key.pub" --notes "$adm_notes"
unset TAURI_SIGNING_PRIVATE_KEY TAURI_SIGNING_PRIVATE_KEY_PASSWORD
rm -f "$adm_notes"
```

The script runs source checks, builds the macOS application, checks the bundled worker against a fresh temporary database, and stages the DMG, updater archive, signature, and manifest in `dist/desktop-release/0.4.0/`. Install the DMG at the current `/Applications/AppDateManager.app` location. For distribution outside the release Mac, configure Apple Developer ID signing and notarization in the release environment. GitHub release publication requires separate approval.

Open ADM and confirm the worker and existing projects are visible. In **Settings → MCP permissions**, choose the Homebrew installation, select the intended projects, and use **Authorize routine operations**. Use **Connect and restart tunnel** once. ADM can attach a private, locally owned Homebrew configuration with the existing MCP command and grants on one line. It retains the existing client identity and credentials. Once the connector rediscovers the tools, call `get_adm_capabilities` and refresh the page to confirm its response. Changes to the saved project grants take effect in the connected process.

## Use and verify

- Select a project and enable **Remote UI** to allow scoped interaction through MCP. A desktop hierarchy gives target IDs for navigation, job links and persisted log search. Use the screenshot receipt on Dashboard, Build Queue, Live Logs, Build History or Artifacts. macOS may prompt for Screen Recording access.
- Use an installed Android image to create a new dedicated pair in **Device Lab**. Projects with an existing pair retain it. Authorize the pair locally, keep test identities on their assigned devices, and install the selected verified APK. Desktop receipts and MCP results identify the role, operation and evidence.
- In **Projects → Preflight**, run the check against the fetched commit. View the failure class and recovery state in **Live Logs**. Bounded retries cover classified transient errors. Queue a fresh check after changes to saved settings. Artifacts can be inspected or exported to a local ZIP with a checksum manifest.
- Complete macOS acceptance using the installed bundle. Exercise a visible-window capture, connector revocation, both AVDs, logcat, gallery indexing, camera, GPS, and restoration after an interrupted network test. Use physical devices for production app acceptance.

## TSKR production configuration

Use the existing TSKR Android project. ADM runs the pinned checkout's Expo configuration with the same environment used by its build pipeline. Set the following in the project and local credentials using the values already approved for that project.

| Input | Setting |
| --- | --- |
| Build target | `TSKR_BUILD_TARGET=production` |
| Canonical backend | `EXPO_PUBLIC_TSKR_V2_STAGE=shared-v2`, `EXPO_PUBLIC_TSKR_V2_HOSTED_LIFECYCLE=true`, `EXPO_PUBLIC_TSKR_V2_SUPABASE_PROJECT_REF=hosvncalahnhfmjyqgar`, `EXPO_PUBLIC_TSKR_V2_SUPABASE_URL=https://hosvncalahnhfmjyqgar.supabase.co` |
| Local keys | `EXPO_PUBLIC_TSKR_V2_SUPABASE_PUBLISHABLE_KEY`, `EXPO_PUBLIC_MAPBOX_ACCESS_TOKEN` |
| Android identity | Registered production package and approved positive version code, matching ADM package and certificate pins |
| Toolchain | Node 22.16+, within Node 22, JDK 17, SDK 36, Build Tools 36.0.0, NDK 27.1.12297006 |

The project can import only explicitly listed variables from a local dotenv file. Existing configured values and Keychain inputs take precedence. Enter the file path and variable names in **Projects → Pipeline**. Keep signing passwords in **Credentials**. For production Firebase, configure the approved Android Firebase file when required by the verified source and package.
