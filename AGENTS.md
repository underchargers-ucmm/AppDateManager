# AppDateManager — agent instructions

Read `SESSION_STATE.md` first. It is the single authoritative continuation record. Historical detail lives in `docs/`.

## Project notes

- Tauri v2 desktop (`src/`, `src-tauri/`) with a Python worker (`worker/`) that owns all job execution and the local SQLite store.
- Version lives in `package.json`, `package-lock.json`, `src-tauri/tauri.conf.json`, `src-tauri/Cargo.toml` and the `appdatemanager` entry of `src-tauri/Cargo.lock`. Keep them identical.
- Validation: `PYTHONPATH=worker python3 -m pytest -q worker/tests` (MCP tests need `pip install -r worker/requirements-mcp.txt`, i.e. `mcp<2`), `npm ci && npm run build` (typecheck + Vite), `cargo check` in `src-tauri/` on macOS.
- Never weaken permission grants, release approvals, signing pins, exact-device authorization or credential-form protection. Never touch the Owner's local ADM database, Keychain or signing keys from source changes.
- Do not publish GitHub releases, OTA updates or install over the Owner's running ADM without explicit approval.

# STRICT MAIN-ONLY DEVELOPMENT POLICY

**Owner-mandated policy. Effective December 9, 2026.**

This policy applies to Claude, ChatGPT, Codex and every other AI coding agent working on this repository.

## Mandatory development rules

1. Main is the sole authoritative development branch.
2. Fetch the latest remote main before starting any implementation.
3. All new implementation must start from the latest main.
4. Work directly on main.
5. Creating new development branches is strictly prohibited unless the Owner explicitly authorizes an exception.
6. Do not create temporary feature, QA, remediation, continuation, experiment or agent-specific branches without explicit Owner authorization.
7. Do not create branches merely because a task is complex, spans multiple sessions or involves multiple modules.
8. Do not create branches merely because another agent is working on the repository.
9. Coordinate simultaneous work through explicit file ownership, module ownership and SESSION_STATE.md.
10. Do not continue from an outdated or abandoned checkpoint.
11. Do not overwrite previously validated changes.
12. Do not reconstruct completed functionality without a verified defect.
13. Read SESSION_STATE.md before making source changes.
14. Review existing implementation and relevant documentation before modifying a feature.
15. Update SESSION_STATE.md after every meaningful implementation checkpoint.
16. Validate each coherent implementation batch before pushing.
17. Push validated checkpoints directly to remote main.
18. Use `[skip ci]` where required by the approved local validation workflow.
19. Never force-push main.
20. Never rewrite shared main history.
21. Never blindly resolve merge conflicts using ours or theirs.
22. If remote main advances during development, reconcile the new changes and revalidate before pushing.
23. Do not leave completed implementation stranded in an agent's local workspace.
24. Do not allow multiple agents to modify overlapping files independently without coordination.
25. If simultaneous work cannot be coordinated safely, stop editing the conflicting files and resolve ownership.
26. A failed validation must be corrected before declaring implementation complete.
27. Never weaken tests simply to obtain a passing result.
28. Source implementation, automated validation, native compilation and physical-device acceptance must be reported separately.
29. Unverified functionality must remain safely disabled until authorized.
30. Source-code integration does not constitute production deployment approval.
31. Preserve all previously working core features.
32. Do not activate production payments, OTA updates or deployments without the appropriate authorization.
33. Preserve existing security and privacy safeguards.
34. Avoid unnecessary abstraction, unrelated refactoring and duplicate implementation.
35. All future branch exceptions require explicit Owner authorization and a documented consolidation plan.
36. Once an authorized temporary branch is successfully consolidated and no longer required, remove its redundant remote reference.
37. The absence of an external dependency does not justify abandoning independently implementable work.
38. Never fabricate validation results.
39. Do not reset a repository to an older implementation checkpoint merely because an agent has stale context.
40. Main must always be the first reference consulted when determining the current implementation state.

If any existing repository instruction conflicts with this Owner-mandated main-only policy, this policy takes precedence for repository development workflow.

Do not silently circumvent this directive.

## Device diagnostics continuation

Keep diagnostics in the assigned Device Lab queue. Restore display on the original AVD before reassignment. Retain exact APK checks for app probes and monitoring. Keep test URLs under local control, discard raw runtime messages and validate evidence isolation across both roles. Source tests and installed ADM results must be tracked separately. Follow docs/DEVICE_LAB.md for pending native checks.

### Streaming and network acceptance

Use a dedicated synthetic application when testing automatic evidence. Keep capture consent local and bound to project, role and signed APK hash. Preserve the worker process guard, stream limits and exact device grants. Never infer device throughput from host tests or emulator presets. Use the owner's existing connection for acceptance. Native installation and release builds require separate owner handling.


## Mandatory action feedback QA

Every interactive mutation must use a visible in-app review when consequential (do not rely on browser-native window.confirm), explicit submitting state with duplicate-submit prevention, persisted-state verification where available, and visible success/cancellation/failure feedback. Keep local consent and exact-plan approval intact. Validate click → confirm → submit → result, cancellation, duplicate click, errors, and refresh/reopen persistence in the actual desktop UI before marking UI QA complete. Apply to new and revised modules; audit existing legacy actions separately.
