export type PluginConfig = Record<string, unknown> & {
  enabled?: boolean;
  token?: string;
  email?: string;
  password?: string;
  lucky_mode?: boolean;
  maximum_wheel?: boolean;
  cron?: string;
  retry?: number;
  retry_interval?: number;
  notify?: boolean;
  proxy?: string;
  use_system_proxy?: boolean;
  onlyonce?: boolean;
};

export interface HostApi {
  get?: (path: string) => Promise<unknown>;
  post?: (path: string, payload?: Record<string, unknown>) => Promise<unknown>;
  put?: (path: string, payload: Record<string, unknown>) => Promise<unknown>;
}

export interface FederationProps {
  api?: HostApi;
  pluginId?: string;
  sourcePluginId?: string;
  initialConfig?: PluginConfig;
}

export type View = 'signin' | 'settings';

export interface Account {
  nickname: string | null;
  email: string | null;
  points: number | null;
  consecutive: number | null;
  last_signin_date: string | null;
}

/** 站点卡上的一行只读数据；后端没有值时统一给「—」。 */
export interface OverviewItem {
  label: string;
  value: string;
}

export interface RecentData {
  headers: string[];
  rows: string[][];
}

export interface SiteSnapshot {
  key: string;
  title: string;
  icon: string;
  domain: string;
  enabled: boolean;
  ready: boolean;
  running: boolean;
  cron: string;
  today: string;
  status: string;
  tone: string;
  updated_at: string;
  overview: OverviewItem[];
  recent: RecentData;
}

export type RecordStatus = 'success' | 'already' | 'failed';

export interface SigninRecord {
  forum: string;
  time: string;
  status: RecordStatus;
  message: string;
  reward: string;
  points: string;
  streak: string;
}

export interface RetryState {
  count: number;
  interval: number;
  budget: number;
  attempts: number;
  next_at: string | null;
}

export interface Workbench {
  enabled: boolean;
  updated_at: string;
  forums: SiteSnapshot[];
  records: SigninRecord[];
  retry?: RetryState;
}
