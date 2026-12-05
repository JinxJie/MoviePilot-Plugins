import { afterEach, beforeEach, describe, it, expect, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import type { VueWrapper } from '@vue/test-utils';
import AppPage from './AppPage.vue';
import ConfigPage from './Config.vue';
import Page from './Page.vue';
import SettingsEditor from './SettingsEditor.vue';
import { DEFAULT_CONFIG } from '../lib/api';

// 三条论坛：药丸已就绪且有站点数据，蜂巢启用但未配置凭证（字段全是占位符），蓝影未启用。
const snapshot = () => ({
  enabled: true,
  updated_at: '2026-12-05 09:00:12',
  forums: [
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
        { label: '积分 / 余额', value: 0 },
        { label: '最近结果', value: '签到成功' },
      ],
      recent: {
        headers: ['日期', '奖励'],
        rows: [
          ['2026-12-05', '5'],
          ['2026-12-04', '5'],
        ],
      },
    },
    {
      key: 'fengchao',
      title: '蜂巢',
      icon: '🐝',
      enabled: true,
      ready: false,
      running: false,
      cron: '30 8 * * *',
      today: '未签到',
      status: '今日未签到',
      tone: 'warning',
      updated_at: '',
      // 后端对没有数据的字段给出占位符「—」，而不是空串。
      overview: [
        { label: '账号', value: '—' },
        { label: '积分 / 余额', value: '—' },
      ],
      recent: { headers: [], rows: [] },
    },
    {
      key: 'hdblue',
      title: '蓝影',
      icon: '🎬',
      enabled: false,
      ready: false,
      running: false,
      cron: '30 8 * * *',
      today: '未签到',
      status: '尚未执行',
      tone: 'grey',
      updated_at: '',
      overview: [],
      recent: { headers: [], rows: [] },
    },
  ],
  // 14 条记录轮换三个论坛；第 4、9 条失败，分属蜂巢与药丸。
  records: Array.from({ length: 14 }, (_, index) => ({
    forum: ['药丸', '蜂巢', '蓝影'][index % 3],
    time: `2026-12-${String(14 - index).padStart(2, '0')} 09:00:00`,
    status: index % 5 === 4 ? 'failed' : 'success',
    message: index % 5 === 4 ? '请求超时' : '签到成功',
    reward: 5,
    points: 0,
    streak: index,
  })),
});

function host(fail = false, data: ReturnType<typeof snapshot> = snapshot()) {
  return {
    get: vi.fn(async (path: string) => {
      if (path.endsWith('/workbench')) return data;
      if (fail) throw new Error('读取失败');
      if (path === 'plugin/form/ForumSignin') return { model: DEFAULT_CONFIG };
      if (path === 'plugin/ForumSignin')
        return { inv_cookie: 'keep-secret', future_option: { value: 1 } };
      throw new Error(`Unexpected path ${path}`);
    }),
    put: vi.fn(async () => ({ success: true })),
  };
}
type Host = ReturnType<typeof host>;
const norm = (text: string) => text.replace(/\s+/g, ' ');
const workbenchCalls = (api: Host) =>
  api.get.mock.calls.filter(([path]) => path.endsWith('/workbench')).length;
async function mountPage(api: Host, extra: Record<string, unknown> = {}) {
  const wrapper = mount(AppPage, { props: { api, ...extra } });
  await flushPromises();
  return wrapper;
}
// 让间隔为 0 的后续刷新链跑完，并等待提示随之消失。
async function settleFollowUps(wrapper: VueWrapper, api: Host, expected: number) {
  for (let round = 0; round < 40; round += 1) {
    await new Promise((resolve) => setTimeout(resolve, 10));
    await flushPromises();
    if (workbenchCalls(api) >= expected && !wrapper.find('.notice-banner').exists()) return;
  }
  throw new Error(
    `后续刷新未结束：${workbenchCalls(api)} 次，提示仍为 ${wrapper.find('.notice-banner').exists()}`,
  );
}
const tab = (wrapper: VueWrapper, name: 'signin' | 'settings') =>
  wrapper.get(`[role="tab"][aria-controls="panel-${name}"]`);

beforeEach(() => {
  // jsdom 没有实现滚动，替换成空实现以免刷出「Not implemented」。
  window.scrollTo = vi.fn();
  Element.prototype.scrollIntoView = vi.fn();
});
afterEach(() => {
  vi.restoreAllMocks();
});

describe('ForumSignin workbench', () => {
  it('shows two tabs and reads the cache with GET only', async () => {
    const api = host();
    const wrapper = await mountPage(api);
    expect(wrapper.findAll('[role="tab"]').map((item) => item.text())).toEqual(['状态', '设置']);
    expect(api.get.mock.calls.map(([path]) => path).sort()).toEqual(
      ['plugin/ForumSignin', 'plugin/ForumSignin/workbench', 'plugin/form/ForumSignin'].sort(),
    );
    expect(api.put).not.toHaveBeenCalled();
    expect(wrapper.get('#panel-signin').isVisible()).toBe(true);
    expect(wrapper.get('#panel-settings').isVisible()).toBe(false);
    expect(norm(wrapper.get('.summary-line').text())).toContain('今日已签到 1 / 3');
    expect(norm(wrapper.get('.summary-line').text())).toContain('账号就绪 1 / 3');
    const cards = wrapper.findAll('.forum-card');
    expect(cards).toHaveLength(3);
    expect(cards[0].classes()).toContain('forum-invites');
    expect(cards[1].classes()).toContain('forum-fengchao');
    expect(norm(cards[0].text())).toContain('签到成功');
    // 数值 0 必须显示为 0，不能被当成空值。
    expect(cards[0].get('dd').text()).toBe('0');
    expect(cards[0].findAll('button')).toHaveLength(1);
    // 只有标签没有数值的论坛不铺一整卡「—」，改为一句话提示。
    expect(cards[1].find('dl').exists()).toBe(false);
    expect(norm(cards[1].get('.forum-rows-empty').text())).toBe(
      '暂无缓存数据，签到或刷新论坛信息后显示。',
    );
    expect(cards[1].findAll('button').map((button) => button.text())).toEqual(['去配置']);
    wrapper.unmount();
  });

  it('expands and collapses the recent forum records panel', async () => {
    const wrapper = await mountPage(host());
    const toggle = wrapper.findAll('.forum-card')[0].get('button');
    await toggle.trigger('click');
    expect(toggle.text()).toBe('收起记录');
    expect(norm(wrapper.get('.recent-panel').text())).toContain('药丸 · 近期站点记录');
    expect(wrapper.findAll('.recent-panel tbody tr')).toHaveLength(2);
    await toggle.trigger('click');
    expect(wrapper.find('.recent-panel').exists()).toBe(false);
    expect(toggle.text()).toBe('近期记录');
    wrapper.unmount();
  });

  it('filters records by forum and status and loads more rows', async () => {
    const wrapper = await mountPage(host());
    expect(wrapper.findAll('.records-card tbody tr')).toHaveLength(10);
    expect(norm(wrapper.get('.records-more').text())).toContain('已显示 10 / 14 条');
    await wrapper.get('.records-more button').trigger('click');
    expect(wrapper.findAll('.records-card tbody tr')).toHaveLength(14);
    expect(wrapper.find('.records-more').exists()).toBe(false);

    await wrapper.get('[aria-label="按论坛筛选"]').setValue('蜂巢');
    expect(wrapper.findAll('.records-card tbody tr')).toHaveLength(5);
    expect(norm(wrapper.get('.records-block').text())).toContain('共 14 条');
    await wrapper.get('[aria-label="按状态筛选"]').setValue('failed');
    expect(wrapper.findAll('.records-card tbody tr')).toHaveLength(1);
    expect(norm(wrapper.get('.records-card').text())).toContain('请求超时');
    // 先翻页再改筛选，应回到第一页的条数。
    await wrapper.get('[aria-label="按状态筛选"]').setValue('success');
    await wrapper.get('[aria-label="按论坛筛选"]').setValue('all');
    expect(wrapper.findAll('.records-card tbody tr')).toHaveLength(10);
    wrapper.unmount();
  });

  it('links the master switch and unconfigured forums to their settings', async () => {
    const api = host(false, { ...snapshot(), enabled: false });
    const wrapper = await mountPage(api);
    expect(norm(wrapper.get('.summary-chip.is-warning').text())).toContain(
      '定时签到未开启 · 去开启',
    );
    await wrapper.get('.summary-chip.is-warning').trigger('click');
    expect(wrapper.get('#panel-signin').isVisible()).toBe(false);
    expect(wrapper.get('#panel-settings').isVisible()).toBe(true);
    expect(Element.prototype.scrollIntoView).not.toHaveBeenCalled();

    await tab(wrapper, 'signin').trigger('click');
    expect(window.scrollTo).toHaveBeenCalled();
    const configure = wrapper.findAll('.forum-card')[1].findAll('button')[0];
    expect(configure.text()).toBe('去配置');
    await configure.trigger('click');
    await flushPromises();
    expect(wrapper.get('#panel-settings').isVisible()).toBe(true);
    const scrollIntoView = Element.prototype.scrollIntoView as ReturnType<typeof vi.fn>;
    expect(scrollIntoView.mock.contexts[0].classList).toContain('forum-fengchao');
    expect(scrollIntoView).toHaveBeenLastCalledWith({ block: 'start' });
    wrapper.unmount();
  });

  it('keeps unsaved edits when switching tabs', async () => {
    const api = host();
    const wrapper = await mountPage(api);
    await tab(wrapper, 'settings').trigger('click');
    await wrapper.get('#forumsignin-inv-username').setValue('draft-name');
    await tab(wrapper, 'signin').trigger('click');
    await tab(wrapper, 'settings').trigger('click');
    expect((wrapper.get('#forumsignin-inv-username').element as HTMLInputElement).value).toBe(
      'draft-name',
    );
    expect(api.put).not.toHaveBeenCalled();
    wrapper.unmount();
  });

  it('locks configuration on read failure', async () => {
    const api = host(true);
    const wrapper = await mountPage(api);
    await tab(wrapper, 'settings').trigger('click');
    expect(wrapper.get('#panel-settings').text()).toContain('保存已禁用');
    expect(wrapper.findComponent(SettingsEditor).exists()).toBe(false);
    expect(api.put).not.toHaveBeenCalled();
    wrapper.unmount();
  });

  it('saves full configuration and follows up a one-shot run on the status tab', async () => {
    const api = host();
    const wrapper = await mountPage(api, { followUpIntervalMs: 0 });
    await tab(wrapper, 'settings').trigger('click');
    const editor = wrapper.getComponent(SettingsEditor);
    await editor.get('#forumsignin-inv-username').setValue('new-name');
    await editor.findAll('input[role="switch"]')[2].setValue(true);
    await editor.get('form').trigger('submit');
    await flushPromises();
    expect(api.put).toHaveBeenCalledTimes(1);
    const [path, payload] = api.put.mock.calls[0] as unknown as [string, Record<string, unknown>];
    expect(path).toBe('plugin/ForumSignin');
    expect(payload).toMatchObject({
      inv_cookie: 'keep-secret',
      inv_username: 'new-name',
      future_option: { value: 1 },
      onlyonce: true,
    });
    expect(wrapper.emitted('save')?.[0]?.[0]).toMatchObject({
      onlyonce: false,
      refresh_now: false,
    });
    // 提交后回到状态页给出提示，并自动读取几次结果。
    expect(wrapper.get('#panel-signin').isVisible()).toBe(true);
    expect(norm(wrapper.get('.notice-banner').text())).toContain('立即签到一次');
    // 首次读取 1 次 + 保存后静默刷新 1 次 + 后续自动读取 3 次。
    await settleFollowUps(wrapper, api, 5);
    expect(api.put).toHaveBeenCalledTimes(1);
    // 一次性开关已复位，回到设置页不会再次提交。
    await tab(wrapper, 'settings').trigger('click');
    const switches = wrapper.getComponent(SettingsEditor).findAll('input[role="switch"]');
    expect((switches[2].element as HTMLInputElement).checked).toBe(false);
    expect((wrapper.get('#forumsignin-inv-username').element as HTMLInputElement).value).toBe(
      'new-name',
    );
    wrapper.unmount();
  });

  it('refreshes the status once after a plain save without leaving settings', async () => {
    const api = host();
    const wrapper = await mountPage(api, { followUpIntervalMs: 0 });
    await tab(wrapper, 'settings').trigger('click');
    await wrapper.getComponent(SettingsEditor).get('#forumsignin-inv-username').setValue('rename');
    await wrapper.getComponent(SettingsEditor).get('form').trigger('submit');
    await flushPromises();
    expect(api.put).toHaveBeenCalledTimes(1);
    expect(wrapper.get('#panel-settings').isVisible()).toBe(true);
    expect(wrapper.find('.notice-banner').exists()).toBe(false);
    expect(workbenchCalls(api)).toBe(2);
    wrapper.unmount();
  });

  it('uses the Config save event without issuing a duplicate PUT', async () => {
    const api = host();
    const wrapper = mount(ConfigPage, { props: { api } });
    await flushPromises();
    expect(wrapper.get('.forumsignin-root').classes()).toContain('config-page');
    expect(wrapper.get('.forumsignin-root').attributes('data-host')).toBe('web');
    expect(wrapper.get('#forumsignin-inv-cookie').attributes('type')).toBe('password');
    expect(wrapper.get('#forumsignin-fc-key').attributes('type')).toBe('password');
    expect(
      wrapper.findAll('.badge-forum').map((badge) => badge.element.closest('section')?.className),
    ).toEqual([
      expect.stringContaining('forum-invites'),
      expect.stringContaining('forum-fengchao'),
      expect.stringContaining('forum-hdblue'),
    ]);
    await wrapper.get('form').trigger('submit');
    expect(wrapper.emitted('save')?.[0]?.[0]).toMatchObject({
      inv_cookie: 'keep-secret',
      future_option: { value: 1 },
    });
    expect(api.put).not.toHaveBeenCalled();
    wrapper.unmount();
  });

  it('marks the web host and keeps its own light theme by default', async () => {
    const wrapper = await mountPage(host());
    expect(wrapper.get('.forumsignin-root').attributes('data-host')).toBe('web');
    expect(wrapper.get('.forumsignin-root').attributes('data-theme')).toBe('light');
    wrapper.unmount();
  });

  it('only forwards the close capability when the host provides one', async () => {
    // App 壳不传 onClose：不显示点了没反应的关闭按钮。
    const shell = mount(Page, { props: { api: host() } });
    await flushPromises();
    expect(shell.find('[aria-label="关闭"]').exists()).toBe(false);
    shell.unmount();

    const web = mount(Page, { props: { api: host(), onClose: () => {} } });
    await flushPromises();
    expect(web.find('[aria-label="关闭"]').exists()).toBe(true);
    web.unmount();
  });

  it('switches to the App layout and follows the shell theme', async () => {
    const root = document.documentElement;
    root.dataset.mpShellPlatform = 'ios';
    root.dataset.mpShellTheme = 'dark';
    root.dataset.mpShellViewport = 'mobile-portrait';
    try {
      const wrapper = await mountPage(host());
      const page = wrapper.get('.forumsignin-root');
      expect(page.attributes('data-host')).toBe('app');
      expect(page.attributes('data-platform')).toBe('ios');
      expect(page.attributes('data-theme')).toBe('dark');
      // 手动切换后以本次选择为准。
      await page.get('[aria-label="切换浅色主题"]').trigger('click');
      expect(page.attributes('data-theme')).toBe('light');
      wrapper.unmount();

      const config = mount(ConfigPage, { props: { api: host() } });
      await flushPromises();
      expect(config.get('.forumsignin-root').classes()).toContain('config-page');
      expect(config.get('.forumsignin-root').attributes('data-host')).toBe('app');
      // 配置页没有主题按钮，始终跟随宿主。
      expect(config.get('.forumsignin-root').attributes('data-theme')).toBe('dark');
      config.unmount();
    } finally {
      for (const key of Object.keys(root.dataset)) {
        if (key.startsWith('mpShell')) delete root.dataset[key];
      }
      await flushPromises();
    }
  });
});
