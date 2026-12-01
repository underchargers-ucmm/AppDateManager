# Regression Guard

Local contract registry in the existing SQLite settings. Independent per project/repository. Create nested features with explicit behavior and relative path rules. Local owner reviews protection changes. MCP can read and edit unlocked contracts with separate scoped grants; no remote unlock. Protected and locked ancestors block writes to registered descendant paths through ADM's managed file writer. Read and diff still work.

This is a first-stage guard, not a GitHub branch rule, semantic regression detector or OS filesystem sandbox. External GitHub edits, arbitrary terminal recipes, code generation and direct filesystem edits are not intercepted. Use test contracts and actual regression checks in addition to path protection. No automatic claim that a feature works. Cloud replication and test-result associations require desktop cloud sync integration.

## Pipeline source protection

A locally reviewed, exact fetched commit can be pinned for a specific registry revision. Build/test/preflight/OTA jobs compare protected literal Git paths against that baseline, including changes introduced externally through GitHub. A changed registry requires renewed local review. ADM refuses terminal recipes while any protected paths are registered because arbitrary approved shell programs cannot be securely confined by a file-path list. Protection is not a GitHub server-side branch rule or an OS sandbox; external edits can still happen, but guarded ADM pipelines will refuse changed protected source. No silent baseline advance.

## v0.5.1 review and validation

A feature can name dependency paths and required ADM unit, integration or UI checks. A protected parent covers its recorded descendants. Managed writes and ordinary pipelines check the registered paths and dependencies. A candidate pipeline reports affected feature names when registered dependencies change.

Review and fetch the proposed head, then run **Validate reviewed head** against the exact commit. This local action runs only the required configured test commands. It stores the source commit, registry revision, project configuration revision, successful job and checks in SQLite. **Pin reviewed head** requires matching evidence for protected contracts with configured checks. Review older contracts and add check requirements where needed. The history records feature edits, validation receipts and pinned baselines.
