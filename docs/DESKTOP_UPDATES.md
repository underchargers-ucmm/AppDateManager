# ADM desktop updates

For the current installer, see [ADM v0.4.0](RELEASE_0_4_0.md).

This is separate from the Expo OTA feature. Desktop updates use Tauri's native updater and a pinned minisign public key. No network-supplied code or Git pull is executed to update the installed application. Updates require a newer stable signed version; no automatic publication or installation. Settings > AppDateManager updates checks the GitHub Releases manifest and shows release notes.

## First signed bootstrap (macOS only)

1. Use a clean checkout of main. Run npm ci. Resolve the new Rust dependency with cargo generate-lockfile --manifest-path src-tauri/Cargo.toml (or cargo check --manifest-path src-tauri/Cargo.toml to retain existing pins where possible). Review and commit Cargo.lock before release. Run cargo check --locked and the worker tests on macOS.
2. Generate a dedicated updater key on the release Mac: npm run tauri -- signer generate -w "$HOME/.adm-updater.key". Keep the private key and password outside Git, and back them up securely. Never share them in chat. The .pub file is the public key.
3. Set TAURI_SIGNING_PRIVATE_KEY to the absolute private key path and supply TAURI_SIGNING_PRIVATE_KEY_PASSWORD via a local secure prompt. Run python3 scripts/build-desktop-release.py --public-key "$HOME/.adm-updater.key.pub" --notes /absolute/path/to/release-notes.txt. The build pins the public key and produces a version-bound signature. The local signing environment is not the Android keystore. Apple Developer ID signing/notarization is separate and should be configured for distribution.
4. Test the resulting app and DMG locally. Before replacing version 0.1.0, wait until every job finishes, pause the old queue, quit the app, stop the tunnel and stop the old worker (including its login agent if enabled). Back up jobs.sqlite with SQLite's backup command and keep the old app bundle. Install the new app at the same /Applications/AppDateManager.app path. Restart the worker and tunnel and verify the existing projects, credentials, and jobs. Resume the queue deliberately.
5. Create a GitHub draft release tagged v0.2.0 at the exact tested commit, attach the staged archive, signature, latest.json and DMG. Review and publish deliberately. Do not reuse versions, overwrite a published signature, publish a prerelease as latest, or publish with a different key. For later releases bump the version in tauri.conf.json and repeat the signed build. The release script stages the native architecture only; merge manifests explicitly before distributing to additional architectures.

## Subsequent updates

Check and approve the release in Settings. The native updater verifies the downloaded bytes and version, then atomically reserves the idle queue in SQLite. The queue stays paused during installation and its prior pause setting is restored only when the expected version starts. The worker is asked to re-exec before accepting more jobs. The database, credentials and tunnel configuration are outside the app bundle. If the MCP server was kept alive across the update, its write calls fail closed until the existing tunnel service is restarted (brew services restart openai/tools/tunnel-client). This requires local device acceptance; no automatic service restart is assumed.

## Recovery

If installation fails or ADM crashes, the persistent update reservation intentionally blocks new jobs. Do not clear it while any installer or old application instance is active. Verify the installed signed app and bundle version, restore a known-good local app backup if needed, and inspect the pending record in jobs.sqlite. Prefer completing the expected signed version. To recover the old version after verifying the app and stopping worker/tunnel, use SQLite in a transaction to restore the prior pause state from self_update_pending and set that setting to JSON null; then restart ADM and the tunnel. Back up the database first. Release rollback is a new higher-version signed release built from the last known-good source; no insecure downgrade switch. Fully automatic rollback and health watchdog are not implemented.
