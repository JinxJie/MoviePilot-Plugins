import { flushPromises, mount } from '@vue/test-utils';
import { describe, expect, it, vi } from 'vitest';
import { settings, type Site } from '../model';
import SigninPanel from './SigninPanel.vue';

const site: Site = {
  id: '1',
  name: '海湾',
  icon: '',
  username: '',
  level: '',
  joined: '',
  updated: '',
  alerts: [],
  history: [],
  scarcity: [],
};
const today = '2026-12-18';
const history = {
  today,
  dates: [{ date: today, label: '12月18日' }],
  sites: [
    {
      site_id: '1',
      site: '海湾',
      signin: [
        {
          site_id: '1',
          site: '海湾',
          date: today,
          label: '12月18日',
          type: '签到',
          status: '签到成功，获得 10 魔力',
          success: true,
          logged_in: true,
        },
      ],
      login: [],
    },
  ],
  summary: { total: 1, success: 1, login_only: 0, failed: 0, retry: 0, login_success: 0 },
  status: {
    started: true,
    running: false,
    total: 1,
    done: 1,
    failed: 0,
    current: '',
    mode: 'both',
    started_at: today + 'T09:00:00+08:00',
    finished_at: today + 'T09:01:00+08:00',
    message: '任务完成：1 站，失败 0 站',
  },
  signin_sites: ['all'],
  login_sites: [],
};

function mountPanel(data: unknown = history) {
  const get = vi.fn(async (path: string) =>
    path.includes('/signin/status') ? (data as typeof history).status : data,
  );
  const post = vi.fn(async () => ({ ...(data as typeof history).status, running: false }));
  const w = mount(SigninPanel, {
    props: {
      api: { get, put: vi.fn(), post },
      pluginId: 'SiteInsights',
      sites: [site],
      config: settings({ signin_enabled: true, signin_sites: ['all'] }),
      today,
    },
  });
  return { w, get, post };
}

describe('自动签到页签', () => {
  it('展示今日统计、结果列表与近 7 天矩阵，并支持立即签到', async () => {
    const { w, post } = mountPanel();
    try {
      await flushPromises();
      expect(w.findAll('.si-today-tile-label').map((el) => el.text())).toEqual([
        '全部',
        '签到成功',
        '仅确认登录',
        '失败 / 待重试',
        '未执行',
      ]);
      expect(w.get('.si-today-tile.t-ok .si-today-tile-num').text()).toBe('1');
      expect(w.get('.si-today-list').text()).toContain('签到成功，获得 10 魔力');
      expect(w.findAll('.si-signin-cell')).toHaveLength(1);
      const buttons = w.findAll('.si-signin-actions button');
      expect(buttons.map((b) => b.text())).toEqual([
        '立即签到',
        '模拟登录',
        '全部执行',
        '清理今日缓存',
        '设置',
      ]);
      await buttons[0].trigger('click');
      await flushPromises();
      expect(post).toHaveBeenCalledWith('plugin/SiteInsights/signin/run', {
        mode: 'signin',
        clean: false,
      });
    } finally {
      w.unmount();
    }
  });
  it('签到结果已含登录状态时不重复右侧登录列，独立登录失败仍展示', async () => {
    const signinRecord = history.sites[0].signin[0];
    const loginRecord = {
      site_id: '1',
      site: '海湾',
      date: today,
      label: '12月18日',
      type: '登录',
      status: '模拟登录失败，Cookie已失效',
      success: false,
      logged_in: false,
    };
    const dup = {
      ...history,
      sites: [
        {
          site_id: '1',
          site: '海湾',
          signin: [
            {
              ...signinRecord,
              status: '签到失败：未识别到登录状态；模拟登录失败，Cookie已失效',
              success: false,
              logged_in: false,
            },
          ],
          login: [loginRecord],
        },
        {
          site_id: '2',
          site: '森林',
          signin: [
            {
              ...signinRecord,
              site_id: '2',
              site: '森林',
              status: '签到成功，获得 5 魔力',
              success: true,
              logged_in: true,
            },
          ],
          login: [{ ...loginRecord, site_id: '2', site: '森林' }],
        },
      ],
      summary: { total: 2, success: 1, login_only: 0, failed: 1, retry: 1, login_success: 0 },
    };
    const { w } = mountPanel(dup);
    try {
      await flushPromises();
      const rows = w.findAll('.si-today-row');
      expect(rows).toHaveLength(2);
      expect(rows[0].find('.si-today-name').text()).toBe('海湾');
      expect(rows[0].find('.si-today-msg').attributes('title')).toContain('Cookie已失效');
      expect(rows[0].find('.si-today-extra').exists()).toBe(false);
      expect(rows[1].find('.si-today-name').text()).toBe('森林');
      expect(rows[1].find('.si-today-extra').text()).toBe('登录：模拟登录失败，Cookie已失效');
      expect(rows[1].find('.si-today-extra').attributes('title')).toBe(
        '登录：模拟登录失败，Cookie已失效',
      );
    } finally {
      w.unmount();
    }
  });
});

describe('今日结果筛选', () => {
  const dayRecord = (
    siteId: string,
    siteName: string,
    status: string,
    ok: boolean,
    login: boolean,
  ) => ({
    site_id: siteId,
    site: siteName,
    date: today,
    label: '12月18日',
    type: '签到',
    status,
    success: ok,
    logged_in: login,
  });
  const filterHistory = {
    ...history,
    sites: [
      {
        site_id: '1',
        site: 'Alpha',
        signin: [dayRecord('1', 'Alpha', '签到成功，获得 5 魔力', true, true)],
        login: [],
      },
      {
        site_id: '2',
        site: 'Bravo',
        signin: [dayRecord('2', 'Bravo', '登录成功，签到未确认', false, true)],
        login: [],
      },
      {
        site_id: '3',
        site: 'Charlie',
        signin: [dayRecord('3', 'Charlie', '签到失败，Cookie已失效', false, false)],
        login: [],
      },
      { site_id: '4', site: 'Delta', signin: [], login: [] },
    ],
    summary: { total: 4, success: 1, login_only: 1, failed: 1, retry: 1, login_success: 0 },
  };

  it('默认按失败优先分组展示，统计卡片联动筛选与清空', async () => {
    const { w } = mountPanel(filterHistory);
    try {
      await flushPromises();
      expect(w.findAll('.si-today-row').map((row) => row.find('.si-today-name').text())).toEqual([
        'Charlie',
        'Bravo',
        'Alpha',
        'Delta',
      ]);
      expect(w.findAll('.si-today-group-head').map((el) => el.text())).toEqual([
        '失败 / 待重试 1 站',
        '仅确认登录 1 站',
        '签到成功 1 站',
        '未执行 1 站',
      ]);
      expect(w.get('.si-today-meta').text()).toContain('显示 4 / 4 站');
      expect(w.findAll('.si-today-tile-num').map((el) => el.text())).toEqual([
        '4',
        '1',
        '1',
        '1',
        '1',
      ]);
      expect(w.findAll('.si-today-tile-sub').map((el) => el.text())).toEqual([
        '已执行 3 站',
        '成功率 33%',
        '登录成功 0 站',
        '下次重试 1 站',
        '尚未执行',
      ]);
      expect(w.findAll('.si-today-tile')[0].classes()).toContain('active');
      expect(w.find('.si-today-clear').exists()).toBe(false);

      await w.get('.si-today-tile.t-fail').trigger('click');
      expect(w.findAll('.si-today-row')).toHaveLength(1);
      expect(w.get('.si-today-row .si-today-name').text()).toBe('Charlie');
      expect(w.findAll('.si-today-group-head')).toHaveLength(1);
      expect(w.get('.si-today-meta').text()).toContain('显示 1 / 4 站');
      const failTile = w.get('.si-today-tile.t-fail');
      expect(failTile.classes()).toContain('active');
      expect(failTile.attributes('aria-pressed')).toBe('true');
      // 再次点击已激活的统计卡片可取消筛选回到全部。
      await failTile.trigger('click');
      expect(w.findAll('.si-today-row')).toHaveLength(4);
      expect(w.findAll('.si-today-tile')[0].classes()).toContain('active');
      expect(w.find('.si-today-clear').exists()).toBe(false);
      // 筛选后可用清空筛选恢复全部。
      await w.get('.si-today-tile.t-fail').trigger('click');
      expect(w.findAll('.si-today-row')).toHaveLength(1);
      await w.get('.si-today-clear').trigger('click');
      expect(w.findAll('.si-today-row')).toHaveLength(4);
      expect(w.findAll('.si-today-tile')[0].classes()).toContain('active');
      expect(w.find('.si-today-clear').exists()).toBe(false);
    } finally {
      w.unmount();
    }
  });

  it('支持关键词搜索、空结果清空与按站名排序', async () => {
    const { w } = mountPanel(filterHistory);
    try {
      await flushPromises();
      const input = w.get('input[aria-label="搜索站点或结果关键词"]');
      await input.setValue('cookie');
      expect(w.findAll('.si-today-row').map((row) => row.find('.si-today-name').text())).toEqual([
        'Charlie',
      ]);
      expect(w.find('.si-today-clear').exists()).toBe(true);
      await input.setValue('不存在的站点');
      expect(w.find('.si-today-list').exists()).toBe(false);
      expect(w.get('.si-today-empty').text()).toContain('没有符合条件的站点');
      await w.get('.si-today-empty .si-today-clear').trigger('click');
      expect(w.findAll('.si-today-row')).toHaveLength(4);
      expect((input.element as HTMLInputElement).value).toBe('');

      await w.get('select[aria-label="排序方式"]').setValue('name');
      expect(w.findAll('.si-today-row').map((row) => row.find('.si-today-name').text())).toEqual([
        'Alpha',
        'Bravo',
        'Charlie',
        'Delta',
      ]);
      expect(w.findAll('.si-today-group-head')).toHaveLength(0);
      await w.get('.si-today-clear').trigger('click');
      expect((w.get('select[aria-label="排序方式"]').element as HTMLSelectElement).value).toBe(
        'priority',
      );
      expect(w.findAll('.si-today-group-head')).toHaveLength(4);
    } finally {
      w.unmount();
    }
  });
});

describe('签到入口联动', () => {
  it('签到页设置按钮直接打开自动签到设置分组', async () => {
    const api = {
      get: vi.fn(async (path: string) => {
        if (path.includes('/snapshot')) return { today, sites: [site], profile: null };
        if (path.includes('/preferences'))
          return settings({ signin_enabled: true, signin_sites: ['all'] });
        if (path.includes('/directory')) return { sites: [site] };
        if (path.includes('/signin/history')) return history;
        if (path.includes('/signin/status')) return history.status;
        if (path.includes('/attendance?'))
          return { site_id: '1', today, signed_today: true, state: '', message: '' };
        if (path.includes('/profile?')) return { site_id: '1', today, ok: false, message: '' };
        if (path.includes('/limit-rules')) return { rules: [] };
        return {};
      }),
      put: vi.fn(),
    };
    const AppPage = (await import('./AppPage.vue')).default;
    const w = mount(AppPage, {
      props: { api, pluginId: 'SiteInsights' },
      global: { stubs: { teleport: true } },
    });
    try {
      await flushPromises();
      await w
        .findAll('.si-mast nav button')
        .find((button) => button.text() === '签到')!
        .trigger('click');
      await flushPromises();
      await w
        .findAll('.si-signin-actions button')
        .find((button) => button.text() === '设置')!
        .trigger('click');
      await vi.waitFor(() => expect(w.find('nav[aria-label="设置分页"]').exists()).toBe(true));
      const nav = w.get('nav[aria-label="设置分页"]');
      expect(
        nav
          .findAll('button')
          .find((button) => button.attributes('aria-pressed') === 'true')
          ?.text(),
      ).toBe('自动签到');
      expect(w.get('[data-settings-tab="signin"]').attributes('style') ?? '').not.toContain(
        'display: none',
      );
    } finally {
      w.unmount();
    }
  });
});

describe('签到记录浏览', () => {
  it('卡片全部按钮打开弹窗并切换今日结果与近七天矩阵', async () => {
    const { w } = mountPanel();
    try {
      await flushPromises();
      const more = w.findAll('.si-signin-more');
      expect(more.map((button) => button.text())).toEqual(['全部站点 ↗', '全部 1 站']);
      await more[0].trigger('click');
      await flushPromises();
      const dialog = document.body.querySelector('[role="dialog"]') as HTMLElement;
      expect(dialog.textContent).toContain('今日签到结果');
      expect(dialog.textContent).toContain('签到成功，获得 10 魔力');
      const tabs = Array.from(
        dialog.querySelectorAll('.si-signin-dialog-tabs button'),
      ) as HTMLButtonElement[];
      tabs[1].click();
      await flushPromises();
      expect(document.body.querySelector('[role="dialog"]')?.textContent).toContain('近 7 天签到');
      expect(document.body.querySelectorAll('.si-signin-cell').length).toBeGreaterThan(0);
    } finally {
      w.unmount();
    }
  });
});
