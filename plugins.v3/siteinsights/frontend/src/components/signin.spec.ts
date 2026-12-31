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
      expect(w.get('.si-signin-stats').text()).toContain('今日签到成功');
      expect(w.get('.si-signin-list').text()).toContain('签到成功，获得 10 魔力');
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
      const rows = w.findAll('.si-signin-row');
      expect(rows).toHaveLength(2);
      expect(rows[0].find('.si-signin-result-text').attributes('title')).toContain('Cookie已失效');
      expect(rows[0].find('.si-signin-sub').exists()).toBe(false);
      expect(rows[1].find('.si-signin-sub').text()).toBe('登录：模拟登录失败，Cookie已失效');
      expect(rows[1].find('.si-signin-sub').attributes('title')).toBe(
        '登录：模拟登录失败，Cookie已失效',
      );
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
      expect(more.map((button) => button.text())).toEqual(['全部 1 站', '全部 1 站']);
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
