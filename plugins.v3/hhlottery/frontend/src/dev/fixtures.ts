import type { PluginConfig, WorkbenchSnapshot } from '../types';

export const previewPluginId = 'HHLottery';

export const previewConfig: PluginConfig = {
  enabled: false,
  cron: '5 0 * * *',
  cookie_source: 'site',
  host: 'hhanclub.net',
  cookie: '',
  site_url: 'https://hhanclub.net',
  interval: 8,
  max_count: 0,
  reserve_beans: 0,
  notify: true,
  notify_interval: 100,
  clean_mail: true,
  onlyonce: false,
  stop_current: false,
  save_epoch: 2,
  save_id: 'preview-save-id',
  current_save_version: '2-2',
  grand_stop: true,
  gambler_mode: false,
  big_prize_keywords: 'VIP,邀请,780000',
};

export const previewSnapshot: WorkbenchSnapshot = {
  state: 'idle',
  running: false,
  pending: false,
  error: null,
  balance: { value: 1286420, time: new Date().toISOString() },
  today: { rounds: 1, count: 37, cost: 3700, earned: 22300, pnl: 18600, wins: 4 },
  retained: { rounds: 6, count: 181, cost: 18100, earned: 92600, pnl: 74500, wins: 23 },
  total: { rounds: 24, count: 642, cost: 64200, earned: 158900, pnl: 94700, wins: 71 },
  daily: [
    { date: '11/27', count: 24, cost: 2400, earned: 14800, pnl: 12400 },
    { date: '11/28', count: 19, cost: 1900, earned: 10100, pnl: 8200 },
    { date: '11/29', count: 42, cost: 4200, earned: 20900, pnl: 16700 },
    { date: '11/30', count: 28, cost: 2800, earned: 9600, pnl: 6800 },
    { date: '12/01', count: 31, cost: 3100, earned: 14900, pnl: 11800 },
    { date: '12/02', count: 37, cost: 3700, earned: 22300, pnl: 18600 },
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
      cost: 3700,
      earned: 22300,
      pnl: 18600,
      balance: 1286420,
      stop_reason: '命中大奖：VIP 体验',
      wins: 4,
    },
    {
      number: 5,
      time: '2026-12-01 00:05:39',
      count: 31,
      cost: 3100,
      earned: 14900,
      pnl: 11800,
      balance: 1267820,
      stop_reason: '',
      wins: 3,
    },
    {
      number: 4,
      time: '2026-11-30 00:05:37',
      count: 28,
      cost: 2800,
      earned: 9600,
      pnl: 6800,
      balance: 1256020,
      stop_reason: '余额低于保留线',
      wins: 2,
    },
  ],
  scope: { limit: 200, rounds: 6, from: '2026-11-27', to: '2026-12-02' },
  next_run: null,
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
