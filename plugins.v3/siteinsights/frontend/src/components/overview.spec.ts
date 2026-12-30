import { mount, flushPromises } from '@vue/test-utils';
import { describe, expect, it, vi } from 'vitest';
import AppPage from './AppPage.vue';
import Page from './Page.vue';
import SiteStatus from './SiteStatus.vue';
import SiteIcon from './SiteIcon.vue';
import Directory from './Directory.vue';
import Dashboard from './Dashboard.vue';
import { type Config, latestFlow, flowDay, settings } from '../model';

const today = '2026-12-14';
const sites = ['海湾', '松林', '晴空'].map((name, i) => ({
  id: String(i + 1),
  name,
  username: `test${i}`,
  level: 'Power User',
  alerts: [] as string[],
  scarcity: [],
  signed_today: [false, true, null][i],
  url: `https://site${i}.invalid/`,
  reachable: [true, false, null][i],
  checked_at: i === 2 ? '' : today + ' 17:05:00',
  history: [
    { day: '2026-12-13', up: 20, down: 10, bonus: 10 - i, ratio: i + 1 },
    {
      day: today,
      up: 10 - i,
      down: 4 + i,
      upload: 120,
      download: 30,
      bonus: i === 2 ? null : i * 20,
      ratio: i + 3,
      seeding: 45,
      size: 300,
    },
  ],
}));
async function render(
  privacy = false,
  profileActivity: Record<string, string> = {},
  rows = sites,
  extra: Partial<Config> = {},
) {
  const api = {
    get: vi.fn(async (path: string) => {
      if (path.endsWith('/preferences')) return settings({ privacy, ...extra });
      if (path.includes('/profile?')) {
        const site_id = new URLSearchParams(path.split('?')[1]).get('site_id') ?? '';
        return {
          site_id,
          today,
          ok: true,
          updated: false,
          last_login: '',
          last_at: profileActivity[site_id] ?? '',
          checked_at: `${today} 12:00:00`,
          message: '站点个人中心',
        };
      }
      return { today, sites: rows, profile: { name: 'Alex', avatar: '' } };
    }),
    put: vi.fn(),
  };
  const wrapper = mount(AppPage, {
    props: { pluginId: 'Demo', api },
    global: { stubs: { teleport: true } },
  });
  await flushPromises();
  return wrapper;
}

describe('站点总览', () => {
  it('总览页不显示口径说明文字，数据洞察排在站点状态之前', async () => {
    const rows = sites.map((s, i) => (i === 0 ? { ...s, alerts: ['暂无有效快照'] } : s));
    const w = await render(false, {}, rows);
    try {
      const text = w.text();
      for (const removed of [
        '今日上传可计算',
        '仅部分站点有数据',
        '个站点数据不完整',
        '最近动向读取自站点个人中心',
        '汇总近期流量变化',
        '根据站点自动补充',
        '流量按站点记账',
      ]) {
        expect(text).not.toContain(removed);
      }
      const order = w.findAll('.si-main > *').map((n) => n.classes().join(' '));
      const insight = order.findIndex((c) => c.includes('insight-card'));
      const status = order.findIndex((c) => c.includes('si-status'));
      const limit = order.findIndex((c) => c.includes('limit-card'));
      expect(insight).toBeGreaterThan(-1);
      expect(status).toBeGreaterThan(insight);
      expect(limit).toBeGreaterThan(status);
    } finally {
      w.unmount();
    }
  });

  it('站点的明确状态优先，跨日、站点错配及访问失败时保留补充记录', async () => {
    const rows = Array.from({ length: 6 }, (_, i) => ({
      ...sites[i % 3],
      id: String(i + 1),
      icon: '',
      joined: '',
      updated: '',
      history: [],
    }));
    const get = vi.fn(async (path: string) => {
      const id = new URLSearchParams(path.split('?')[1]).get('site_id');
      if (id === '6') throw new Error('offline');
      return {
        site_id: id === '5' ? '1' : id,
        today: id === '4' ? '2026-12-13' : today,
        signed_today: id === '3' ? null : id === '1' || id === '4',
      };
    });
    const w = mount(SiteStatus, {
      props: { sites: rows, today, api: { get, put: vi.fn() }, pluginId: 'Demo' },
    });
    try {
      await flushPromises();
      const labels = w.findAll('.status-sign');
      expect(labels.map((el) => el.text())).toEqual([
        '已签到',
        '未签到',
        '未确认',
        '未签到',
        '已签到',
        '未确认',
      ]);
      expect(labels[1].attributes('title')).toBe('站点首页');
      expect(labels[4].attributes('title')).toContain('AutoSignIn');
      await w.get('.status-actions button').trigger('click');
      await flushPromises();
      expect(get).toHaveBeenCalledWith('plugin/Demo/attendance?site_id=1&refresh=true');
    } finally {
      w.unmount();
    }
  });
  it('站点状态卡片不翻页，弹窗展示全部站点并支持筛选与搜索', async () => {
    const rows = Array.from({ length: 7 }, (_, i) => ({
      ...sites[0],
      id: String(i + 1),
      name: `站点${i + 1}`,
      icon: '',
      joined: '',
      updated: '',
      history: [],
    }));
    const get = vi.fn(async (path: string) => {
      const site_id = new URLSearchParams(path.split('?')[1]).get('site_id') ?? '';
      if (path.includes('/attendance?')) return { site_id, today, signed_today: true };
      return {
        site_id,
        today,
        ok: true,
        updated: false,
        last_login: '',
        last_at: `${today} 09:00:00`,
        checked_at: `${today} 12:00:00`,
        message: '站点个人中心',
      };
    });
    const w = mount(SiteStatus, {
      props: { sites: rows, today, api: { get, put: vi.fn() }, pluginId: 'Demo' },
    });
    try {
      expect(w.findAll('.status-actions button').map((b) => b.text())).not.toContain('下一页');
      expect(w.findAll('.status-row:not(.status-head)')).toHaveLength(7);
      expect(w.get('.status-list').classes()).toContain('status-list-scroll');
      await w.get('.si-row > button').trigger('click');
      expect(w.emitted('more')).toHaveLength(1);
    } finally {
      w.unmount();
    }
    const app = await render(false, {}, rows);
    try {
      await app.get('.si-status .si-row > button').trigger('click');
      await vi.waitFor(() => expect(app.find('[role="dialog"]').exists()).toBe(true));
      const dialog = app.get('[role="dialog"]');
      expect(dialog.text()).toContain('站点状态');
      expect(dialog.findAll('.status-row:not(.status-head)')).toHaveLength(7);
      expect(dialog.text()).not.toContain('下一页');
      expect(app.get('.si-root').classes()).toContain('si-dialog-open');
      const search = dialog.get('input[aria-label="搜索站点"]');
      await search.setValue('站点7');
      expect(dialog.findAll('.status-row:not(.status-head)')).toHaveLength(1);
      expect(dialog.text()).toContain('显示 1 / 1 站');
      await dialog.get('button[aria-label="关闭站点状态"]').trigger('click');
      await flushPromises();
      expect(app.find('[role="dialog"]').exists()).toBe(false);
      expect(app.get('.si-root').classes()).not.toContain('si-dialog-open');
    } finally {
      app.unmount();
    }
  });
  it('签到不可用时显示简短原因并在标题给出完整说明', async () => {
    const rows = [
      { ...sites[0], id: '1', signed_today: null, icon: '', joined: '', updated: '', history: [] },
      { ...sites[0], id: '2', signed_today: null, icon: '', joined: '', updated: '', history: [] },
      { ...sites[0], id: '3', signed_today: null, icon: '', joined: '', updated: '', history: [] },
    ];
    const get = vi.fn(async (path: string) => {
      const site_id = new URLSearchParams(path.split('?')[1]).get('site_id') ?? '';
      if (path.includes('/attendance?')) {
        if (site_id === '1')
          return {
            site_id,
            today,
            signed_today: null,
            state: 'logged_out',
            message: '站点登录状态已失效，请更新 Cookie',
          };
        if (site_id === '2')
          return {
            site_id,
            today,
            signed_today: null,
            state: 'unsupported',
            message: '站点首页未发现签到入口或明确签到状态',
          };
        return {
          site_id,
          today,
          signed_today: false,
          state: 'unsigned',
          message: '站点首页显示今日未签到',
        };
      }
      return {
        site_id,
        today,
        ok: false,
        updated: false,
        last_login: '',
        last_at: '',
        checked_at: '',
        message: '未读取',
      };
    });
    const w = mount(SiteStatus, {
      props: { sites: rows, today, api: { get, put: vi.fn() }, pluginId: 'Demo' },
    });
    try {
      await flushPromises();
      const signs = w.findAll('.status-sign');
      expect(signs.map((el) => el.text())).toEqual(['登录失效', '不支持', '未签到']);
      expect(signs[0].attributes('title')).toContain('登录状态已失效');
      expect(signs[1].attributes('title')).toContain('未发现签到入口');
      expect(signs[0].classes()).toContain('si-warn');
      expect(signs[1].classes()).toContain('si-muted');
    } finally {
      w.unmount();
    }
  });
  it('个人中心读取失败时显示原因，并保留站点最近动向兜底', async () => {
    const rows = Array.from({ length: 2 }, (_, i) => ({
      ...sites[0],
      id: String(i + 1),
      name: `站点${i + 1}`,
      icon: '',
      joined: '',
      updated: '',
      history: [],
    }));
    const get = vi.fn(async (path: string) => {
      const site_id = new URLSearchParams(path.split('?')[1]).get('site_id') ?? '';
      if (path.includes('/attendance?')) return { site_id, today, signed_today: null };
      return {
        site_id,
        today,
        ok: false,
        updated: false,
        last_login: '',
        last_at: '',
        checked_at: `${today} 12:00:00`,
        message: site_id === '1' ? '站点登录状态已失效，请更新站点 Cookie 或手动补录。' : '',
      };
    });
    const w = mount(SiteStatus, {
      props: { sites: rows, today, api: { get, put: vi.fn() }, pluginId: 'Demo' },
    });
    try {
      await flushPromises();
      const badges = w.findAll('.status-badge');
      expect(badges.map((el) => el.text())).toEqual(['登录失效', '读取失败']);
      expect(badges[0].attributes('title')).toContain('登录状态已失效');
    } finally {
      w.unmount();
    }
  });
  it('仅支持 API Key 的站点显示无活跃数据且不标记为告警', async () => {
    const rows = [
      {
        ...sites[0],
        id: '1',
        name: '站点1',
        icon: '',
        joined: '',
        updated: '',
        history: [],
      },
    ];
    const get = vi.fn(async (path: string) => {
      const site_id = new URLSearchParams(path.split('?')[1]).get('site_id') ?? '';
      if (path.includes('/attendance?')) return { site_id, today, signed_today: null };
      return {
        site_id,
        today,
        ok: false,
        updated: false,
        last_login: '',
        last_at: '',
        checked_at: `${today} 12:00:00`,
        message: 'SunnyPT 仅支持 API Key，开放接口未提供最近活跃时间，无法读取最近动向。',
      };
    });
    const w = mount(SiteStatus, {
      props: { sites: rows, today, api: { get, put: vi.fn() }, pluginId: 'Demo' },
    });
    try {
      await flushPromises();
      const badge = w.find('.status-badge');
      expect(badge.text()).toBe('API 无活跃');
      expect(badge.classes()).toContain('si-muted');
      expect(badge.classes()).not.toContain('si-warn');
      expect(badge.attributes('title')).toContain('仅支持 API Key');
    } finally {
      w.unmount();
    }
  });
  it('个人中心本次读取失败但快照已有最近动向时保留日期', async () => {
    const rows = [
      {
        ...sites[0],
        id: '1',
        name: '站点1',
        icon: '',
        joined: '',
        updated: '',
        history: [],
        retention: {
          state: 'ok' as const,
          elapsed: 0,
          threshold: 20,
          last: '2026-12-14',
          last_at: '2026-12-14 09:00:00',
          source: '站点个人中心',
          reason: '',
          revision: 'r1',
          label: '未保号 · 距上次动向已过 0 天',
        },
      },
    ];
    const get = vi.fn(async (path: string) => {
      const site_id = new URLSearchParams(path.split('?')[1]).get('site_id') ?? '';
      if (path.includes('/attendance?')) return { site_id, today, signed_today: true };
      return {
        site_id,
        today,
        ok: false,
        updated: false,
        last_login: '',
        last_at: '',
        checked_at: `${today} 12:00:00`,
        message: '暂时无法读取站点个人中心，请稍后重试或手动补录。',
      };
    });
    const w = mount(SiteStatus, {
      props: { sites: rows, today, api: { get, put: vi.fn() }, pluginId: 'Demo' },
    });
    try {
      await flushPromises();
      expect(w.find('.status-badge').text()).toBe('今天 09:00');
      expect(w.find('.status-badge').classes()).not.toContain('si-warn');
    } finally {
      w.unmount();
    }
  });
  it('核验全部站点时强制刷新所有分页的签到与个人中心', async () => {
    const rows = Array.from({ length: 12 }, (_, i) => ({
      ...sites[0],
      id: String(i + 1),
      icon: '',
      joined: '',
      updated: '',
      history: [],
    }));
    const get = vi.fn(async (path: string) => {
      const site_id = new URLSearchParams(path.split('?')[1]).get('site_id') ?? '';
      if (path.includes('/attendance?')) return { site_id, today, signed_today: true };
      if (path.includes('/profile?'))
        return {
          site_id,
          today,
          ok: true,
          updated: false,
          last_login: '',
          last_at: `${today} 09:00:00`,
          checked_at: `${today} 12:00:00`,
          message: '站点个人中心',
        };
      return null;
    });
    const w = mount(SiteStatus, {
      props: { sites: rows, today, api: { get, put: vi.fn() }, pluginId: 'Demo' },
    });
    try {
      await flushPromises();
      expect(w.findAll('.status-row:not(.status-head)')).toHaveLength(12);
      const all = w.findAll('.status-actions button').find((b) => b.text() === '核验全部站点')!;
      await all.trigger('click');
      await flushPromises();
      const refresh = get.mock.calls
        .map(([path]) => String(path))
        .filter((path) => path.includes('refresh=true'));
      expect(refresh.filter((path) => path.includes('/attendance?'))).toHaveLength(12);
      expect(refresh.filter((path) => path.includes('/profile?'))).toHaveLength(12);
      expect(new Set(refresh.map((path) => path.match(/site_id=(\d+)/)?.[1]))).toHaveLength(12);
    } finally {
      w.unmount();
    }
  });
  it('今日签到独立于最近访问，站标跳转与详情分开', async () => {
    const w = await render();
    try {
      const labels = w.findAll('.si-status .status-sign');
      expect(labels.map((el) => el.text())).toEqual(['未签到', '已签到', '未确认']);
      expect(labels[0].classes()).toContain('si-neg');
      expect(labels[1].classes()).toContain('si-pos');
      expect(labels[2].classes()).toContain('si-muted');
      expect(w.find('button a.si-icon').exists()).toBe(false);
      expect(w.findAll('.si-legend .si-amount')).toHaveLength(3);
      expect(w.get('.si-legend .si-amount').text()).toMatch(/B$/);
      const link = w.get('.si-status a.si-icon');
      expect(link.attributes()).toMatchObject({
        href: 'https://site0.invalid/',
        target: '_blank',
        rel: 'noopener noreferrer',
      });
      expect(w.get('.si-legend a').attributes('href')).toBe('https://site0.invalid/');
      link.element.addEventListener('click', (e) => e.preventDefault(), { once: true });
      await link.trigger('click');
      expect(w.get('h1').text()).toContain('Alex');
      await w.get('.si-status .si-detail-action').trigger('click');
      expect(w.get('h1').text()).toBe('海湾');
      expect(w.get('h1 a').attributes('href')).toBe('https://site0.invalid/');
    } finally {
      w.unmount();
    }
  });
  it('PB 舍入的增量在历史记录标注约等并说明误差', async () => {
    const point = {
      upload: 100,
      download: 10,
      bonus: 5,
      ratio: 2,
      seeding: 1,
      size: 10,
      leeching: 1,
      unread: 0,
      seed_delta: null,
      size_delta: null,
      bonus_delta: null,
      issue: '',
    };
    const rows = [
      {
        ...sites[0],
        history: [
          {
            ...point,
            day: '2026-12-13',
            up: 2 ** 40,
            down: 0,
            up_approx: true,
            down_approx: false,
          },
          { ...point, day: today, up: 0, down: 1, up_approx: true, down_approx: false },
        ],
      },
    ];
    const w = await render(false, {}, rows);
    try {
      await w.get('.si-status .si-detail-action').trigger('click');
      const table = w.findAll('table').find((t) => t.text().includes('做种变化'));
      expect(table?.text()).toContain('≈ 读数未变');
      expect(table?.text()).toContain('≈ 1 TiB');
      expect(w.text()).toContain('0.001 PiB');
    } finally {
      w.unmount();
    }
  });
  it('仅为有效站点首页提供链接，保留无图标占位', async () => {
    const w = mount(SiteIcon, {
      props: { site: { name: '海湾', url: 'https://site.invalid:8443/path?private=x' } },
    });
    try {
      expect(w.attributes('href')).toBe('https://site.invalid:8443/');
      for (const url of ['', 'javascript:alert(1)', 'https://user:pass@site.invalid/', 'broken']) {
        await w.setProps({ site: { name: '海湾', url } });
        expect(w.attributes('href')).toBeUndefined();
        expect(w.attributes('data-initial')).toBe('海');
      }
    } finally {
      w.unmount();
    }
  });
  it('切换各页时复用顶部导航，问候与搜索随正文滚动', async () => {
    const w = await render();
    try {
      const mast = w.get('.si-mast');
      const nav = mast.get('nav');
      expect(nav.findAll('button').map((button) => button.text())).toEqual([
        '总览',
        '站点',
        '签到',
      ]);
      for (const button of nav.findAll('button')) {
        await button.trigger('click');
        expect(button.attributes('aria-pressed')).toBe('true');
        expect(w.get('nav').element).toBe(nav.element);
        expect(mast.element.parentElement).toBe(w.get('.si-main').element);
        expect(mast.find('h1').exists()).toBe(false);
        expect(mast.find('.si-actions [aria-label="全局搜索"]').exists()).toBe(true);
        expect(w.find('.si-context [aria-label="全局搜索"]').exists()).toBe(false);
      }
    } finally {
      w.unmount();
    }
  });
  it('弹窗转发一次关闭事件，不显示用户头像，无回调时隐藏关闭键', async () => {
    const close = vi.fn();
    const api = {
      get: vi.fn(async (path: string) =>
        path.endsWith('/preferences')
          ? settings()
          : {
              today,
              sites,
              profile: { name: 'Alex', avatar: 'data:image/png;base64,YWJj' },
            },
      ),
      put: vi.fn(),
    };
    for (const onClose of [close, undefined]) {
      const w = mount(Page, { props: { pluginId: 'Demo', api, onClose } });
      try {
        await flushPromises();
        expect(w.get('h1').text()).toContain('Alex');
        expect(w.find('.si-tools img').exists()).toBe(false);
        const button = w.find('button[aria-label="关闭"]');
        expect(button.exists()).toBe(!!onClose);
        if (onClose) await button.trigger('click');
      } finally {
        w.unmount();
      }
    }
    expect(close).toHaveBeenCalledTimes(1);
  });
  it('站标失效时以首字装饰占位，切换站点后加载新图标', async () => {
    const icon = 'data:image/png;base64,YWJj';
    const w = mount(SiteIcon, { props: { site: { name: '松林', icon } } });
    try {
      expect(w.get('img').attributes('src')).toBe(icon);
      await w.get('img').trigger('error');
      expect(w.find('img').exists()).toBe(false);
      expect(w.attributes('data-initial')).toBe('松');
      expect(w.text()).toBe('');
      const next = 'data:image/x-icon;base64,ZGVm';
      await w.setProps({ site: { name: '海湾', icon: next } });
      expect(w.get('img').attributes('src')).toBe(next);
      expect(w.attributes('data-initial')).toBeUndefined();
    } finally {
      w.unmount();
    }
  });
  it('周期选项为当天、7 天、30 天、一年和自定义', async () => {
    const w = await render();
    try {
      const buttons = w.findAll('.si-intro .si-segment button');
      expect(buttons.map((b) => b.text())).toEqual(['当天', '7 天', '30 天', '一年', '自定义']);
      await buttons[0].trigger('click');
      expect(buttons[0].attributes('aria-pressed')).toBe('true');
      expect(w.find('[role="slider"]').exists()).toBe(true);
    } finally {
      w.unmount();
    }
  });
  it('全部站点在独立弹窗展示，不拉长排行卡片', async () => {
    const rows = Array.from({ length: 7 }, (_, i) => ({
      ...sites[i % 3],
      id: String(i + 1),
      name: `站点${i + 1}`,
      icon: '',
      joined: '',
      updated: '',
    }));
    const w = await render(false, {}, rows);
    try {
      expect(w.get('.si-ranking').findAll('.si-rank')).toHaveLength(5);
      expect(w.find('[role="dialog"]').exists()).toBe(false);
      await w.get('.si-ranking .si-more').trigger('click');
      await vi.waitFor(() => expect(w.find('[role="dialog"]').exists()).toBe(true));
      const dialog = w.get('[role="dialog"]');
      expect(dialog.text()).toContain('全部站点排行');
      expect(dialog.text()).toContain('上传量');
      expect(dialog.findAll('.si-rank')).toHaveLength(7);
      expect(w.get('.si-ranking').findAll('.si-rank')).toHaveLength(5);
      expect(w.get('.si-root').classes()).toContain('si-dialog-open');
      await dialog.get('button[aria-label="关闭站点排行"]').trigger('click');
      await flushPromises();
      expect(w.find('[role="dialog"]').exists()).toBe(false);
      expect(w.get('.si-root').classes()).not.toContain('si-dialog-open');
    } finally {
      w.unmount();
    }
  });
  it('排行弹窗支持搜索、筛选与指标切换并保留原排名', async () => {
    const base = sites[0];
    const rows = [
      { ...base, id: '1', name: '甲站', username: 'alice', level: 'VIP', alerts: ['分享率偏低'] },
      { ...base, id: '2', name: '乙站', username: 'bob', level: 'Power User', alerts: [] },
      { ...base, id: '3', name: '丙站', username: 'carol', level: 'User', alerts: ['数据过期'] },
      { ...base, id: '4', name: '丁站', username: 'dave', level: 'User', alerts: [] },
      { ...base, id: '5', name: '戊站', username: 'erin', level: 'User', alerts: [] },
      { ...base, id: '6', name: '己站', username: 'frank', level: 'User', alerts: [] },
    ];
    const w = await render(false, {}, rows, {
      favorites: ['1', '3'],
      groups: { '1': '主力', '2': '备用' },
      retention: true,
    });
    try {
      await w.get('.si-ranking .si-more').trigger('click');
      await vi.waitFor(() => expect(w.find('[role="dialog"]').exists()).toBe(true));
      const dialog = () => w.get('[role="dialog"]');
      expect(dialog().findAll('.si-rank')).toHaveLength(6);
      const filter = dialog().get('select[aria-label="筛选排行"]');
      expect(filter.findAll('option').map((o) => o.text())).toEqual([
        '全部',
        '收藏',
        '分组：主力',
        '分组：备用',
        '需关注',
        '正常',
        '未保号',
        '待确认',
        '数据过期',
        '低分享率',
        '未读',
      ]);
      await filter.setValue('收藏');
      expect(
        dialog()
          .findAll('.si-place')
          .map((el) => el.text()),
      ).toEqual(['01', '03']);
      expect(dialog().text()).toContain('筛出 2/6 站');
      await filter.setValue('分组：主力');
      expect(dialog().findAll('.si-rank')).toHaveLength(1);
      expect(dialog().text()).toContain('甲站');
      await filter.setValue('需关注');
      expect(dialog().findAll('.si-rank')).toHaveLength(2);
      expect(dialog().text()).toContain('甲站');
      expect(dialog().text()).toContain('丙站');
      await filter.setValue('正常');
      expect(dialog().findAll('.si-rank')).toHaveLength(4);
      await filter.setValue('低分享率');
      expect(dialog().findAll('.si-rank')).toHaveLength(1);
      expect(dialog().text()).toContain('甲站');
      await filter.setValue('数据过期');
      expect(dialog().findAll('.si-rank')).toHaveLength(1);
      expect(dialog().text()).toContain('丙站');
      await filter.setValue('全部');
      const search = dialog().get('input[aria-label="搜索排行站点"]');
      await search.setValue('bob');
      expect(dialog().findAll('.si-rank')).toHaveLength(1);
      expect(dialog().text()).toContain('乙站');
      await search.setValue('vip');
      expect(dialog().text()).toContain('甲站');
      await search.setValue('不存在');
      expect(dialog().findAll('.si-rank')).toHaveLength(0);
      expect(dialog().text()).toContain('没有符合筛选的站点');
      await search.setValue('');
      await dialog().get('select[aria-label="排行指标"]').setValue('bonus');
      expect((w.get('.si-ranking select').element as HTMLSelectElement).value).toBe('bonus');
      expect(dialog().text()).toContain('魔力值');
      expect(dialog().text()).toContain('6 站有数据');
    } finally {
      w.unmount();
    }
  });
  it('流量占比在独立弹窗展示全部站点，不聚合其他站点', async () => {
    const rows = Array.from({ length: 10 }, (_, i) => ({
      ...sites[i % 3],
      id: String(i + 1),
      name: `站点${i + 1}`,
      icon: '',
      joined: '',
      updated: '',
      history: [
        {
          day: today,
          up: (i + 1) * 10,
          down: 1,
          upload: (i + 1) * 100,
          download: 10,
          ratio: i + 1,
          seeding: 1,
          size: 1,
          bonus: 0,
        },
      ],
    }));
    const w = await render(false, {}, rows);
    try {
      const panel = w.get('.si-panel');
      expect(panel.findAll('.si-legend .si-analysis-row')).toHaveLength(9);
      expect(panel.text()).toContain('其他 2 站');
      await panel.get('.si-more').trigger('click');
      await vi.waitFor(() => expect(w.find('[role="dialog"]').exists()).toBe(true));
      const dialog = w.get('[role="dialog"]');
      expect(dialog.text()).toContain('流量占比');
      expect(dialog.findAll('.si-legend .si-analysis-row')).toHaveLength(10);
      expect(dialog.text()).not.toContain('其他');
      await dialog.get('button[aria-label="关闭流量占比"]').trigger('click');
      await flushPromises();
      expect(w.find('[role="dialog"]').exists()).toBe(false);
    } finally {
      w.unmount();
    }
  });
  it('以双曲线展示，切换排行并跟随选中日期，不把缺失积分排为零', async () => {
    const w = await render(false, {
      1: `${today} 09:12:00`,
      2: '2026-12-13 21:30:00',
    });
    try {
      expect(w.get('h1').text()).toContain('Alex');
      expect(w.findAll('.si-tile')).toHaveLength(4);
      expect(w.get('.si-tiles').text()).toContain('综合分享率');
      expect(w.findAll('.si-plot path')).toHaveLength(2);
      expect(w.get('.si-status .status-head').text()).toContain('站点名称');
      expect(w.get('.si-status .status-head').text()).toContain('状态');
      expect(w.get('.si-status .status-head').text()).toContain('流量');
      expect(w.findAll('.si-status .status-badge').map((el) => el.text())).toEqual([
        '今天 09:12',
        '昨天 21:30',
        '未读取',
      ]);
      const metric = w.get('[aria-label="排行指标"]');
      await metric.setValue('bonus');
      expect(w.findAll('.si-rank')).toHaveLength(2);
      expect(w.get('.si-rank').text()).toContain('松林');
      await w.get('[role="slider"]').trigger('keydown', { key: 'End' });
      expect(w.get('.si-center strong').text()).toBe('27 B');
      await w.get('[role="slider"]').trigger('keydown', { key: 'ArrowLeft' });
      expect(w.get('.si-center strong').text()).toBe('60 B');
      expect(w.get('.si-rank').text()).toContain('海湾');
      await metric.setValue('ratio');
      expect(w.get('.si-rank').text()).toContain('晴空');
    } finally {
      w.unmount();
    }
  });
  it('指标卡周期增量跟随所选天数变化', async () => {
    const w = await render();
    try {
      const tiles = () => w.findAll('.si-tile');
      expect(tiles()[0].text()).toContain('7天 +87 B');
      expect(tiles()[1].text()).toContain('7天 +45 B');
      const seg = w.get('.si-intro .si-segment');
      await seg.findAll('button')[0].trigger('click');
      await flushPromises();
      expect(tiles()[0].text()).toContain('今日 +27 B');
      expect(tiles()[1].text()).toContain('今日 +15 B');
      await seg.findAll('button')[2].trigger('click');
      await flushPromises();
      expect(tiles()[0].text()).toContain('30天 +87 B');
      await seg.findAll('button')[3].trigger('click');
      await flushPromises();
      expect(tiles()[0].text()).toContain('一年 +87 B');
    } finally {
      w.unmount();
    }
  });
  it('隐私模式隐藏个人资料，搜索可跨页进入单站并返回', async () => {
    const w = await render(true);
    try {
      expect(w.text()).not.toContain('Alex');
      await w.findAll('nav button')[2].trigger('click');
      await flushPromises();
      const input = w.get('[aria-label="全局搜索"]');
      await input.setValue('未知站');
      expect(w.text()).toContain('没有匹配');
      await input.setValue('松林');
      await input.trigger('keydown', { key: 'Enter' });
      expect(w.get('h1').text()).toBe('松林');
      expect(w.find('.si-results').exists()).toBe(false);
      await w.get('.si-back').trigger('click');
      await vi.waitFor(() => expect(w.find('.si-signin').exists()).toBe(true));
    } finally {
      w.unmount();
    }
  });
  it('头部固定不随滚动收起，全局搜索覆盖账号、分组、域名与页面设置', async () => {
    const w = await render(false, {}, sites, { groups: { '2': '高清组' } });
    try {
      const root = w.get('.si-root').element as HTMLElement;
      const mast = w.get('.si-mast');
      expect(mast.find('.si-search-toggle').exists()).toBe(false);
      Object.defineProperty(root, 'scrollTop', { value: 120, configurable: true });
      root.dispatchEvent(new Event('scroll'));
      await flushPromises();
      expect(mast.classes()).not.toContain('si-mast--collapsed');
      const input = w.get('[aria-label="全局搜索"]');
      await input.setValue('test1');
      expect(w.get('.si-results').text()).toContain('松林');
      expect(w.get('.si-results').text()).toContain('账号：test1');
      await input.setValue('高清组');
      expect(w.get('.si-results').text()).toContain('松林');
      expect(w.get('.si-results').text()).toContain('分组：高清组');
      await input.setValue('site1.invalid');
      expect(w.get('.si-results').text()).toContain('松林');
      expect(w.get('.si-results').text()).toContain('域名：site1.invalid');
      await input.setValue('站庆');
      const quick = w.findAll('.si-quick-row').map((row) => row.text());
      expect(quick.some((text) => text.includes('站点监护'))).toBe(true);
      expect(quick.some((text) => text.includes('统计报告'))).toBe(true);
      await input.setValue('签到');
      const signinPage = w.findAll('.si-quick-row').find((row) => row.get('b').text() === '签到')!;
      await signinPage.trigger('click');
      await vi.waitFor(() => expect(w.find('.si-signin').exists()).toBe(true));
    } finally {
      w.unmount();
    }
  });
  it('打开插件只读取现有快照，手动刷新显示进度并在完成后重载快照', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    try {
      let status = {
        started: false,
        running: false,
        total: 0,
        done: 0,
        failed: 0,
        current: '',
        message: '',
      };
      const post = vi.fn(async (path: string) => {
        if (path.endsWith('/refresh')) {
          status = {
            started: true,
            running: true,
            total: 2,
            done: 0,
            failed: 0,
            current: '站点A',
            message: '正在刷新站点数据…',
          };
          return status;
        }
        return {};
      });
      const get = vi.fn(async (path: string) => {
        if (path.endsWith('/preferences')) return settings();
        if (path.endsWith('/refresh')) {
          status = {
            ...status,
            running: false,
            done: status.total,
            message: `刷新完成：${status.total} 站`,
          };
          return status;
        }
        return { today, sites, profile: null };
      });
      const w = mount(AppPage, {
        props: { pluginId: 'Demo', api: { get, post, put: vi.fn() } },
        global: { stubs: { teleport: true } },
      });
      try {
        await flushPromises();
        // 打开插件不再触发全量刷新，只读取现有快照。
        expect(post).not.toHaveBeenCalled();
        expect(get.mock.calls.filter(([path]) => String(path).includes('/snapshot?'))).toHaveLength(
          1,
        );
        await w.get('[aria-label="刷新全部站点数据"]').trigger('click');
        expect(post).toHaveBeenCalledWith('plugin/Demo/refresh', { force: true });
        expect(w.get('.si-refresh-note').text()).toBe('正在刷新站点数据… 0/2 · 站点A');
        await vi.advanceTimersByTimeAsync(1000);
        await flushPromises();
        expect(w.get('.si-refresh-note').text()).toBe('刷新完成：2 站');
        expect(get.mock.calls.filter(([path]) => String(path).includes('/snapshot?'))).toHaveLength(
          2,
        );
        await w.get('[aria-label="刷新全部站点数据"]').trigger('click');
        await vi.advanceTimersByTimeAsync(1000);
        await flushPromises();
        expect(w.get('.si-refresh-note').text()).toBe('刷新完成：2 站');
        expect(get.mock.calls.filter(([path]) => String(path).includes('/snapshot?'))).toHaveLength(
          3,
        );
      } finally {
        w.unmount();
      }
    } finally {
      vi.useRealTimers();
    }
  });
  it('打开或切换插件只读取快照，不发起全量刷新', async () => {
    const post = vi.fn(async () => ({}));
    const get = vi.fn(async (path: string) =>
      path.endsWith('/preferences') ? settings() : { today, sites, profile: null },
    );
    const w = mount(AppPage, {
      props: { pluginId: 'Demo', api: { get, post, put: vi.fn() } },
      global: { stubs: { teleport: true } },
    });
    try {
      await flushPromises();
      expect(post).not.toHaveBeenCalled();
      expect(get.mock.calls.filter(([path]) => String(path).includes('/snapshot?'))).toHaveLength(
        1,
      );
      await w.setProps({ pluginId: 'Demo2' });
      await flushPromises();
      expect(post).not.toHaveBeenCalled();
      expect(get.mock.calls.filter(([path]) => String(path).includes('/snapshot?'))).toHaveLength(
        2,
      );
    } finally {
      w.unmount();
    }
  });
  it('各站最新快照按最近更新日汇总流量并标注日期', async () => {
    const point = {
      upload: 100,
      download: 10,
      bonus: 5,
      ratio: 2,
      seeding: 1,
      size: 10,
      leeching: 1,
      unread: 0,
      seed_delta: null,
      size_delta: null,
      bonus_delta: null,
      issue: '',
    };
    const rows = [
      {
        ...sites[0],
        id: '1',
        icon: '',
        joined: '',
        updated: '',
        history: [
          { ...point, day: '2026-12-13', up: 20, down: 10 },
          { ...point, day: today, up: 10, down: 4 },
        ],
      },
      {
        ...sites[1],
        id: '2',
        icon: '',
        joined: '',
        updated: '',
        history: [{ ...point, day: '2026-12-13', up: 5, down: 1 }],
      },
      { ...sites[2], id: '3', icon: '', joined: '', updated: '', history: [] },
    ];
    expect(latestFlow(rows, today)).toEqual({
      label: '各站最近更新日',
      up: 15,
      down: 5,
      net: 10,
    });
    expect(latestFlow([rows[0]], today)).toMatchObject({ label: '今日', up: 10, net: 6 });
    expect(latestFlow([rows[1]], today)).toMatchObject({ label: '2026-12-13', up: 5 });
    expect(flowDay('2026-12-13', today)).toBe('12-13');
    expect(flowDay(today, today)).toBe('今日');
    expect(flowDay(undefined, today)).toBe('');
    const directory = mount(Directory, {
      props: { sites: rows, config: settings(), today, saving: false },
    });
    try {
      const cards = directory.findAll('article');
      expect(cards[0].text()).toContain('今日 ↑ 10 B');
      expect(cards[1].text()).toContain('12-13 ↑ 5 B');
      expect(cards[2].text()).toContain('暂无增量');
    } finally {
      directory.unmount();
    }
    const api = {
      get: vi.fn(async (path: string) => {
        if (path.endsWith('/preferences')) return settings();
        return { today, sites: rows, profile: null };
      }),
      put: vi.fn(),
    };
    const widget = mount(Dashboard, {
      props: { pluginId: 'Demo', api, dashboardKey: 'small' },
      global: { stubs: { teleport: true } },
    });
    try {
      await flushPromises();
      expect(widget.text()).toContain('今日净上传');
      expect(widget.text()).toContain('+6 B');
      expect(widget.text()).toContain('↑ 10 B');
      expect(widget.text()).toContain('↓ 4 B');
    } finally {
      widget.unmount();
    }
  });
});
