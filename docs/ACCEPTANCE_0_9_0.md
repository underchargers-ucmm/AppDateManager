# ADM 0.9.0: acceptance

2026-12-27. Compared with the installed 0.8.7 (`53b998e`). Installed on the owner's Mac the same day as `5ca9937`, after the native check passed 61 of 61.

## Summary

| | 0.8.7 | 0.9.0 |
| --- | --- | --- |
| Working | 107 | 124 |
| Defective | 6 | 0 |
| Permission-blocked | 8 | 4 |
| Missing | 3 | 0 |
| Not tested | 54 | 50 |

- *Working*: the tool was called as ChatGPT would call it, in a throwaway ADM on the owner's Mac, and its answer was checked.
- *Permission-blocked* tools are closed on purpose. The table gives the reason of each.
- *Not tested* is not a pass. The table gives the reason of each.
- The 0.8.7 column was measured without devices and without Terminal.app, the 0.9.0 column with both. So "not tested" to "working" there is a better check, not always a repair.

Repeat it with `~/.adm-mcp/bin/python scripts/qa-tools.py REPORT.json`. It uses its own data folder and test projects, and boots an emulator and simulators that are on the Mac.

## Findings and fixes

| # | Defect in 0.8.7 | How to see it | Fix in 0.9.0 | Test |
| --- | --- | --- | --- | --- |
| 1 | "Can't set window id 2072 to 1 (-10006)" | Open a tab after its window was closed | Only live tabs are used, else a new window | test_native_terminal |
| 2 | ADM types into a finished tab | macOS gives a finished tab's number to a new one | A tab counts only while it has a process; the window is remembered | test_native_terminal |
| 3 | Ended Terminal sessions stay forever | 11 of 13 records on the owner's Mac | They are closed at the next use | test_native_terminal |
| 4 | Terminal refused Claude and allowed ChatGPT, also for `status` | Always allow on, full terminal off | One rule for both | test_always |
| 5 | The project shell takes a command and never runs it | `open_project_shell`, then type `echo hi` | The sandbox may now control that shell's own terminal | test_development_access |
| 6 | A setting changed by an agent was recorded as approved by the owner, and could give the agent more access | `request_adm_settings_change` under Approve all | Own record "trusted agent"; more access waits for the owner | test_admin_settings_review, test_trusted |
| 7 | `register_project` answered `'repo'` | Leave out `repo` | Typed fields and a clear message | test_trusted |
| 8 | Agents saw no free device and could not assign one | `get_devices` | `manage_devices` | test_devices |
| 9 | Setup said the Android emulator is missing | `emulator` is not in PATH | It also looks in the Android SDK | No test of its own |
| 10 | No tool to check, edit, archive or remove a project; the owner could not remove one either | – | `manage_project`, and buttons on the project's page | test_trusted |
| 11 | Deleting outside the full terminal did not look for unsaved work | Delete a checkout with changes | Checked everywhere | test_full_terminal covers the check itself |
| 12 | `get_project` left out the revision that the edit tools ask for | "projects" part of the check stops | It is in the answer | qa-tools |
| 13 | AI access shows "Project not found" | A tunnel names a project that ADM no longer has | Such names are skipped and give no access | test_trusted |
| 14 | An Android emulator stays "unauthorized" and is never ready | Start it while the Mac is very busy (seen at load 293) | ADM connects adb to that one emulator again; Android still decides about the key | test_devices |
| 15 | The signature of the installed app becomes invalid | Open a project shell, then `codesign --verify --deep --strict` on the app (happened on the owner's Mac on 2026-12-27 at 12:47; found by the backup step) | Every program of ADM starts without writing Python cache files | test_bundle_contents, qa-tools |

## On this Mac

| What | Result |
| --- | --- |
| Terminal.app: output, exit code, several commands in a row, Claude and ChatGPT at once | Works |
| Terminal.app: a real tab in the same window | Not proven. It needs Accessibility permission for ADM; without it a new window opens, with a note |
| Picture of Terminal.app | Needs Screen Recording permission for ADM; without it the message says so |
| iPhone Air and iPhone 17e simulators: touch and picture | Works |
| Android emulator | Starts, opens the app, picture, shuts down |
| Physical iPhone and Android phones | Not tested: none was used |
| Installed ADM 0.9.0 | Update from 0.8.7, project shell, device list and assignment, cleanup list: work. Projects, keys and permissions unchanged. Terminal.app: window, command, output and exit code work after the owner allowed it in macOS |

## ADM's window

Clicked through in a throwaway ADM, in a browser and not in the native window:

| Control | Result |
| --- | --- |
| All ten pages and every tab (18 views) | Open, no error, nothing wider than the window |
| Trusted Agent Mode: turn on, with the confirmation | Works |
| Folders: add, remove; the home folder | Work; the home folder is refused, with the reason |
| Project: archive, restore, remove, list of archived projects | Work |
| An agent opens Dashboard, Projects, Builds, Testing, Browser, AI Workspace, Settings | Works; the receipt names the page |
| An agent opens Files, Terminal, Accounts | Refused, with the reason |
| Picture of a page with private fields | Fields, code, chats and live screens are hidden on Settings, AI Workspace, Browser and Testing |

## Upgrade and rollback

One throwaway data folder, made by 0.8.7, opened by 0.9.0, opened by 0.8.7 again. Each step ran that version's own code.

| Check | Result |
| --- | --- |
| 0.9.0 keeps projects, jobs, every setting, and the database layout | Pass |
| The switch stays on and covers the new routine tools, not releases | Pass |
| 0.8.7 reads the same folder again: projects, jobs, switch | Pass |
| Limits written for a version without permission rules (before 0.5.22): switch off, host access off | Pass |
| Back on 0.9.0, the owner restores access in one step; the switch itself stays off until turned on | Pass |

The real updater installed 0.9.0 over 0.8.7 and kept a backup. A rollback of the installed app was not run.
After going back to 0.8.7, archived projects show up in the lists again, because 0.8.7 does not know archiving.

## Automated checks

On this source: 752 worker tests in 74 files, of which `test_diagnostics` and `test_lab_upgrade` run only with pytest (42 passed there). TypeScript, Vite build, `cargo check`, the Cargo lock file and `scripts/qa-chrome-extension.py` pass. The native check with Touch ID passed 61 of 61 on `5ca9937`.

## Devices for TSKR and TRIF

TSKR Android has an emulator pair and two physical phones; TRIF has an emulator pair. Since the installation iPhone Air belongs to TSKR Android and iPhone 17e to TRIF. The Android mappings stay.

No source and no live database of TSKR or TRIF was touched.

## Every tool

| Tool | 0.8.7 | 0.9.0 | Note |
| --- | --- | --- | --- |
| `answer_claude` | not tested | not tested | Needs an open question for ChatGPT; proven live in 0.8.6 |
| `apply_reviewed_routine_settings` | working | working |  |
| `ask_ai_supervisor` | permission-blocked | working | Before: Error executing tool ask_ai_supervisor: Grant this operation (ask_ai_supervisor) to the exact project in local ADM permissions, or call request_permission so the  |
| `ask_owner` | working | working |  |
| `backup_project_environment` | working | working |  |
| `cancel_build` | working | working |  |
| `capture_ota_baseline` | not tested | not tested | Needs an installed release |
| `classify_project_ota` | not tested | not tested | Needs an installed release |
| `clean_up` | missing | working |  |
| `compare_device_network` | not tested | not tested | Needs an assigned pair of test emulators with the app |
| `confirm_adm_settings_change` | defective | working | Before: Not proven: leaves more access to the owner |
| `control_adm_ui` | working | working |  |
| `control_browser` | permission-blocked | working | Before: Error executing tool control_browser: The owner has control of the browser. Ask the owner to hand it over in ADM. |
| `control_device` | defective | working | Before: Error executing tool control_device: Assign this device to the project in Testing first |
| `control_device_video` | not tested | not tested | Needs an assigned pair of test emulators with the app |
| `control_project_shell` | working | working |  |
| `coordinate_cloud_resource` | working | working |  |
| `delete_project_files` | permission-blocked | working | Before: Error executing tool delete_project_files: Approve the exact cleanup plan before removing files |
| `detect_changes` | working | working |  |
| `dev_job_cancel` | working | working |  |
| `dev_job_read` | working | working |  |
| `dev_job_start` | working | working |  |
| `dev_run` | working | working |  |
| `diff_project_file` | working | working |  |
| `distribute_artifact` | not tested | not tested | Would upload to GitHub |
| `execute_host_file_operation` | working | working |  |
| `export_artifacts` | working | working |  |
| `fetch_repository` | working | working |  |
| `free_things` | working | working |  |
| `get_adm_capabilities` | working | working |  |
| `get_adm_health` | working | working |  |
| `get_adm_logs` | working | working |  |
| `get_adm_resources` | working | working |  |
| `get_adm_self_update` | working | working |  |
| `get_adm_settings` | working | working |  |
| `get_adm_settings_requests` | working | working |  |
| `get_adm_ui_screenshot` | working | working |  |
| `get_adm_ui_status` | working | working |  |
| `get_ai_supervisor` | working | working |  |
| `get_android_sdk` | working | working |  |
| `get_artifact_recovery` | working | working |  |
| `get_browser_lab` | working | working |  |
| `get_browser_lab_result` | not tested | not tested | Older lab, replaced by the live browser |
| `get_browser_lab_screenshot` | not tested | not tested | Older lab, replaced by the live browser |
| `get_build_logs` | working | working |  |
| `get_build_status` | working | working |  |
| `get_cleanup_history` | working | working |  |
| `get_cleanup_plan` | working | working |  |
| `get_cloud_context` | working | working |  |
| `get_credential_status` | working | working |  |
| `get_dev_terminal` | working | working |  |
| `get_device_lab` | working | working |  |
| `get_device_lab_result` | not tested | not tested | Needs an assigned pair of test emulators with the app |
| `get_device_lab_screenshot` | not tested | not tested | Needs an assigned pair of test emulators with the app |
| `get_device_live_frame` | not tested | not tested | Needs an assigned pair of test emulators with the app |
| `get_device_video_status` | not tested | not tested | Needs an assigned pair of test emulators with the app |
| `get_devices` | defective | working | Before: Not proven: shows a device that can be assigned |
| `get_diagnostic_history` | not tested | not tested | Needs an assigned pair of test emulators with the app |
| `get_diagnostic_timeline` | not tested | not tested | Needs an assigned pair of test emulators with the app |
| `get_host_audit` | working | working |  |
| `get_host_cleanup_history` | working | working |  |
| `get_ota_classification` | not tested | not tested | Needs an installed release |
| `get_permission_requests` | working | working |  |
| `get_project` | working | working |  |
| `get_project_access` | working | working |  |
| `get_project_check_batch` | working | working |  |
| `get_project_environment` | working | working |  |
| `get_project_handoff` | working | working |  |
| `get_project_keys` | working | working |  |
| `get_project_release_approval` | not tested | not tested | Needs a real release request |
| `get_project_release_config` | working | working |  |
| `get_project_terminals` | working | working |  |
| `get_project_toolchain` | working | working |  |
| `get_project_workspace` | working | working |  |
| `get_regression_guard` | working | working |  |
| `get_release_history` | working | working |  |
| `get_setup` | permission-blocked | permission-blocked | Error executing tool get_setup: Only the owner's Claude app can use this. |
| `get_system_diagnostics` | working | working |  |
| `get_web_lab` | working | working |  |
| `get_web_lab_result` | not tested | not tested | Older lab, replaced by the live browser |
| `get_web_lab_screenshot` | not tested | not tested | Older lab, replaced by the live browser |
| `host_file_operation` | working | working |  |
| `host_job_cancel` | working | working |  |
| `host_job_list` | working | working |  |
| `host_job_read` | working | working |  |
| `host_job_start` | working | working |  |
| `host_list` | working | working |  |
| `host_read` | working | working |  |
| `host_run` | working | working |  |
| `host_shell` | working | working |  |
| `host_stat` | working | working |  |
| `host_write` | working | working |  |
| `inspect_artifact` | working | working |  |
| `install_android_sdk` | not tested | not tested | Would change the shared Android SDK |
| `install_browser_runtime` | not tested | not tested | Downloads a browser |
| `install_ios_app` | not tested | not tested | Needs a real iPhone and a signed build |
| `install_project_node` | not tested | not tested | Downloads a Node version |
| `install_web_lab_runtime` | not tested | not tested | Downloads a browser |
| `job_blocked` | not tested | not tested | Runs only for a task that the owner started |
| `job_finish` | not tested | not tested | Runs only for a task that the owner started |
| `job_progress` | not tested | not tested | Runs only for a task that the owner started |
| `job_push` | not tested | not tested | Runs only for a task that the owner started |
| `job_state` | working | working |  |
| `list_artifacts` | working | working |  |
| `list_host_directory` | working | working |  |
| `list_host_roots` | working | working |  |
| `list_project_files` | working | working |  |
| `list_project_shells` | working | working |  |
| `list_projects` | working | working |  |
| `list_source_revisions` | working | working |  |
| `manage_devices` | missing | working |  |
| `manage_project` | missing | working |  |
| `native_terminal` | not tested | working |  |
| `native_terminal_screenshot` | not tested | working |  |
| `open_ai_browser` | not tested | not tested | Opens the owner's ChatGPT |
| `open_project_shell` | working | working |  |
| `open_setup_item` | not tested | not tested | Opens System Settings in front of the owner |
| `prepare_host_file_operation` | working | working |  |
| `prepare_project_workspace` | working | working |  |
| `provision_emulators` | not tested | not tested | Would add emulators to this Mac |
| `publish_ota` | not tested | not tested | Would release to real users |
| `qa_scenarios` | not tested | working |  |
| `queue_cloud_job_history` | working | working |  |
| `queue_cloud_note` | working | working |  |
| `queue_cloud_project` | working | working |  |
| `queue_cloud_session` | working | working |  |
| `queue_project_checks` | working | working |  |
| `read_host_file` | working | working |  |
| `read_iphone_monitor` | not tested | not tested | Needs a real iPhone |
| `read_project_file` | working | working |  |
| `read_project_shell` | defective | working | Before: Not proven: shows the output |
| `read_project_terminal` | working | working |  |
| `reconcile_release` | not tested | not tested | Needs a real release |
| `recover_built_apk` | not tested | not tested | Needs a failed Android build |
| `refresh_android_sdk` | working | working |  |
| `register_project` | defective | working | Before: Error executing tool register_project: 'repo' |
| `remove_test_media` | not tested | not tested | Needs an assigned pair of test emulators with the app |
| `request_adm_settings_change` | defective | working | Before: Not proven: applied and read back; more access waits for the owner |
| `request_permission` | working | working |  |
| `request_project_release` | not tested | not tested | Needs a real release target |
| `restart_adm_service` | not tested | not tested | Would restart the installed ADM; covered by worker tests |
| `restore_project_files` | not tested | working |  |
| `retry_build` | working | working |  |
| `rollback_release` | not tested | not tested | Would release to real users |
| `rollout_release` | not tested | not tested | Would release to real users |
| `run_browser_lab` | not tested | not tested | Older lab, replaced by the live browser |
| `run_device_diagnostic` | not tested | not tested | Needs an assigned pair of test emulators with the app |
| `run_device_lab` | not tested | not tested | Needs an assigned pair of test emulators with the app |
| `run_physical_devices` | not tested | not tested | Needs a real Android phone |
| `run_preflight` | working | working |  |
| `run_tests` | working | working |  |
| `run_web_lab` | not tested | not tested | Older lab, replaced by the live browser |
| `save_project_handoff` | working | working |  |
| `scan_host_files` | working | working |  |
| `scan_project_cleanup` | working | working |  |
| `search_build_logs` | working | working |  |
| `send_ai_chat_prompt` | not tested | not tested | Writes in the owner's ChatGPT; proven live in 0.8.6 |
| `send_project_terminal_input` | working | working |  |
| `set_project_answers` | permission-blocked | permission-blocked | Error executing tool set_project_answers: Only the owner's Claude app can use this. |
| `standalone_qa` | permission-blocked | permission-blocked | Error executing tool standalone_qa: Standalone QA consent is missing or expired; approve locally |
| `start_adm_self_update` | not tested | not tested | Would update the installed ADM; covered by the updater's own tests |
| `start_build` | working | working |  |
| `start_iphone_monitor` | not tested | not tested | Needs a real iPhone |
| `start_project_terminal` | working | working |  |
| `stop_runtime_monitor` | not tested | not tested | Needs an assigned pair of test emulators with the app |
| `submit_ai_decision` | not tested | not tested | Needs an answer from ChatGPT; proven live in 0.8.6 |
| `sync_checkout` | working | working |  |
| `sync_cloud_metadata` | working | working |  |
| `update_project_environment` | working | working |  |
| `update_project_release_config` | permission-blocked | permission-blocked | Error executing tool update_project_release_config: Grant this operation (update_project_release_config) to the exact project in local ADM permissions, or call request_pe |
| `update_project_tasks` | working | working |  |
| `update_regression_feature` | permission-blocked | working | Before: Error executing tool update_regression_feature: Approve the feature contract change with the current registry revision |
| `use_chrome` | working | working |  |
| `validate_project_environment` | working | working |  |
| `verify_project_signing` | working | working |  |
| `verify_retained_oauth_session` | not tested | not tested | Needs the owner's sign-in |
| `wait_for_project_job` | working | working |  |
| `write_project_file` | working | working |  |
