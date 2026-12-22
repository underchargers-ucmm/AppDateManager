# Independent sources

Choose **Projects → Enroll project** and select a source type. Enter the app directory relative to the source root, build adapter, target platforms, and target environment. **Pipeline** takes dependency, test, and build command arguments, one per line. Configure compatible Android signing or iOS development signing in the project, then assign secrets in **Key Manager**.

| Source | Location and revision | Refresh |
| --- | --- | --- |
| Remote Git | Existing GitHub HTTPS URL and tracked branch | Fetch manually or use the existing branch watcher with automatic builds. |
| Local Git | Absolute path to a self-contained Git checkout or bare repo. Choose a branch or use the checked-out branch. An optional full commit SHA pins an initial revision. | Import the checked-out branch's committed history at the approved path. Dirty files stay in the original checkout. |
| Git Bundle | Absolute bundle path, branch when there is more than one, and optional SHA-256 from the handoff. An optional full commit SHA pins an initial revision. | Verify a new full or compatible incremental bundle and apply its reviewed revision. |
| Local Folder | Absolute path to the project tree. ADM creates a content-addressed snapshot after filtering common generated files and local credentials and applying .gitignore rules. | Snapshot the approved folder again, inspect the previous and current revisions, and select either for a build. |
| ZIP Archive | Absolute .zip path and optional SHA-256 from the handoff. ADM detects a single enclosing folder and snapshots the project inside it. | Verify a replacement ZIP, review its SHA-256 and source change count, then apply it. |

Local Git and bundles preserve named branch history. Use a self-contained Git repo or bundle for repositories with linked worktrees or external object stores. Imported revisions with symlinks or submodules are rejected. A ZIP can contain up to 100,000 entries, 2 GiB of extracted data, and 512 MiB per file. Use a project-specific folder or archive with the build inputs and lockfiles. Put local-only material in .gitignore or outside the handoff.

## Source revisions and builds

Automatic refresh for local sources imports or stages updates only. Local Git and bundle branch updates must be fast-forwards. Reusing a known older folder or ZIP snapshot as the head is rejected. ZIP files have no trusted ancestry. Review the provider's revision and checksum before applying a ZIP the first time.

Select **Revision to use** to build an earlier retained revision. **Prepare workspace** creates a separate development checkout at the selection and preserves a workspace that already exists. Build and test commands use ADM's separate build checkout. Explicitly **Approve execution** for the selected local revision after reviewing the source and dependency commands. Then run **Preflight**, **Run tests**, or a local build. New local revisions need their own approval.

For Expo or React Native on Android, configure the local Node/package manager, JDK and Android SDK, and pin the package and signing identity. Expo's local prebuild and Gradle produce APKs and AABs. For iOS, configure the bundle ID, Apple team, authorized device UDID, scheme, Xcode, and CocoaPods as needed. Use **iOS preflight** and **Build iOS development app**. Install a verified build from **Artifacts** on its assigned iPhone. Verify artifacts in **Artifacts** and install/test through the existing assigned device controls. Local native builds use their existing signing and exact-device checks.

When MCP access is granted to the project in ADM, use list_projects, get_project, list_source_revisions, fetch_repository, detect_changes, prepare_project_workspace, run_preflight, run_tests, and start_build. Pass the full revision ID to pin a job. File reads use the workspace's approved relative paths. Path enrollment, candidate acceptance, and exact-revision execution approval are local desktop actions.

## Replaced Local Git repositories

ADM records which Git folder it last imported: its path, creation time, inode, branch and app directory. If the folder at the enrolled path no longer matches, refresh stops and the project card offers **Review repository replacement**.

1. ADM imports the live repository's history into its own managed copy and stages the tracked branch tip. The accepted revision does not change.
2. The card compares revisions, commits, file changes, path, folder ID, branch and app directory, and lists anything to check.
3. **Approve replacement** asks for confirmation, then rechecks the folder, branch tip, project configuration and the exact comparison shown. ADM accepts the revision, records the approval under **Source details**, and queues an ordinary refresh to verify it.
4. **Reject** discards the comparison. The project stays blocked and the accepted revision stays in use.

Every imported branch, not only the tracked one, must contain its earlier tip. ADM refuses unrelated or rewound history and names the branch. To enroll a different path or branch, enroll a new project. MCP callers cannot stage, approve or reject a replacement, and see no paths or folder IDs.

ADM 0.5.20 and earlier recorded the volume number instead of the creation time. macOS can change that number when it restarts, so a project could be blocked although nobody touched its repository. After the update, a project whose recorded number still matches is upgraded on its next refresh. A project that is already blocked needs one review, which reports that only the volume number differs. Older revisions that ran only through Full Development may need their own execution approval after that.

## Bundle handoffs and split files

Ask the developer for the full commit SHA, intended branch, a Git bundle, and a trusted SHA-256 manifest or digest. For an incremental bundle, import the full base first. The new bundle must include the chosen branch and descend from the currently enrolled history. A Git bundle transfers Git history and tracked contents. Review the contents for sensitive files before sharing it.

For a split bundle, first verify every named part against the trusted manifest with shasum -a 256 -c SHA256SUMS. Review the order from the sender and explicitly concatenate the verified parts into a new file, for example cat handoff.bundle.001 handoff.bundle.002 > handoff.bundle. Verify the combined file against the independently supplied full-file SHA-256 before enrolling it as a Git Bundle. ADM accepts a single complete bundle file.

## TRIF handoff

1. Obtain a verified bundle or check the Git repository at ~/projects/trif-round2/. Ask the developer for the full commit SHA and verify it resolves to the intended b79b15d revision. The reported be78bc3 bundle is an older handoff.
2. Enroll as **Local Git** or **Git Bundle**, choose the agreed branch, and enter the full intended commit and trusted bundle SHA-256 when applicable. Choose **Expo**, package and bundle identifier **trif.app**, and the required Android/iOS targets. Start with a development or staging environment.
3. Enter the project's actual dependency and validation commands and toolchain versions. Assign only the necessary test environment and signing inputs through local ADM configuration and Key Manager.
4. Compare ADM's current revision to the handoff SHA, approve that exact revision for execution, then run the local preflight and tests. Build the chosen APK, AAB, or iOS development app. Inspect its package, signing result, and checksum before installing it on an approved test device.
