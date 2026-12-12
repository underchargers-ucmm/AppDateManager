# ADM v0.5.5 native acceptance

Source: consolidated confirmation and feedback hardening. Automated backend and frontend checks are not substitutes for physical macOS UI acceptance.

- Build signed locally with existing updater signing config; no GitHub release or OTA publication. Use a clean exact main checkout and run cargo check. Preserve the installed app and verified database backup; record which Homebrew and Work tunnel services are running before any replacement.
- Install only with Owner authorization. Quiesce worker and clients, verify backup, replace complete app, restart the original worker and both previously running tunnel services (including com.adm.tunnel-work if present); verify live version and existing projects/emulators. No changes to tunnel credentials.
- Create one disposable folder inside Home (no actual user files). Enroll it for ADM with Scan only: review opens, Cancel and Escape leave roots unchanged, Confirm shows submitting and success after saved readback. Refresh/reopen and verify root persists in list_host_roots. Attempt duplicate enrollment; verify visible error. Test another project cannot see root.
- Revoke only the synthetic root after review; verify absent after refresh. Re-enroll synthetic folder in All supported operations; test harmless scan/new text/move/quarantine/restore only on synthetic files and exact approved plans. No permanent deletion.
- On each migrated module, open review then cancel; verify no side effect. For harmless operations test submission, rapid duplicate clicks, error, completion and persisted state. Never authorize real release, credentials exposure, provider reauthentication or production/device actions merely for UI QA.
- Check permission draft/save and worker/tunnel status without widening grants. Check confirmation controls are not remote targets. If review fails to open, record the exact screen/error.
- Separately audit remaining legacy non-confirmation controls for action-specific pending/success/error behavior. Do not mark app-wide button QA passed until these checks have evidence.
