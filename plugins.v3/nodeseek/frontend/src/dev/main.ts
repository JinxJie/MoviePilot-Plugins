import { createApp } from 'vue';
import AppPage from '../components/AppPage.vue';
import { DEFAULT_CONFIG } from '../lib/api';

const records = Array.from({ length: 23 }, (_, index) => {
  const failed = index === 3 || index === 11;
  const already = index === 7;
  const day = String(5 - Math.floor(index / 4)).padStart(2, '0');
  return {
    forum: 'NodeSeek',
    time: `2026-12-${day} 00:30:12`,
    status: failed ? 'failed' : already ? 'already' : 'success',
    message: failed ? 'Cloudflare JS 挑战未通过' : already ? '今日已签到过' : '签到成功',
    reward: failed || already ? '' : `+${index % 6}`,
    points: String(index * 5),
    streak: '',
  };
});
const workbench = {
  enabled: true,
  updated_at: '2026-12-05 00:30:12',
  forums: [
    {
      key: 'nodeseek',
      title: 'NodeSeek',
      icon: 'N',
      enabled: true,
      ready: true,
      running: false,
      cron: '30 0 * * *',
      today: '已签到',
      status: '签到成功',
      tone: 'success',
      updated_at: '2026-12-05 00:30:12',
      overview: [
        { label: '累计签到', value: '18' },
        { label: '累计鸡腿', value: '0' },
        { label: '当前鸡腿', value: '4210' },
        { label: '本月签到', value: '5' },
        { label: '今日状态', value: '已签到' },
        { label: '最近结果', value: '签到成功，获得 0 鸡腿' },
      ],
      recent: {
        headers: ['日期', '结果', '鸡腿收益', '当前鸡腿'],
        rows: [
          ['2026-12-05', '签到成功', '+0', '4210'],
          ['2026-12-04', '签到成功', '+5', '4210'],
          ['2026-12-03', '已签到', '—', '4205'],
        ],
      },
    },
  ],
  records,
};
let config: Record<string, unknown> = {
  ...DEFAULT_CONFIG,
  enabled: true,
  cookie: 'local-preview-cookie',
};

createApp(AppPage, {
  pluginId: 'NodeSeek',
  api: {
    get: async (path: string) =>
      path.endsWith('/workbench')
        ? workbench
        : path.includes('/form/')
          ? { model: DEFAULT_CONFIG }
          : config,
    put: async (_path: string, payload: Record<string, unknown>) => {
      config = { ...payload, onlyonce: false };
      return { success: true, message: '配置已保存。' };
    },
  },
}).mount('#app');
