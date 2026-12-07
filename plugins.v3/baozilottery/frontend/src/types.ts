export type WorkbenchState = 'idle' | 'running' | 'stopping';

export interface EarningsBreakdown {
  draw_magic?: number;
  reclaim_count?: number;
  reclaim_magic?: number;
  invite_conversion_count?: number;
  invite_conversion_magic?: number;
  reclaim_unconfirmed?: number;
}

export interface Summary extends EarningsBreakdown {
  rounds: number;
  count: number;
  cost: number;
  magic: number;
  pnl: number;
  wins: number;
  thankyou: number;
}

export interface DailySummary extends EarningsBreakdown {
  date: string;
  count: number;
  cost: number;
  magic: number;
  pnl: number;
}

export interface PrizeSummary {
  name: string;
  type: string;
  count: number;
}

export type PrizeTuple = [string, number];

export interface RoundRecord {
  number?: number;
  id?: number;
  type?: 'draw' | 'reclaim';
  time?: string;
  count: number;
  cost: number;
  earned: number;
  draw_magic?: number;
  reclaim_count?: number;
  reclaim_magic?: number;
  pnl: number;
  balance: number | null;
  prizes: PrizeTuple[];
}

export interface WorkbenchSnapshot {
  state: WorkbenchState;
  running: boolean;
  starting: boolean;
  pending: boolean;
  pending_detail: string | null;
  unknown_guard: boolean;
  enabled: boolean;
  error: string | null;
  last_stop_reason?: string | null;
  balance: { value: number | null; time: string | null };
  today: Summary;
  total: Summary;
  daily: DailySummary[];
  prizes: PrizeSummary[];
  records: RoundRecord[];
  scope: { limit: number; rounds: number; from: string | null; to: string | null };
  next_run: string | null;
  interval: number;
  mode: string;
}

export type PluginConfig = Record<string, unknown> & {
  enabled?: boolean;
  cron?: string;
  cookie_source?: 'manual' | 'site' | string;
  cookie?: string;
  mode?: 'auto' | 'single' | 'bulk' | string;
  count?: number | string;
  maximum?: boolean;
  continuous?: boolean;
  reserve?: number | string;
  interval?: number | string;
  notify?: boolean;
  notify_interval?: number | string;
  grand_stop?: boolean;
  big_prize_keywords?: string;
  clean_mail?: boolean;
  auto_reclaim?: boolean;
  confirm_unknown?: boolean;
  use_system_proxy?: boolean;
  proxy?: string;
  onlyonce?: boolean;
  stop_current?: boolean;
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
