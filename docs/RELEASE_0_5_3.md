# AppDateManager 0.5.3

Consolidation release. No new features; it puts every completed ADM branch on `main`.

- Includes the full 0.5.2 line from `feat/ios-local-install` (`822e22c`): emulator pickup/drop-off GPS presets and travel simulation, standalone QA tools and installed-app QA sessions, Appium session binding, and local signed iOS builds with exact-device installation approval.
- Adds the pinned TSKR Expo Web Lab and credential-form recording protection from `qa/web-lab-validation` (`bebe020`, `3131d3e`). See [ADM_WEB_LAB.md](ADM_WEB_LAB.md).
- Merge conflicts were additive only: `src/main.tsx` imports both `StandaloneQA` and `WebLab`; `NON_REPLAYABLE` in `worker/adm_worker.py` keeps `ios_install` and adds `web_lab_install` and `web_lab`.
- Schema stays at version 3. No migration.

Build and install with the existing local signed procedure in [RELEASE_0_5_1.md](RELEASE_0_5_1.md), substituting 0.5.3 and the exact reviewed source commit. Use the existing updater key. Do not publish a GitHub release. Do not replace the installed ADM until the Owner approves the local installation.
