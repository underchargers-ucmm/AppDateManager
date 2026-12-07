# Standalone QA: Appium bridge (phase 1)

The local operator starts Appium on 127.0.0.1:4723 and creates a native Android UiAutomator2 session in Inspector with explicit udid, appPackage, noReset=true and fullReset=false. Keep the target app foreground. Copy the Inspector session ID locally and include it as appium_session in the existing standalone_qa_approve local worker call. The app session is bound to the existing approval expiry, package and device. Do not enable relaxed security, session discovery or external listening.

MCP actions:
- appium_hierarchy: returns bounded app-only nodes, hierarchy_sha256 and inspection_ms (inspection overhead, not API latency).
- appium_tap: requires index, hierarchy_sha256 and screen_sha256. Refresh both captures; any change rejects the interaction. Uses existing guarded ADB input, not arbitrary Appium commands.
- status includes appium_bound without returning the session ID.

The operator owns Appium session creation/termination. Expired or revoked ADM consent cannot be reused. This patch does not automatically install drivers, create Appium sessions, inspect API traffic or expose arbitrary commands. Use synthetic data only. Editable/password node text is omitted; other visible labels can still contain sensitive data, so do not use production accounts or private screens.

Run worker tests and physical acceptance on a dedicated test device before signed packaging. Keep existing Standalone QA regression tests. Verify wrong device/package, expired consent, foreground changes, stale hierarchy/screens and local session termination fail closed.
