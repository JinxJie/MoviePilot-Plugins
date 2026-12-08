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

export interface SiteWheelRules {
  vip_conversion_bonus: number;
  rename_stacks: boolean;
  rainbow_stacks: boolean;
}

export interface SiteWheelRecord {
  created_at: string | null;
  result: string;
  cost_bonus: number | null;
}

export interface SiteWheelRecords {
  records: SiteWheelRecord[];
  total: number;
  page: number;
  limit: number;
  refreshed_at: string | null;
  error: string | null;
}

export interface UnknownOutcome {
  count: number;
  cost: number;
  time: string | null;
}

export interface UnknownArchive {
  time: string | null;
  count: number;
  cost: number;
  reason: string;
}

export interface WorkbenchSnapshot {
  state: WorkbenchState;
  running: boolean;
  pending: boolean;
  error: string | null;
  balance: { value: number | null; time: string | null };
  today: Summary;
  retained: Summary;
  /** 插件确认累计值；不得由前端基于保留记录推算。 */
  total: Summary;
  daily: DailySummary[];
  prizes: PrizeSummary[];
  records: RoundRecord[];
  scope: { limit: number; rounds: number; from: string | null; to: string | null };
  next_run: string | null;
  cost_per_draw: number | null;
  rules: SiteWheelRules;
  site_records: SiteWheelRecords;
  /** 上次付费提交结果未知时非空；非空期间后端拒绝再次提交。 */
  outcome_unknown: UnknownOutcome | null;
  /** 已归档但未计入统计的未知批次；不会阻塞新抽奖。 */
  unknown_history: UnknownArchive[];
}

export type PluginConfig = Record<string, unknown> & {
  enabled?: boolean;
  cron?: string;
  interval?: number | string;
  max_count?: number | string;
  reserve_beans?: number | string;
  notify?: boolean;
  notify_interval?: number | string;
  grand_stop?: boolean;
  gambler_mode?: boolean;
  big_prize_keywords?: string;
  onlyonce?: boolean;
  stop_current?: boolean;
  batch_size?: number | string;
  cookie_source?: 'site' | 'manual' | string;
  cookie?: string;
  clean_mail?: boolean;
  confirm_unknown_mail?: boolean;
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
