# AppDateManager (ADM)
Local-first multi-project build manager for macOS. No EAS Build or GitHub Actions required.

## Run
Install Xcode command line tools, Rust, Node.js, Git, and Android SDK/JDK as required by your project. Run npm install, then npm run tauri dev. To package locally run npm run tauri build -- --bundles app.

## Configure
Clone a trusted project separately, configure its absolute checkout path in ADM, and specify a branch. The checkout must be clean. ADM fetches and checks out the exact remote commit (detached HEAD). Never use a checkout containing unpublished work. Commands run with your local permissions; only configure trusted repositories. Configure existing signing through the project's Gradle configuration outside Git, and authenticate EAS CLI locally. Never enter secrets in command arguments.

The dashboard runs a validation command before the configured build. Auto polling is opt-in and only operates while ADM is open. Builds are serialized. A successful commit is recorded per project. Manual runs can retry. Logs are local and may contain sensitive command output.

OTA publishing is deliberately manual in this MVP: verify the installed runtime version and channel independently before publishing. The app does not yet verify certificate identity or runtime compatibility. A native change requires a new APK; never override the runtime fingerprint to force compatibility. See docs/RELEASE.md.

This is a source MVP, not a tested macOS installer. SQLite, Keychain integration, background launchd, automatic OTA classification and MCP remain future work.
