export type WorkbenchState = 'idle' | 'queued' | 'running' | 'stopping';

export interface Summary {
  rounds: number;
  count: number;
  cost: number;
  earned: number;
  pnl: number;
  wins: number;
}

export interface DailySummary {
  date: string;
  count: number;
  cost: number;
  earned: number;
  pnl: number;
}

export interface PrizeSummary {
  name: string;
  type: string;
  count: number;
  total: number;
  value: number;
}

export interface RoundRecord {
  number?: number;
  time?: string;
  count: number;
  cost: number;
  earned: number;
  pnl: number;
  balance: number | null;
  stop_reason?: string;
  status?: string;
  wins: number;
  prizes?: Record<string, unknown>;
}

export interface WorkbenchSnapshot {
  state: WorkbenchState;
  running: boolean;
  pending: boolean;
  error: string | null;
  balance: { value: number | null; time: string | null };
  today: Summary;
  retained: Summary;
  /** 全部抽奖累计（不受最近 200 轮记录限制）。 */
  total: Summary;
  daily: DailySummary[];
  prizes: PrizeSummary[];
  records: RoundRecord[];
  scope: { limit: number; rounds: number; from: string | null; to: string | null };
  next_run: string | null;
}

export type PluginConfig = Record<string, unknown> & {
  enabled?: boolean;
  cron?: string;
  cookie_source?: 'manual' | 'site' | string;
  host?: string;
  cookie?: string;
  site_url?: string;
  interval?: number | string;
  max_count?: number | string;
  reserve_beans?: number | string;
  notify?: boolean;
  notify_interval?: number | string;
  clean_mail?: boolean;
  onlyonce?: boolean;
  stop_current?: boolean;
  grand_stop?: boolean;
  gambler_mode?: boolean;
  big_prize_keywords?: string;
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
  close?: () => void;
}
