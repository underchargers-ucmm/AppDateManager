import {invoke} from '@tauri-apps/api/core';

export const commandNames = ['prepare', 'unit', 'integration', 'ui', 'build'] as const;
export type Project = {
  id: string; name: string; repo: string; branch: string; directory: string; adapter: string;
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
  settings: {paused: boolean; prevent_sleep: boolean}; worker: boolean; launch_agent: boolean;
};
export const active = new Set(['queued', 'running', 'publishing']);
export const androidAdapters = new Set(['expo', 'react-native', 'android', 'flutter']);
export const adm = <T,>(action: string, data: Record<string, unknown> = {}) => invoke<T>('adm', {action, data});
export const stamp = (date: number) => new Date(date * 1000).toLocaleString(undefined, {
  month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit',
});
export const blank: Project = {
  id: '', name: '', repo: '', branch: 'main', directory: '.', adapter: 'custom',
  auto: false, poll_seconds: 60, timeout: 3600, retries: 1, cache_prepare: false,
  commands: {prepare: [], unit: [], integration: [], ui: [], build: []}, env: {}, artifacts: [],
  android: {package: '', sha1: '', sha256: '', keystore: '', alias: '', bundletool: '', avd: '', serial: '', maestro: '', version_floor: 0},
  ota: {project: '', channel: '', environment: '', profile: '', rollout: 100, auto: false}, distribution: 'local',
};
