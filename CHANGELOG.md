# Changelog

## 0.5.7

- Owner Host Access: one local switch lets authorized MCP connections manage host files (binary, large, resumable, archives), run shell commands and durable background jobs, and use a persistent host PTY.
- ADM self-maintenance: health diagnostics, worker/tunnel/app restarts, and a supervised fetch → test → build → verify → install → health → automatic rollback from source.
- Remote project registration; new projects inherit the owner's default profile and the caller's MCP grants.
- Full Development Access adds host_files, host_terminal, register_project and maintain_adm (effective only while Owner Host Access is on).

[Owner Host Access](docs/OWNER_HOST_ACCESS.md)

## 0.5.6

- Enroll and build from Remote Git, Local Git, Git Bundle, Local Folder, and ZIP Archive sources.
- Verify local source updates, browse retained revisions, and approve an exact revision for execution.
- Track source and build provenance in artifact records.
- Show enrollment progress and errors, and capture Projects evidence through the scoped Desktop UI Bridge.
- Retain existing project records, SQLite schema 3, MCP protocol 6, and the signed desktop release workflow.

[0.5.6 release and installation instructions](docs/RELEASE_0_5_6.md) · [0.5.5 release notes](docs/RELEASE_0_5_5.md)
