# Host File Manager — review candidate

Baseline: `82d713244867859cf24bd62f144f107bc1df4db1` (main). This combined patch supersedes the earlier project-cleanup patch. Do not apply both. No native app installation or live grants are changed by the source patch.

## Local enrollment and permissions

In Settings → MCP permissions, review and save all available permissions for the desired project(s), then use Host File Manager to enroll `~` (the actual Mac user's Home), `~/Sites`, or a specific mounted external-volume directory. Select Scan only, Scan and read text, or All supported operations. The external host grants (`scan_host_files`, `read_host_file`, `manage_host_files`) are separate explicit operations; use an existing full development profile or explicit legacy grants as appropriate. They do not automatically expand to new projects. Granting All in the tunnel does not enroll any host directory, grant macOS Full Disk Access, bypass TCC, or approve a mutation. Settings remains local-only. Revocation blocks future actions and invalidates pending plans. Quarantine remains on disk; recover revoked-folder contents locally.

No root `/`, other users' home, system folders, hidden paths, Git internals, sensitive ADM state, `Library`, credentials, signing files, known database files or migration/governance paths. File access cannot recognize every possible private file by name/content; use narrowly enrolled folders when possible. Enrolling Home is broad access, not a guarantee that every file is readable. No symlink or hardlink traversal, no nested mount traversal, no arbitrary commands, and no remote enrollment/approval. External files are not the managed development checkout; use existing project-aware tools for protected source workflows. Do not treat duplicate bytes as evidence a file is obsolete. Files are never removed automatically.

## MCP workflow

- `list_host_roots(project)` lists enrolled IDs and modes. `list_host_directory(project, root_id, path, after, limit)` browses one directory and returns a cursor; paths are relative to the selected enrolled root.
- `scan_host_files(project, root_id, path, limit)` inventories candidate files, hashes for exact duplicate detection within a bounded scan, and reports partial or skipped coverage. Use narrower folders or paginated browsing for large trees. A scan is not a complete disk usage inventory; protected/oversized files are skipped.
- `read_host_file(project, root_id, path)` reads bounded, non-credential UTF-8 text only. No arbitrary binary reads.
- `prepare_host_file_operation(project, root_id, operation, scan_id, paths, destination, content, batch_id)` freezes one exact short-lived plan. Operations: `remove` (selected scan paths), `move` (one scanned file, same enrolled volume, unused destination), `write` (new text file only, unused destination), `restore` (exact batch and original paths). No recursive directory deletion or overwrite. Existing-file edits still use project-aware revision-checked operations or local editor; this initial host write mode does not replace existing files.
- Owner refreshes Settings → MCP permissions → Host File Manager and approves the exact plan once. `execute_host_file_operation(project, root_id, plan_id, content)` requires that local approval and current grants; no `approved=true` remote shortcut. For a write, supply the exact reviewed content again. Approval is single-use and expires. If a file changes, scan and review again.
- `get_host_cleanup_history(project, root_id)` reads quarantine receipts. Removal moves to a private `.adm-file-quarantine/<root-id>/<batch-id>` on the same volume. Restore never overwrites. Recovery after interruptions may need local inspection. Quarantine does not free disk space; permanent deletion is intentionally local-only. Filesystems that do not support safe permissions/hardlinks may reject operations; no fallback to unsafe deletion.

## Validation and release

Run full worker and frontend tests against current main, plus actual macOS native filesystem and permissions acceptance. Reconnect MCP after the updated ADM bundle is installed. Use only synthetic test directories for acceptance. Update SESSION_STATE.md with actual results, then fast-forward push validated code to main with `[skip ci]`. Do not install over the existing owner instance without approval.
