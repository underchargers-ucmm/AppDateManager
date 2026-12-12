# Project cleanup (source candidate)

This module inventories regular files inside an existing, prepared ADM development workspace and its locally approved `workspace_paths`. It is not a whole-Mac file browser. External folders (including `~/Sites`) use the separate locally enrolled Host File Manager module; see `HOST_FILE_MANAGER.md`. No directory-tree deletion or permanent purge is exposed over MCP.

1. `scan_project_cleanup(project, path, limit)` inventories bounded candidates and identifies matching SHA-256 within the scan. It does not prove that a source file is dead or an artifact obsolete. Review context, tracked history, and references before selecting. The result identifies partial scans; use narrower approved directories for large projects.
2. `get_cleanup_plan(project, scan_id, paths)` records the exact selected file hashes and returns a short-lived plan.
3. After explicit Owner approval of that plan, `delete_project_files(project, plan_id, approved=true)` removes files from the active workspace by moving them to private recoverable quarantine. It rechecks permissions, scope, regression protection, cloud lease, and file identity. It does not reclaim disk space. It never permanently deletes data.
4. `get_cleanup_history(project)` shows receipts and whether a quarantined file remains. Interrupted or partial batches require review; never assume every planned file was moved.
5. After explicit approval, `restore_project_files(project, batch_id, paths, approved=true)` restores selected original files without overwriting existing destinations.

Scan and plan share `scan_project_cleanup`; deletion and restoration are separate explicitly granted operations. All known operations are included when the local owner selects all permissions and saves the reviewed grants. Existing profile restrictions and separate action approval remain. New capabilities are not silently granted to all future projects. Restart/reconnect MCP after the tested bundle is installed. Do not use an interactive terminal to bypass scope.

## Validation before merging or installing

Run the new cleanup tests with the actual ADM dependencies, the complete worker test suite, `npm run build`, macOS file-system tests, and MCP discovery/permission acceptance. Check the local project branch and scope, confirm the UI's all-operation counts, and test with disposable fixture files. Never test removal on live source, credentials, or production assets. Do not commit until validation passes; update SESSION_STATE.md, then fast-forward push directly to main using the repository's established policy.
