export type Config = Record<string, unknown>;

export interface ForumOverviewItem {
  label: string;
  value: string | number;
}

export interface ForumRecent {
  headers: string[];
  rows: string[][];
}

export interface ForumSnapshot {
  key: string;
  title: string;
  icon: string;
  enabled: boolean;
  ready: boolean;
  running: boolean;
  cron: string;
  today: string | number;
  status: string;
  tone: string;
  updated_at: string;
  overview: ForumOverviewItem[];
  recent: ForumRecent;
}

export interface SigninRecord {
  forum: string;
  time: string;
  status: string;
  message: string;
  reward: string;
  points: string;
  streak: string;
}

export interface Workbench {
  enabled: boolean;
  updated_at: string;
  forums: ForumSnapshot[];
  records: SigninRecord[];
}

export interface HostApi {
  get?: (path: string) => Promise<unknown>;
  put?: (path: string, payload: Record<string, unknown>) => Promise<unknown>;
}

export interface FederationProps {
  api?: HostApi;
  pluginId?: string;
  sourcePluginId?: string;
  initialConfig?: Config;
  close?: () => void;
}
