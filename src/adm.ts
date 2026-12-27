import {actionFeedback} from './action-feedback';
import {invoke} from '@tauri-apps/api/core';

export const commandNames = ['prepare', 'unit', 'integration', 'ui', 'build'] as const;
export const sourceTypes = {
  remote_git: 'Remote Git', local_git: 'Local Git', git_bundle: 'Git Bundle', local_folder: 'Local Folder', zip_archive: 'ZIP Archive',
} as const;
export type SourceType = keyof typeof sourceTypes;
export const managedSource = (project: Project) => !!project.source_type && project.source_type !== 'remote_git';
export const sourceType = (project: Project): SourceType => project.source_type ?? (project.repo.startsWith('/') ? 'local_git' : 'remote_git');
export type Replacement = {before: [string, number, number]; after: [string, number, number]; commits: number; log: string[]; warnings: string[]};
export type SourceStatus = {
  replaced?: boolean; replacements?: {approved: number; from_sha: string; to_sha: string}[];
  type: SourceType; head: string | null; previous: string | null; changes?: string; sha256?: string; source_head?: string;
  detected_adapter?: string; branches?: string[];
  pending: {sha: string; previous: string; sha256: string | null; changes: string; review: string; replacement?: Replacement} | null;
  revisions: {sha: string; approved: boolean}[];
};
export type Project = {
  id: string; name: string; repo: string; branch: string; directory: string; adapter: string;
  source_type?: SourceType; source_refresh?: 'manual' | 'automatic'; source_checksum?: string; source_revision?: string;
  platforms?: string[]; build_environment?: 'development' | 'staging' | 'production';
  required_env?: string[]; build_env_file?: string; min_free_gib?: number; node_version?: string;
  revision?: string; public_inputs?: Record<string, string[]>; workspace_paths?: string[];
  terminal_recipes?: Record<string, {argv: string[]; timeout?: number; prompts?: string[]}>;
  auto: boolean; poll_seconds: number; timeout: number; retries: number; cache_prepare: boolean;
  commands: Record<typeof commandNames[number], string[]>; env: Record<string, string>; artifacts: string[];
  android: Record<'package' | 'sha1' | 'sha256' | 'keystore' | 'alias' | 'bundletool' | 'avd' | 'serial' | 'maestro', string>
    & {version_floor: number; java_major?: number; sdk_platform?: number; build_tools?: string; ndk?: string};
  ota: {project: string; channel: string; environment: string; profile: string; rollout: number; auto: boolean};
  distribution: string; remote_sha?: string; poll_error?: string;
};
export type Job = {
  id: number; project: string; kind: string; sha?: string; state: string; detail: string; attempt: number;
  queued: number; started?: number; finished?: number;
};
export type Artifact = {id: number; job: number; project: string; kind: string; path: string; sha256: string; metadata: string};
export type Release = {id: number; project: string; state: string; channel: string; branch: string; remote_group?: string;
  sha: string; marker: string; operation: string; runtime: string; created: number};
export type Log = {id: number; message: string};
export type Snapshot = {
  projects: Project[]; jobs: Job[]; artifacts: Artifact[]; releases: Release[];
  baselines: Record<string, {package: string; fingerprint: string; device_kind: string; version_code: number}>;
  credentials: {name: string; project: string}[];
  settings: {paused: boolean; prevent_sleep: boolean}; worker: boolean; launch_agent: boolean; archived: string[];
};
export const sentence = (text: string) => (text[0]?.toUpperCase() ?? '') + text.slice(1).replaceAll('_', ' ').replaceAll('-', ' ');
export const active = new Set(['queued', 'running', 'publishing']);
export const androidAdapters = new Set(['expo', 'react-native', 'android', 'flutter']);
// Only explicitly selected mutation requests, never polling/status/log reads.
// A response is not proof an asynchronous job completed; the owning module shows the receipt/state.
const visibleRequests: Record<string, string> = {
  save: 'Save project', enroll_project: 'Enroll project', source_stage: 'Verify source update',
  source_apply: 'Apply source update', source_reject: 'Reject source update',
  source_approve: 'Approve revision', queue: 'Queue job', cancel: 'Cancel job',
  retry: 'Retry job', restart: 'Restart worker', launch_agent: 'Update login service', import_example: 'Import templates',
  settings: 'Save settings', ui_control_enable: 'Update desktop bridge access', key_manager_change: 'Update Key Manager',
  workspace_write: 'Save project file', environment_configure: 'Update environment profile',
  update_project_environment: 'Save environment choices', device_lab_save_pair: 'Save device pair',
  device_lab_identity: 'Update test device identity', device_lab_physical: 'Save physical devices',
  device_lab_wireless: 'Submit wireless device operation', standalone_qa_approve: 'Approve QA target',
  standalone_qa_revoke: 'Revoke QA target', regression_save_local: 'Save regression policy',
  mcp_permissions_save: 'Save permissions', mcp_permissions_attach: 'Restart tunnel',
  policy_save: 'Save permission rule', policy_remove: 'Remove permission rule', policy_decide: 'Submit permission decision',
  policy_restore: 'Restore earlier access', scoped_terminal_save: 'Save terminal boundaries', remote_approvals_save: 'Save remote approvals',
  owner_channel_link: 'Connect Telegram', owner_channel_unlink: 'Disconnect Telegram',
  admin_settings_decide: 'Submit settings decision', host_maintenance_reconnect: 'Reconnect tunnel',
  save_project_access: 'Save project access', development_approval_decide: 'Submit release decision',
  device_lab_enable: 'Update device authorization', device_lab_preview_consent: 'Update preview authorization',
  device_lab_local_mirror: 'Open local preview', browser_configure: 'Update browser authorization',
  browser_clear_provider_profile: 'Clear local browser profile', browser_renew_provider_profile: 'Queue reauthentication',
  browser_provider_acceptance: 'Queue provider acceptance', browser_verify_retained_session: 'Queue session check',
  cloud_enable: 'Update cloud synchronization', cloud_automatic: 'Update automatic sync',
  cloud_coordination: 'Update workspace coordination', cloud_merge_feature: 'Merge reviewed contract',
  cloud_capacity_limit: 'Save capacity threshold', cloud_billing_connect: 'Connect provider reader',
  cloud_billing_disconnect: 'Disconnect provider reader', cloud_billing_save_usage: 'Save reviewed usage',
  regression_pin_baseline: 'Pin baseline', regression_validate_head: 'Queue baseline validation',
  ai_bridge_configure: 'Update AI workspace authorization', ai_bridge_check: 'Test AI connection', ai_bridge_owner_note: 'Record owner instruction', ai_bridge_clear_send: 'Clear the box and send', ai_bridge_browser: 'Open dedicated browser',
  web_lab_configure: 'Update Web Lab authorization', environment_import: 'Import environment',
  environment_export: 'Export local environment',
};
const pendingActions = new Set<string>();
export const adm = async <T,>(action: string, data: Record<string, unknown> = {}) => {
  const label = visibleRequests[action];
  const scope = typeof data.project === 'string' ? data.project : data.id ?? '';
  const request = [action, scope, data.kind, data.operation].join('|');
  if (label) {
    if (pendingActions.has(request)) throw new Error(label + ' is already in progress.');
    pendingActions.add(request);
    actionFeedback(label + ' · submitting…');
  }
  try {
    const result = await invoke<T>('adm', {action, data});
    if (label) actionFeedback(label + (action === 'queue' && typeof result === 'number' ? ' · queued job #' + result : ' · request accepted'));
    return result;
  } catch (error) {
    if (label) actionFeedback(label + ' · request failed. See the action error.');
    throw error;
  } finally {
    if (label) pendingActions.delete(request);
  }
};
export const stamp = (date: number) => new Date(date * 1000).toLocaleString(undefined, {
  month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit',
});
export const blank: Project = {
  id: '', name: '', repo: '', branch: 'main', directory: '.', adapter: 'custom', source_type: 'remote_git',
  auto: false, poll_seconds: 60, timeout: 3600, retries: 1, cache_prepare: false,
  commands: {prepare: [], unit: [], integration: [], ui: [], build: []}, env: {}, artifacts: [],
  android: {package: '', sha1: '', sha256: '', keystore: '', alias: '', bundletool: '', avd: '', serial: '', maestro: '', version_floor: 0},
  ota: {project: '', channel: '', environment: '', profile: '', rollout: 100, auto: false}, distribution: 'local',
};
