import type { PluginConfig, WorkbenchSnapshot } from '../types';

export const previewPluginId = 'pandaptwheel';

export const previewConfig: PluginConfig = {
  enabled: false,
  cron: '5 0 * * *',
  interval: 8,
  max_count: 1000,
  reserve_beans: 0,
  notify: true,
  notify_interval: 100,
  batch_size: 10,
  onlyonce: false,
  stop_current: false,
  grand_stop: true,
  gambler_mode: false,
  big_prize_keywords: 'VIP,邀请,50000',
  cookie_source: 'site',
  cookie: '',
};

export const previewSnapshot: WorkbenchSnapshot = {
  state: 'idle',
  running: false,
  pending: false,
  error: null,
  balance: { value: 1286420, time: new Date().toISOString() },
  today: { rounds: 1, count: 37, cost: 74000, earned: 223000, pnl: 149000, wins: 4 },
  retained: { rounds: 6, count: 181, cost: 362000, earned: 926000, pnl: 564000, wins: 21 },
  total: { rounds: 24, count: 642, cost: 1284000, earned: 2098000, pnl: 814000, wins: 73 },
  daily: [
    { date: '11/27', count: 24, cost: 48000, earned: 148000, pnl: 100000 },
    { date: '11/28', count: 19, cost: 38000, earned: 101000, pnl: 63000 },
    { date: '11/29', count: 42, cost: 84000, earned: 209000, pnl: 125000 },
    { date: '11/30', count: 28, cost: 56000, earned: 96000, pnl: 40000 },
    { date: '12/01', count: 31, cost: 62000, earned: 149000, pnl: 87000 },
    { date: '12/02', count: 37, cost: 74000, earned: 223000, pnl: 149000 },
  ],
  prizes: [
    { name: 'VIP 体验', type: 'vip', count: 2, total: 2, value: 1 },
    { name: '邀请名额', type: 'invite', count: 3, total: 3, value: 1 },
    { name: '上传量 50GB', type: 'upload', count: 1, total: 50, value: 50 },
  ],
  records: [
    {
      number: 6,
      time: '2026-12-02 00:05:42',
      count: 37,
      cost: 74000,
      earned: 223000,
      pnl: 149000,
      balance: 1286420,
      stop_reason: '命中大奖：VIP 体验',
      wins: 4,
    },
    {
      number: 5,
      time: '2026-12-01 00:05:39',
      count: 31,
      cost: 62000,
      earned: 149000,
      pnl: 87000,
      balance: 1267820,
      stop_reason: '',
      wins: 3,
    },
    {
      number: 4,
      time: '2026-11-30 00:05:37',
      count: 28,
      cost: 56000,
      earned: 96000,
      pnl: 40000,
      balance: 1256020,
      stop_reason: '余额低于保留线',
      wins: 2,
    },
  ],
  scope: { limit: 200, rounds: 6, from: '2026-11-27', to: '2026-12-02' },
  next_run: null,
  cost_per_draw: 2000,
  rules: { vip_conversion_bonus: 50_000, rename_stacks: false, rainbow_stacks: true },
  site_records: {
    records: [
      { created_at: '2026-12-02 00:05:42', result: 'VIP 体验', cost_bonus: 2000 },
      { created_at: '2026-12-01 12:10:11', result: '彩虹卡', cost_bonus: 2000 },
    ],
    total: 2,
    page: 1,
    limit: 50,
    refreshed_at: '2026-12-02 00:06:00',
    error: null,
  },
  outcome_unknown: null,
  unknown_history: [],
};

/** 仅供本地 UI 预览和组件测试使用，不会被 federation 构建入口引用。 */
export function createPreviewApi() {
  let config: PluginConfig = { ...previewConfig };
  let snapshot: WorkbenchSnapshot = structuredClone(previewSnapshot);
  let failNextWrite = false;

  return {
    get: async (path: string) => {
      if (path.endsWith('/workbench')) return structuredClone(snapshot);
      if (path.endsWith(`/plugin/${previewPluginId}`) || path === `plugin/${previewPluginId}`)
        return { ...config };
      if (
        path.endsWith(`/plugin/form/${previewPluginId}`) ||
        path === `plugin/form/${previewPluginId}`
      ) {
        return { model: { ...config }, default_config: { ...previewConfig } };
      }
      throw new Error(`本地预览不支持此 API：GET ${path}`);
    },
    post: async (path: string) => {
      if (failNextWrite) {
        failNextWrite = false;
        return { success: false, message: '本地预览：模拟 API 写入失败。' };
      }
      if (path.endsWith('/workbench/refresh'))
        return { success: true, message: '站点历史已刷新。' };
      if (path.endsWith('/workbench/start')) {
        snapshot = { ...snapshot, state: 'running', running: true, pending: false, error: null };
        return { success: true, message: '本地预览任务已置为运行中。' };
      }
      if (path.endsWith('/workbench/stop')) {
        snapshot = { ...snapshot, state: 'idle', running: false, pending: false, error: null };
        return { success: true, message: '本地预览任务已置为就绪。' };
      }
      throw new Error(`本地预览不支持此 API：POST ${path}`);
    },
    put: async (path: string, next: Record<string, unknown>) => {
      if (failNextWrite) {
        failNextWrite = false;
        return { success: false, message: '本地预览：模拟 API 写入失败。' };
      }
      if (!path.endsWith(`/plugin/${previewPluginId}`) && path !== `plugin/${previewPluginId}`) {
        throw new Error(`本地预览不支持此 API：PUT ${path}`);
      }
      config = { ...next, onlyonce: false, stop_current: false };
      return { success: true, message: '本地预览配置已保存。' };
    },
    failNextWrite: () => {
      failNextWrite = true;
    },
  };
}
