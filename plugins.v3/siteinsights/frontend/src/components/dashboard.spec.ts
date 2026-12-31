import { flushPromises, mount } from '@vue/test-utils';
import { describe, expect, it, vi } from 'vitest';
import { settings, type MonitorSite, type SigninHistory, type Site } from '../model';
import Dashboard from './Dashboard.vue';

const today = '2026-12-30';
const gb = 1024 ** 3;

function makeSite(
  id: string,
  name: string,
  values: {
    up: number;
    down: number;
    upload: number;
    download: number;
    seeding: number;
    size: number;
    bonus: number;
    signed?: boolean | null;
    alerts?: string[];
    updated?: string;
  },
): Site {
  const history = Array.from({ length: 7 }, (_, i) => {
    const day = new Date(Date.parse(today) - (6 - i) * 86400000).toISOString().slice(0, 10);
    return {
      day,
      up: values.up,
      down: values.down,
      upload: values.upload,
      download: values.download,
      ratio: 0,
      seeding: values.seeding,
      size: values.size,
      bonus: values.bonus,
      seed_delta: 0,
      size_delta: 0,
      bonus_delta: 0,
      leeching: 0,
      unread: 0,
      issue: '',
    };
  });
  return {
    id,
    name,
    icon: '',
    username: '',
    level: '',
    joined: '',
    updated: values.updated ?? `${today} 10:26:00`,
    alerts: values.alerts ?? [],
    signed_today: values.signed ?? null,
    scarcity: [],
    history,
  };
}

const siteA = makeSite('1', '站点A', {
  up: 20 * gb,
  down: 0,
  upload: 100 * gb,
  download: 10 * gb,
  seeding: 100,
  size: 50 * gb,
  bonus: 12_345_678,
  signed: true,
  alerts: ['连续 7 天上传无增长'],
  updated: `${today} 10:26:00`,
});
const siteB = makeSite('2', '站点B', {
  up: 10 * gb,
  down: 2 * gb,
  upload: 200 * gb,
  download: 30 * gb,
  seeding: 50,
  size: 25 * gb,
  bonus: 3_000_000,
  signed: false,
  alerts: ['连续 7 天上传无增长', '数据过期'],
  updated: `${today} 09:10:00`,
});

const history: SigninHistory = {
  today,
  dates: [],
  sites: [],
  summary: { total: 6, success: 3, login_only: 1, failed: 2, retry: 3, login_success: 4 },
  status: {
    started: true,
    running: false,
    total: 6,
    done: 6,
    failed: 2,
    current: '',
    mode: 'both',
    started_at: `${today}T10:26:00+08:00`,
    finished_at: `${today}T10:27:40+08:00`,
    message: '任务完成：6 站，失败 2 站',
  },
  signin_sites: ['all'],
  login_sites: ['all'],
};

function host(options: {
  sites?: Site[];
  history?: unknown;
  config?: ReturnType<typeof settings>;
  snapshotError?: boolean;
}) {
  const get = vi.fn(async (path: string) => {
    if (path.endsWith('/preferences')) return options.config ?? settings();
    if (path.includes('/snapshot?')) {
      if (options.snapshotError) throw new Error('offline');
      return { today, sites: options.sites ?? [siteA, siteB], profile: null };
    }
    if (path.endsWith('/signin/history')) {
      return 'history' in options ? options.history : history;
    }
    return {};
  });
  return { get, props: { pluginId: 'SiteInsights', api: { get, put: vi.fn() } } };
}

describe('站点数仓仪表盘', () => {
  it('汇总今日流量、核心指标与今日签到状态', async () => {
    const { props } = host({});
    const w = mount(Dashboard, { props });
    try {
      await flushPromises();
      const text = w.text();
      expect(text).toContain('12月30日 · 2 站');
      expect(text).toContain('2 站需关注');
      expect(text).toContain('今日净上传');
      expect(text).toContain('+28 GiB');
      expect(text).toContain('↑ 30 GiB');
      expect(text).toContain('↓ 2 GiB');
      const kpis = w.findAll('.si-wd-kpi').map((node) => node.text());
      expect(kpis).toEqual([
        '累计上传300 GiB',
        '累计下载40 GiB',
        '做种数150',
        '做种体积75 GiB',
        '魔力值1534.6 万',
        '综合分享率7.50',
      ]);
      expect(w.findAll('.si-wd-col')).toHaveLength(7);
      expect(w.get('.si-wd-signin .si-wd-state-pill').text()).toBe('有失败');
      expect(w.get('.si-wd-signin-main').text()).toContain('3');
      expect(w.get('.si-wd-signin-main').text()).toContain('/ 6 站已签到');
      expect(w.findAll('.si-wd-legend li').map((node) => node.text())).toEqual([
        '成功3',
        '仅登录1',
        '失败2',
      ]);
      expect(w.findAll('.si-wd-bar span')).toHaveLength(3);
      expect(w.get('.si-wd-signin-msg').text()).toContain('任务完成：6 站，失败 2 站');
      expect(w.get('.si-wd-signin-msg').text()).toContain('10:27');
      expect(w.get('.si-wd-signin-msg').text()).toContain('待重试 3');
      expect(w.findAll('.si-wd-chip').map((node) => node.text())).toEqual([
        '连续 7 天上传无增长2',
        '数据过期1',
      ]);
      expect(w.get('.si-wd-updated').text()).toBe('更新于 12-30 10:26');
    } finally {
      w.unmount();
    }
  });

  it('签到执行中显示进度与当前站点', async () => {
    const running: SigninHistory = {
      ...history,
      summary: { total: 0, success: 0, login_only: 0, failed: 0, retry: 0, login_success: 0 },
      status: {
        started: true,
        running: true,
        total: 63,
        done: 10,
        failed: 1,
        current: 'Depth Studio',
        mode: 'both',
        started_at: `${today}T10:26:00+08:00`,
        finished_at: '',
        message: '正在执行自动签到…',
      },
    };
    const { props } = host({ history: running });
    const w = mount(Dashboard, { props });
    try {
      await flushPromises();
      expect(w.get('.si-wd-state-pill').text()).toBe('运行中');
      expect(w.get('.si-wd-signin-main').text()).toContain('9');
      expect(w.get('.si-wd-signin-main').text()).toContain('/ 63 站已签到');
      expect(w.get('.si-wd-signin-msg').text()).toContain('正在签到：Depth Studio');
      expect(w.findAll('.si-wd-legend li').map((node) => node.text())).toEqual([
        '成功9',
        '失败1',
        '待执行53',
      ]);
    } finally {
      w.unmount();
    }
  });

  it('未启用或读取不到自动签到时按快照核验签到状态', async () => {
    const { props } = host({ history: { unexpected: true }, config: settings() });
    const w = mount(Dashboard, { props });
    try {
      await flushPromises();
      expect(w.get('.si-wd-state-pill').text()).toBe('未启用');
      expect(w.get('.si-wd-signin-main').text()).toContain('/ 2 站已签到');
      expect(w.findAll('.si-wd-legend li').map((node) => node.text())).toEqual(['已签1', '未签1']);
      expect(w.get('.si-wd-signin-msg').text()).toContain('自动签到未启用，按站点核验');
    } finally {
      w.unmount();
    }
  });

  it('App 插件壳内嵌仪表盘跟随宿主主题并标记 app 宿主', async () => {
    const root = document.documentElement;
    Object.assign(root.dataset, {
      mpShellPlatform: 'android',
      mpShellSurface: 'dashboard',
      mpShellTheme: 'dark',
      mpShellViewport: 'mobile-portrait',
    });
    const { props } = host({ config: settings({ theme: 'light' }) });
    const w = mount(Dashboard, { props });
    try {
      await flushPromises();
      await new Promise((resolve) => setTimeout(resolve, 0));
      await flushPromises();
      const widget = w.get('.si-widget');
      expect(widget.attributes('data-host')).toBe('app');
      expect(widget.attributes('data-surface')).toBe('dashboard');
      expect(widget.attributes('data-theme')).toBe('dark');
    } finally {
      w.unmount();
      for (const key of ['mpShellPlatform', 'mpShellSurface', 'mpShellTheme', 'mpShellViewport']) {
        delete root.dataset[key];
      }
      await new Promise((resolve) => setTimeout(resolve, 0));
    }
  });

  it('网页宿主忽略插件固定主题并跟随系统外观', async () => {
    const original = window.matchMedia;
    window.matchMedia = vi.fn().mockReturnValue({
      matches: true,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    }) as unknown as typeof window.matchMedia;
    const { props } = host({ config: settings({ theme: 'light' }) });
    const w = mount(Dashboard, { props });
    try {
      await flushPromises();
      const widget = w.get('.si-widget');
      expect(widget.attributes('data-host')).toBe('web');
      expect(widget.attributes('data-theme')).toBe('dark');
    } finally {
      w.unmount();
      window.matchMedia = original;
    }
  });

  it('无告警时显示全部正常，读取失败时可重新加载', async () => {
    const quiet = host({
      sites: [
        { ...siteA, alerts: [] },
        { ...siteB, alerts: [] },
      ],
    });
    const w = mount(Dashboard, { props: quiet.props });
    try {
      await flushPromises();
      expect(w.get('.si-wd-pill').text()).toBe('全部正常');
      expect(w.get('.si-wd-chip.is-ok').text()).toBe('暂无告警');
    } finally {
      w.unmount();
    }
    const broken = host({ snapshotError: true });
    const failed = mount(Dashboard, { props: broken.props });
    try {
      await flushPromises();
      expect(failed.text()).toContain('读取失败，请稍后重试');
      const calls = broken.get.mock.calls.length;
      await failed.get('.si-wd-state button').trigger('click');
      await flushPromises();
      expect(broken.get.mock.calls.length).toBeGreaterThan(calls);
    } finally {
      failed.unmount();
    }
  });

  it('显示由近至远的站庆条带与站点状态汇总，位于页脚上方', async () => {
    const monitor = (
      name: string,
      open: string,
      extra: Partial<MonitorSite> = {},
    ): MonitorSite => ({
      name,
      domain: `${name}.example`,
      aliases: [],
      status: 'healthy',
      status_text: '运行中',
      site_type: '内站',
      year: open.slice(0, 4),
      open_time: open,
      close_time: '',
      duration_text: '',
      anniversary_text: '',
      ...extra,
    });
    const { props } = host({
      sites: [
        { ...siteA, name: '猫站', monitor: monitor('猫站', '2019-01-01') },
        {
          ...siteB,
          name: '高清视界',
          monitor: monitor('高清视界', '2015-01-27'),
        },
        {
          ...siteA,
          id: '3',
          name: '蝴蝶',
          monitor: monitor('蝴蝶', '2009-03-13', { status: 'closed', status_text: '已关站' }),
        },
      ],
    });
    const w = mount(Dashboard, { props });
    try {
      await flushPromises();
      const strip = w.get('.si-wd-anniv');
      expect(strip.find('.si-wd-anniv-title').text()).toBe('站庆时间');
      expect(w.findAll('.si-wd-anniv-chip').map((node) => node.text())).toEqual([
        '猫站2天',
        '高清视界28天',
      ]);
      expect(w.findAll('.si-wd-anniv-status .si-anniv-st').map((node) => node.text())).toEqual([
        '运行中 2',
        '已关站 1',
      ]);
      const card = w.get('.si-wd-card');
      const order = [...card.element.children].map((el) => el.className);
      expect(order.indexOf('si-wd-anniv')).toBeLessThan(order.indexOf('si-wd-foot'));
    } finally {
      w.unmount();
    }
  });
});
