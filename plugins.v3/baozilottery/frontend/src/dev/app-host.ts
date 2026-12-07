// 仅用于本地核对 App 插件壳外观，不参与联邦产物。
import { createApp } from 'vue';
import AppPage from '../components/AppPage.vue';
import Config from '../components/Config.vue';
import { DEFAULT_CONFIG, snapshotFromResponse } from '../lib/api';
import type { HostApi } from '../types';

const snapshot = snapshotFromResponse({
  state: 'idle',
  running: false,
  starting: false,
  pending: false,
  pending_detail: null,
  unknown_guard: false,
  enabled: true,
  error: null,
  balance: { value: 128642, time: '2026-12-04T08:12:00+08:00' },
  today: { rounds: 1, count: 37, cost: 3700, magic: 18600, pnl: 14900, wins: 4, thankyou: 2 },
  total: { rounds: 24, count: 642, cost: 64200, magic: 158900, pnl: 94700, wins: 71, thankyou: 31 },
  daily: [
    { date: '2026-11-29', count: 42, cost: 4200, magic: 20900, pnl: 16700 },
    { date: '2026-11-30', count: 28, cost: 2800, magic: 9600, pnl: 6800 },
    { date: '2026-12-01', count: 31, cost: 3100, magic: 14900, pnl: 11800 },
    { date: '2026-12-02', count: 37, cost: 3700, magic: 22300, pnl: 18600 },
    { date: '2026-12-03', count: 24, cost: 2400, magic: 14800, pnl: 12400 },
    { date: '2026-12-04', count: 12, cost: 1200, magic: 7600, pnl: 6400 },
  ],
  prizes: [
    { name: '临时邀请', type: 'invite', count: 3 },
    { name: '彩虹 ID', type: 'rainbow', count: 2 },
    { name: 'VIP 体验', type: 'vip', count: 1 },
    { name: '感谢参与', type: 'thankyou', count: 31 },
  ],
  records: [
    {
      number: 6,
      time: '2026-12-04T08:12:00+08:00',
      count: 37,
      cost: 3700,
      earned: 18600,
      pnl: 14900,
      balance: 128642,
      prizes: [
        ['临时邀请', 2],
        ['彩虹 ID', 1],
      ],
    },
    {
      number: 5,
      time: '2026-12-03T08:05:00+08:00',
      count: 31,
      cost: 3100,
      earned: 14900,
      pnl: 11800,
      balance: 113742,
      prizes: [['VIP 体验', 1]],
    },
  ],
  scope: { limit: 200, rounds: 2, from: '2026-12-03', to: '2026-12-04' },
  next_run: '2026-12-05T10:00:00+08:00',
  interval: 8,
  mode: 'auto',
});

const api: HostApi = {
  get: async (path: string) => {
    if (path.endsWith('/workbench')) return structuredClone(snapshot);
    return { ...DEFAULT_CONFIG };
  },
  post: async () => ({ success: true, message: '动作已接受' }),
  put: async () => ({ success: true, message: '配置已保存' }),
};

// 复刻 plugin-shell.html 的透明底：WebView 透出 App 原生背景。
document.body.style.margin = '0';
document.body.style.minHeight = '100vh';
document.body.style.background = '#0b0a12';
const style = document.documentElement.style;
style.setProperty('--mp-safe-top', '0px');
style.setProperty('--mp-safe-bottom', '34px');
style.setProperty('--mp-safe-left', '0px');
style.setProperty('--mp-safe-right', '0px');

const surface = new URLSearchParams(location.search).get('surface') ?? 'workbench';
const component = surface === 'config' ? Config : AppPage;

createApp(component, {
  api,
  pluginId: 'BaoziLottery',
  sourcePluginId: 'BaoziLottery',
  initialConfig: DEFAULT_CONFIG,
}).mount('#host');
