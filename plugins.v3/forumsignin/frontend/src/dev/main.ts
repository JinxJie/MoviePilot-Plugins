import { createApp } from 'vue';
import AppPage from '../components/AppPage.vue';
import { DEFAULT_CONFIG } from '../lib/api';

// 本地预览（npm run dev）用的示例数据：三个论坛各代表一种典型状态。
const forums = [
  {
    key: 'invites',
    title: '药丸',
    icon: '💊',
    enabled: true,
    ready: true,
    running: false,
    cron: '0 9 * * *',
    today: '已签到',
    status: '✅ 签到成功',
    tone: 'success',
    updated_at: '2026-12-05 09:00:12',
    overview: [
      { label: '账号', value: 'moviefan' },
      { label: '积分 / 余额', value: 1286 },
      { label: '奖励', value: '+12' },
      { label: '连续签到', value: '23' },
      { label: '最近结果', value: '签到成功，获得 12 魔力' },
    ],
    recent: {
      headers: ['日期', '剩余药丸', '累计天数'],
      rows: [
        ['2026-12-05', '1286', '23'],
        ['2026-12-04', '1274', '22'],
        ['2026-12-03', '1262', '21'],
      ],
    },
  },
  {
    key: 'fengchao',
    title: '蜂巢',
    icon: '🐝',
    enabled: true,
    ready: true,
    running: false,
    cron: '30 8 * * *',
    today: '未签到',
    status: '今日未签到',
    tone: 'warning',
    updated_at: '2026-12-04 08:31:05',
    overview: [
      { label: '账号', value: '影迷小王（🏆VIP3）' },
      { label: '积分 / 余额', value: 4210 },
      { label: '奖励', value: '+8' },
      { label: '连续签到', value: '41' },
      { label: '最近结果', value: '签到成功，获得 8 积分' },
    ],
    recent: {
      headers: ['日期', '奖励'],
      rows: [
        ['2026-12-04', '8'],
        ['2026-12-03', '8'],
        ['2026-12-02', '6'],
      ],
    },
  },
  {
    key: 'hdblue',
    title: '蓝影',
    icon: '🎬',
    enabled: true,
    ready: false,
    running: false,
    cron: '30 8 * * *',
    today: '未签到',
    status: '上次签到失败',
    tone: 'error',
    updated_at: '2026-12-04 08:30:41',
    overview: [
      { label: '账号', value: '—' },
      { label: '积分 / 余额', value: '—' },
      { label: '奖励', value: '—' },
      { label: '连续签到', value: '—' },
      { label: '最近结果', value: '签到密钥无效（401）' },
    ],
    recent: { headers: [], rows: [] },
  },
];
const records = Array.from({ length: 23 }, (_, index) => {
  const failed = index === 1 || index === 7;
  const day = String(5 - Math.floor(index / 3)).padStart(2, '0');
  return {
    forum: ['药丸', '蜂巢', '蓝影'][index % 3],
    time: `2026-12-${day} 09:00:12`,
    status: failed ? 'failed' : 'success',
    message: failed ? '签到密钥无效（401）' : '签到成功',
    reward: failed ? '' : '8',
    points: failed ? '' : '4210',
    streak: failed ? '' : String(41 - Math.floor(index / 3)),
  };
});
let config: Record<string, unknown> = {
  ...DEFAULT_CONFIG,
  enabled: true,
  inv_enabled: true,
  fc_enabled: true,
};

createApp(AppPage, {
  pluginId: 'ForumSignin',
  api: {
    get: async (path: string) =>
      path.endsWith('/workbench')
        ? { enabled: true, updated_at: '2026-12-05 09:00:12', forums, records }
        : path.includes('/form/')
          ? { model: DEFAULT_CONFIG }
          : config,
    put: async (_path: string, payload: Record<string, unknown>) => {
      config = { ...payload, onlyonce: false, refresh_now: false };
      return { success: true };
    },
  },
}).mount('#app');
