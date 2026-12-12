# AppDateManager

ADM can enroll and build from Remote Git, Local Git, Git Bundle, Local Folder, and ZIP Archive sources. See [Independent sources](docs/SOURCE_MANAGEMENT.md) and the [0.5.6 release notes](docs/RELEASE_0_5_6.md).

ADM runs local build, validation, and release pipelines for multiple projects. A Tauri v2 desktop app and an optional stdio MCP server use one Python worker and one SQLite database on the Mac. Android compilation uses Gradle on the Mac. Expo Update can upload a compatible bundle through the existing Expo project within its plan allowance.

## Install on macOS

For the signed v0.5.1 build, a safe upgrade from v0.5.0, and the local acceptance steps, follow the [v0.5.1 release procedure](docs/RELEASE_0_5_1.md). The commands below build an unsigned local app for a fresh development setup.

Requires macOS 12 or later, Xcode Command Line Tools, Homebrew, Rust, Node, and Python 3.11 or later. Install Homebrew from [brew.sh](https://brew.sh) first if needed. Run each line from Terminal. Complete the Xcode Command Line Tools prompt before proceeding.

```sh
xcode-select --install
brew install git node python@3.12
curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y --profile minimal
. "$HOME/.cargo/env"
git clone https://github.com/underchargers-ucmm/AppDateManager.git
cd AppDateManager
npm ci
npm run tauri build -- --bundles app,dmg
ditto src-tauri/target/release/bundle/macos/AppDateManager.app /Applications/AppDateManager.app
open /Applications/AppDateManager.app
```

Use `npm run tauri dev` for development. The installer is written under `src-tauri/target/release/bundle/dmg/`. On a Mac with both Rust targets installed, `npm run tauri build -- --target universal-apple-darwin --bundles app,dmg` creates bundles under `src-tauri/target/universal-apple-darwin/release/bundle/` for Apple Silicon and Intel.

```sh
rustup target add aarch64-apple-darwin x86_64-apple-darwin
```

A paid Apple Developer account is unnecessary for this local build. The app is not Developer ID notarized. If Gatekeeper blocks it, use the per-app **Open Anyway** action under **System Settings → Privacy & Security** after verifying your local build. GUI launches use the conventional Homebrew binary locations. For a different Node/JDK/SDK installation, configure its path in Project → Pipeline or launch the development app from an environment with the correct paths.

## First run

1. Open **Environment** and run diagnostics. For Android, install Android Studio, the project-required JDK and SDK platform/build-tools, platform-tools, and Android SDK command-line tools. Add Android Emulator and an AVD for Maestro. Install Maestro separately and ensure it is on the worker's PATH.
2. Use **Enroll project** or import a disabled example from **Settings**. Select the source, adapter, application folder, and pipeline. Commands use one argument per line and run in the application folder. Artifact paths are relative to the enrolled source root.
3. Set up **Key Manager** and Android signing pins before building a signed release. Configure at least one required test command. Select a source revision and run tests/build from **Projects**. Use **Build Queue**, **Live Logs**, **Build History**, and **Artifacts** to check the result.
4. Enable watch mode after a manual build passes. Use **Settings → Worker → Start worker at login** for launchd. The worker continues after the window closes. The menu bar can reopen the window or pause and resume the queue.

Use only trusted repositories and build/test commands. ADM executes them locally with your account's permissions and puts each checkout in its own working directory. The original checkout is kept intact. Keep keystores and private project inputs outside Git. See [release setup](docs/RELEASE.md) for Android, Expo OTA, and TSKR.

### Adapter coverage

| Adapter | Local entry point | Configuration |
| --- | --- | --- |
| Expo, React Native, native Android | Android Gradle wrapper, APK and AAB | Signed output verification. Expo can generate an Android tree for CNG projects. |
| Flutter | `flutter build apk` or `flutter build appbundle` | Configure existing Flutter/Gradle signing. Pin the package and certificates. |
| React, Vite, Next.js | `npm run build` | Select the output directory and required tests. |
| Rust, Tauri | `cargo build --release` | Use a custom command for Tauri bundle packaging. |
| Electron | `npm run dist` | Configure the packaging command and output paths. |
| Native iOS, custom | Operator-configured command and output paths | Configure Xcode workspace and signing locally for iOS. Artifact signing checks, device installation, and OTA for iOS have no built-in adapter. |

Workspaces retain ignored build caches such as `node_modules` and Gradle output. npm preparation can skip a completed `npm ci` when supported lockfiles and tool metadata match. Local `file:` dependencies use normal npm installation. The Gradle wrapper and Gradle home provide native dependency and compilation caching.

Details for background migration, local CLI controls, and MCP are in [worker/README.md](worker/README.md).


### Project development access

Open **Projects → Access** and choose Read Only, Standard Development, or Full Development Access. Existing scoped MCP grants continue until you choose a project profile. Full Development Access enables the project PTY and routine tools for the projects already scoped to the tunnel. **Settings → MCP access** retains those project scopes and existing explicit grants. Restart the tunnel after installing the updated bundle to register the new tools.

Prepare an independent checkout from **Development Files**. **Terminal** opens persistent project shells and keeps the existing recipes available. A shell session uses the scoped checkout and its own temporary home. Networked fetches, SDK installation, device control, signed builds, and releases use the corresponding ADM operations. The protected local shell injects explicitly assigned development credentials and keeps the checkout read-only. **Key Manager** and **Projects → Environment** manage assignments, validation, dotenv imports, and private local exports.

**Artifacts → APK recovery** rechecks retained APKs from failed jobs before registering them. **Live Logs** shows separate receipts for compilation, retention, validation, device checks and registration. **Device Lab** supports individually assigned USB and wireless ADB phones and the existing emulator pair. Use **OTA Updates** to compare a source commit with an installed baseline. Approve an exact MCP publication, rollback, or rollout target from the release approvals panel.

Run the worker and frontend checks from the repository root.

```sh
PYTHONPATH=worker python3 -m unittest discover -s worker/tests
npm run build
```
