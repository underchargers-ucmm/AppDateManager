# AppDateManager 0.5.2

- Persistent independent pickup/start and drop-off/destination GPS presets per dedicated emulator role, including bounded synthetic travel simulation. Slot A is restored on ADM-controlled boot/restart; existing saved seed becomes A. No production app changes.
- MCP permission selection includes the full available catalog; explicit local review, project scope and release approvals still apply.
- macOS sandbox executable startup permits reading the exact root directory, not its descendants; terminal shutdown closes PTY resources and performs bounded guard cleanup.

Use the existing local signed build procedure in [0.5.1 release documentation](RELEASE_0_5_1.md), substituting version 0.5.2, these notes, and the exact reviewed 0.5.2 source commit. Use the existing updater key; never generate a replacement or share secret key material. Stage artifacts locally only. Finish active jobs, pause the queue, quiesce ADM worker and tunnel, take a private verified SQLite backup, replace the app at its standard location, restart existing services, and verify version, project grants, metadata and actual emulator acceptance before resuming. No schema version change is intended. No GitHub release publication is required for this local installation.
