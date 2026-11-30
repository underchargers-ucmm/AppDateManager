# ADM cloud synchronization contract

Hosted project: appdatemanager (noxnlmaiozclakrvfjyg), separate from all managed application backends.
URL: https://noxnlmaiozclakrvfjyg.supabase.co

## Boundary

SQLite and the local worker remain authoritative for job execution, permissions, signing, artifacts, test devices and process locks. Supabase stores only sanitized metadata. Cloud records must never dispatch commands, change release authorization or override local locks. No service-role or secret API key in a desktop bundle; use the project's publishable key and an authenticated user's access token. Store refresh tokens in Keychain; do not sync them. Sign-out clears local cloud session and isolates the previous owner's pending outbox. Never sync raw logs, credentials, customer data, arbitrary config JSON, absolute filesystem paths or binary artifacts.

This backend supports one authenticated owner across installations and agent sessions. Cross-account sharing/team membership is not implemented. Anonymous Auth sessions and the anon database role are rejected.

## Metadata replication

- Public metadata tables: adm_projects, adm_installations, adm_sessions, adm_features, adm_notes, adm_job_summaries, adm_test_results.
- Read-only direct access with owner-scoped RLS. Create/update using RPC only.
- Use stable UUIDs for local-to-cloud IDs. Register project and installation before dependent records, and parent features before children. Do not replace stable IDs on retry.
- RPC adm_sync_push(p_table, p_id, p_expected, p_operation, p_patch). p_expected=0 means create; otherwise use the exact last confirmed revision. p_operation is a stable UUID generated once per attempted mutation, retained in the durable outbox until acknowledgement. p_patch contains only the approved metadata fields, not owner_id, id, revision, sync_seq or timestamps managed by the server.
- Response status=applied returns id, revision and sync_seq. Identical operation replay returns the original receipt during its retention period. Reusing a recorded operation ID with different input is rejected. Conflict returns status=conflict and the current row (null if absent). Preserve both versions and resolve explicitly; do not silently overwrite.
- Project/installation/local-job relationships cannot be reassigned after creation through this API. Feature parents are constrained to the same project and cycles are rejected.
- RPC adm_sync_pull(p_after=0,p_limit=50) returns items [{table,row}], next_cursor and has_more. Limit 1–100; owner-specific commit-ordered cursor. Advance only after applying the entire page and cursor together in one local SQLite transaction. Pull again while has_more is true. Do not skip a page or advance on network failure. Feed is latest-state, not a complete audit-event history. Archived records remain as tombstones. Preserve outstanding local edits when pulling a newer server revision.
- Local outbox, per-owner cursor, backoff, token refresh, conflict presentation and offline tests are desktop-client responsibilities. No polling or background worker has been enabled in Supabase.

## Cooperative leases

RPC adm_resource_lease(p_action,p_project,p_resource,p_session,p_lease,p_fence,p_ttl=60).
Use canonical project-scoped resource names, e.g. workspace:main or device:client. Resource names are lowercase and validated. All participants must agree on resource naming and overlapping resources; these leases are cooperative, not hierarchical or a replacement for local locks. Keep local permissions and process/device locks authoritative.
- acquire: active session UUID, fresh lease UUID, TTL 15–300 seconds. Returns acquired or busy; identical acquisition retry while held returns existing lease.
- renew: exact session, lease UUID and fencing token. Renew before expiry. On lost/expired, stop the coordinated operation and reacquire explicitly with a fresh UUID. Never retry an expired acquisition UUID.
- release: exact session, lease and fence. Stale holders cannot release a successor. Releasing expires the lease without deleting its fence history.
- inspect: returns held/available, session, fence, expiration; does not expose lease UUID.
- Offline: local work can continue if safe under local locks, but shared coordination cannot be guaranteed offline. Never begin a cross-installation conflicting mutation if cloud lease is unavailable; do not use a lease to authorize a production operation.

## Storage and maintenance

RPC adm_metadata_usage() returns owner-scoped approximate row bytes/counts per table, including private sync bookkeeping. This is NOT actual Supabase billable database size. Use provider dashboard/admin measurement for capacity alerts (70%, 85%, 95% of the configured quota). Do not embed an admin token just to measure database size.
RPC adm_metadata_maintenance(p_receipt_days=90,p_archive_days=180,p_limit=100,p_apply=false):
- Preview is the default. Apply only when explicitly authorized by the owner or a separately enabled retention policy.
- Applied-operation receipts older than the configured period (minimum 90 days) are removed in bounded batches. Clients must resolve older unresolved outbox operations by reading current state; indefinite idempotency receipt retention is not promised.
- Old terminal job summaries are archived (minimum 30 days), not deleted; all content is retained and archive changes participate in sync. Archival is not a disk-space reclamation mechanism.
- No automatic deletion of notes, protected features, test results or project metadata. No scheduled cleanup installed.
- p_limit is 1–500 per category. No file storage is required for this metadata system.

## Hosted installation and validation

Hosted migration records (UTC):
- 20261130021047 adm_cloud_metadata_foundation
- 20261130021550 adm_versioned_metadata_sync
- 20261130021754 adm_cooperative_resource_leases
- 20261130021904 adm_metadata_retention_and_pagination

The original foundation SQL was committed with filename timestamp 20261130021000 while the hosted MCP migration generated 20261130021047. Its SQL is already applied. Do not rerun it on the hosted project. Reconcile that filename/version before using CLI migration push; do not repair history blindly. The three subsequent filenames match their hosted versions.

Hosted rollback-only integration test passed 2026-11-30: create, idempotent replay, operation mismatch, revision CAS, direct write denial, feature-cycle rejection, multi-page and single-table pagination, lease acquisition/contention/renewal/release/fencing, expired lease renewal refusal, retention preview/archive, owner byte estimation, cross-owner read/mutation/lease isolation and anonymous Auth denial. Two synthetic auth rows and all fixture metadata were rolled back. Postflight verified zero auth users, projects, leases and receipts, seven public RLS tables and zero anonymous ADM RPC grants.
Security advisor: three informational RLS-with-no-policy findings on deliberately private, deny-by-default tables. Performance advisor: 14 informational unused indexes on an empty database. No warning/error-level findings at this check.

## Desktop implementation handoff

Build the authenticated desktop client against these five RPCs, with isolated account state, durable SQLite outbox/cursor, operation UUIDs and revision checks, explicit conflict handling, metadata allowlisting, local-first execution, lease renewal/loss handling and retention preview. Verify actual sign-in, sign-out, offline recovery, duplicate submission after connection loss, conflict across two installations, and native Mac acceptance. A hosted SQL integration pass is not an end-to-end desktop or Auth-provider test. Cloud sync must be optional and disabled until configured. No TSKR production backend changes.
