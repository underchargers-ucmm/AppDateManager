# AI Workspace and Decision Bridge

Source-only until the next explicitly approved ADM installation. No changes to existing TRIF/TSKR builds or production services.

## Owner setup
1. Open ADM → AI Workspace; select one exact project at a time.
2. Enable on-demand reviewer and/or dedicated AI browser locally. Add your project rules, with no secrets or personal information. Default maximum: 12 model attempts per rolling 24 hours per project. Nothing runs before a submitted question.
3. In MCP permissions separately grant read_ai_supervisor, ask_ai_supervisor, and optionally open_ai_browser to that project. These are not automatically added by Full Development Access.
4. Use installed official Codex CLI signed in to ChatGPT (codex login status). The bridge does not collect tokens or use a browser transcript, and rejects a CLI session using an API key. Every call uses a bounded read-only noninteractive invocation in an empty private directory, with user MCP/config disabled, ephemeral chat, structured output, shell/exec, apps, hooks, web search, memory, multi-agent and remote plugin tools disabled, and no API-key environment. It is a separate Codex review context, not a message in the user's existing ChatGPT thread. Review prompts are sent to the selected provider; send only sanitized summaries.
5. The Chrome buttons launch a dedicated headed Chrome user-data directory under ADM's private data root (one per project). A human may sign in and install an approved browser extension from Chrome's extension UI, reviewing its access and consent. ADM does not copy cookies, inject scripts into authenticated AI sites, install extensions remotely, expose a debug port, or programmatically read consumer ChatGPT output. Existing Browser Lab's explicit origin grants and typed actions remain the unattended synthetic browser-manipulation path. The AI workspace is a control panel with an external Chrome window, not an embedded WebView.

## Claude handoff (both sessions)
Use the correct ADM project ID, not the other project's session.
- For routine QA decisions, call ask_ai_supervisor with a fresh UUID, category qa_plan / qa_triage / qa_code_fix / qa_build / qa_fixture, a short question, sanitized evidence, the exact revision (optional), and requires_owner=false only for clearly previously authorized actions.
- If a decision involves hosted migrations, deployment, security, real payments, sensitive data, credentials, account actions, store rollout, feature gate or changed business rules, set requires_owner=true (or use its own category). It is recorded and parked immediately without a model request. Never re-label it to bypass owner review.
- If state is running, check get_ai_supervisor for the returned request_id once after independent work. Local receipt checks do not trigger inference. Busy means retry later, same UUID; repeated identical requests return the original receipt. Use the received ID for status.
- answered is a recommendation, not an approval token. Check exact request digest, policy_current=true and current source revision before following it. All original ADM and service approval requirements remain binding.
- deferred/failed: park only this decision and dependent tests. Continue independent QA, evidence review, code fixes or local validation already authorized. Record true blockers in the QA report. Do not loop on the same failed question or bypass human prompts.
- owner_reviewed: the owner has recorded an instruction for that exact digest. It is not a substitute for any real release/migration/auth confirmation.
- Manually refresh the inbox, or the UI checks local receipts while a review is running. No model inference while idle, no scheduler, no browser scraping. Two projects can each have an active reviewer; per-project concurrency is limited to one.

## Boundaries
New permissions default off. Revocation stops new browser launches and model decisions; an already open Chrome window and installed extension retain Chrome's native session/permissions until the owner closes or revokes them. Owner-only notes/configuration are not MCP tools or remote UI controls. The model cannot execute a project operation via this bridge. The bridge captures no personal ChatGPT history. Durable receipts are private to the Mac in a separate SQLite file. The reviewer has no automatic model-generated terminal, database or browser actions. Do not use it to approve another assistant's mandatory user confirmation. Project-local rules can narrow, but cannot widen, the built-in scope. The browser profile is deliberately separate from Browser Lab; local human-approved extensions operate with Chrome's own permissions.

## QA
Validate isolated test DB, independent requests, deduplication, strict owner deferral, revocation, malformed output, timeout, budget and browser launch scope. Run one harmless real Codex smoke request with the owner's ChatGPT sign-in before enabling. Native installation, browser launch/extension acceptance, MCP reconnection in both existing Claude sessions and actual owner-instruction workflow are separate acceptance steps. Do not restart or replace the running ADM while either QA session is active.


## Initial project rules to review locally
- TRIF: ADM development builds only unless owner specifically approves EAS/Play/TestFlight. Protect the real Tagaytay listing and all named non-QA data. Use only labelled synthetic fixtures; preserve the existing SMS/browser/Apple sign-in and store-build deferrals and the approved manager/refund policy. Never treat older Play builds as current source regressions. No new migration or push-dispatch deploy without owner approval.
- TSKR: ADM Android development builds; no real money, store release, live Admin PWA deploy, project transfer or gate activation. Preserve KYC, live checkout, Pabili and all currently disabled features. Keep synthetic delivery GPS and fixture scope explicit; no real identity/credential data. Test and report independent work while any hosted migration or new policy is awaiting owner review.
- Both: batch routine fixes, retest device and backend contracts, keep actual PASS separate from source-only/blocked/deferred, preserve sessions and avoid overlapping emulator use. Never submit login/CAPTCHA/MFA answers or impersonate owner approvals.

The AI Workspace reuses Browser Lab for its authorized synthetic interaction controls and offers a local-only Chrome extension manager entry. It does not expand the browser lab's approved-origin scope.
