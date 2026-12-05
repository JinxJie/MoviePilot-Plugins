import type { HostApi, PluginConfig, Workbench } from '../types';
import { DEFAULT_CONFIG } from '../api';

export const previewId = 'Dian115Sign.preview';
export const previewConfig: PluginConfig = {
  ...DEFAULT_CONFIG,
  enabled: true,
  future_option: { retained: true },
};
/** 后端 workbench 的原始形状：两页前端会在 workbenchFromResponse 里投影成站点卡与记录表。 */
export const previewWorkbench = {
  today: '2026-12-05',
  enabled: true,
  configured: true,
  running: false,
  updated_at: '2026-12-05 09:30:12',
  lucky_mode: false,
  maximum_wheel: false,
  cron: '30 9 * * *',
  retry: { count: 2, interval: 10, budget: 3, attempts: 1, next_at: null },
  account: null,
  records: [
    {
      date: '2026-12-05',
      time: '09:30:08',
      mode: 'normal',
      tier: '',
      award: 5,
      balance: 125,
      streak: 7,
      success: true,
      already: false,
    },
    {
      date: '2026-12-04',
      time: '09:30:06',
      mode: 'lucky',
      tier: 'penalty',
      award: -3,
      balance: 120,
      streak: 6,
      success: true,
      already: false,
    },
    {
      date: '2026-12-03',
      time: '09:30:00',
      mode: 'normal',
      tier: '',
      award: null,
      balance: null,
      streak: null,
      success: false,
      already: false,
    },
  ],
  wheel: { records: [], last: null, pending_history: [] },
} as unknown as Workbench;
export function createPreviewApi(): HostApi {
  let config = structuredClone(previewConfig);
  return {
    get: async (path) => {
      if (path.endsWith('/workbench')) return structuredClone(previewWorkbench);
      if (path.startsWith('plugin/form/'))
        return { model: structuredClone(config), default_config: { ...DEFAULT_CONFIG } };
      return structuredClone(config);
    },
    put: async (_path, next) => {
      config = { ...next, onlyonce: false };
      return { success: true };
    },
  };
}
