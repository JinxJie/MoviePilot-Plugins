import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import type { VueWrapper } from '@vue/test-utils';
import AppPage from './AppPage.vue';
import ConfigPage from './Config.vue';
import Page from './Page.vue';
import SettingsEditor from './SettingsEditor.vue';
import { DEFAULT_CONFIG } from '../lib/api';

const snapshot = () => ({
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
        { label: '最近结果', value: '签到成功' },
      ],
      recent: {
        headers: ['日期', '结果', '鸡腿收益', '当前鸡腿'],
        rows: [['2026-12-05', '签到成功', '+0', '4210']],
      },
    },
  ],
  records: Array.from({ length: 13 }, (_, index) => ({
    forum: 'NodeSeek',
    time: `2026-12-${String(13 - index).padStart(2, '0')} 00:30:00`,
    status: index === 2 ? 'failed' : index === 5 ? 'already' : 'success',
    message: index === 2 ? '请求超时' : '签到成功',
    reward: index === 2 || index === 5 ? '' : '+5',
    points: index === 2 ? '' : '0',
    streak: '',
  })),
});

function host(fail = false) {
  let config: Record<string, unknown> = { ...DEFAULT_CONFIG, cookie: 'keep-secret' };
  return {
    get: vi.fn(async (path: string) => {
      if (fail) throw new Error('读取失败');
      if (path.endsWith('/workbench')) return snapshot();
      if (path === 'plugin/form/NodeSeek') return { model: DEFAULT_CONFIG };
      if (path === 'plugin/NodeSeek') return config;
      throw new Error(`Unexpected path ${path}`);
    }),
    put: vi.fn(async (_path: string, payload: Record<string, unknown>) => {
      config = { ...payload, onlyonce: false };
      return { success: true, message: '配置已保存。' };
    }),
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
async function settleFollowUps(wrapper: VueWrapper, api: Host) {
  for (let round = 0; round < 40; round += 1) {
    await new Promise((resolve) => setTimeout(resolve, 10));
    await flushPromises();
    if (workbenchCalls(api) >= 5 && !wrapper.find('.notice-banner').exists()) return;
  }
  throw new Error('一次性签到的后续只读刷新未完成');
}
const tab = (wrapper: VueWrapper, name: 'signin' | 'settings') =>
  wrapper.get(`[role="tab"][aria-controls="panel-${name}"]`);

beforeEach(() => {
  window.scrollTo = vi.fn();
  Element.prototype.scrollIntoView = vi.fn();
});
afterEach(() => {
  vi.restoreAllMocks();
});

describe('NodeSeek workbench', () => {
  it('shows the two pages and reads local status without writing or returning credentials', async () => {
    const api = host();
    const wrapper = await mountPage(api);
    expect(wrapper.findAll('[role="tab"]').map((item) => item.text())).toEqual(['状态', '设置']);
    expect(api.put).not.toHaveBeenCalled();
    expect(api.get.mock.calls.map(([path]) => path).sort()).toEqual(
      ['plugin/NodeSeek', 'plugin/NodeSeek/workbench', 'plugin/form/NodeSeek'].sort(),
    );
    expect(wrapper.findAll('.forum-card')).toHaveLength(1);
    expect(wrapper.get('.forum-card').classes()).toContain('forum-nodeseek');
    expect(norm(wrapper.get('.summary-line').text())).toContain('今日已签到 1 / 1');
    expect(wrapper.get('.forum-card').text()).toContain('累计鸡腿');
    expect(wrapper.get('.forum-card').text()).toContain('0');
    expect(wrapper.text()).not.toContain('keep-secret');
    expect(wrapper.findAll('.records-card tbody tr')).toHaveLength(10);
    expect(wrapper.get('.records-more').text()).toContain('已显示 10 / 13 条');
    wrapper.unmount();
  });

  it('filters history by result, shows more rows, and expands recent local records', async () => {
    const wrapper = await mountPage(host());
    await wrapper.get('.records-more button').trigger('click');
    expect(wrapper.findAll('.records-card tbody tr')).toHaveLength(13);
    await wrapper.get('[aria-label="按状态筛选"]').setValue('failed');
    expect(wrapper.findAll('.records-card tbody tr')).toHaveLength(1);
    expect(wrapper.get('.records-card').text()).toContain('请求超时');
    const recentToggle = wrapper.get('.forum-card .text-link');
    await recentToggle.trigger('click');
    expect(wrapper.get('.recent-panel').text()).toContain('NodeSeek · 近期站点记录');
    expect(wrapper.findAll('.recent-panel tbody tr')).toHaveLength(1);
    wrapper.unmount();
  });

  it('keeps settings edits across tabs and locks save when config cannot be read', async () => {
    const api = host();
    const wrapper = await mountPage(api);
    await tab(wrapper, 'settings').trigger('click');
    await wrapper.get('#nodeseek-cron').setValue('0 1 * * *');
    await tab(wrapper, 'signin').trigger('click');
    await tab(wrapper, 'settings').trigger('click');
    expect((wrapper.get('#nodeseek-cron').element as HTMLInputElement).value).toBe('0 1 * * *');
    expect(api.put).not.toHaveBeenCalled();
    wrapper.unmount();

    const failed = host(true);
    const locked = await mountPage(failed);
    await tab(locked, 'settings').trigger('click');
    expect(locked.text()).toContain('为保护现有凭据，保存已禁用');
    expect(locked.findComponent(SettingsEditor).exists()).toBe(false);
    locked.unmount();
  });

  it('saves NodeSeek settings and returns to status after a one-shot run', async () => {
    const api = host();
    const wrapper = await mountPage(api, { followUpIntervalMs: 0 });
    await tab(wrapper, 'settings').trigger('click');
    await wrapper.get('#nodeseek-cron').setValue('15 2 * * *');
    await wrapper.get('#nodeseek-client-key').setValue('new-key');
    await wrapper.get('#nodeseek-accounts').setValue('name----password');
    const switches = wrapper.findAll('.settings-sections input[role="switch"]');
    await switches[1].setValue(true);
    await wrapper.get('form').trigger('submit');
    await flushPromises();
    expect(api.put).toHaveBeenCalledTimes(1);
    expect(api.put.mock.calls[0][0]).toBe('plugin/NodeSeek');
    expect(api.put.mock.calls[0][1]).toMatchObject({
      cookie: 'keep-secret',
      cron: '15 2 * * *',
      client_key: 'new-key',
      accounts: 'name----password',
      onlyonce: true,
    });
    expect(wrapper.get('#panel-signin').isVisible()).toBe(true);
    expect(wrapper.get('.notice-banner').text()).toContain('立即签到一次');
    await settleFollowUps(wrapper, api);
    expect(api.put).toHaveBeenCalledTimes(1);
    wrapper.unmount();
  });

  it('uses the settings save event without a duplicate write and follows App theme', async () => {
    const api = host();
    const config = mount(ConfigPage, { props: { api } });
    await flushPromises();
    expect(config.get('.nodeseek-root').attributes('data-host')).toBe('web');
    expect(config.get('#nodeseek-cookie').attributes('type')).toBe('password');
    expect(config.get('#nodeseek-client-key').attributes('type')).toBe('password');
    await config.get('form').trigger('submit');
    expect(config.emitted('save')?.[0]?.[0]).toMatchObject({ cookie: 'keep-secret' });
    expect(api.put).not.toHaveBeenCalled();
    config.unmount();

    const root = document.documentElement;
    root.dataset.mpShellPlatform = 'ios';
    root.dataset.mpShellTheme = 'dark';
    root.dataset.mpShellViewport = 'mobile-portrait';
    try {
      const page = await mountPage(host());
      expect(page.get('.nodeseek-root').attributes('data-host')).toBe('app');
      expect(page.get('.nodeseek-root').attributes('data-platform')).toBe('ios');
      expect(page.get('.nodeseek-root').attributes('data-theme')).toBe('dark');
      page.unmount();
    } finally {
      delete root.dataset.mpShellPlatform;
      delete root.dataset.mpShellTheme;
      delete root.dataset.mpShellViewport;
      await flushPromises();
    }
  });

  it('shows the close button only when the host provides a close callback', async () => {
    const hidden = mount(Page, { props: { api: host() } });
    await flushPromises();
    expect(hidden.find('[aria-label="关闭"]').exists()).toBe(false);
    hidden.unmount();

    const visible = mount(Page, { props: { api: host(), onClose: () => {} } });
    await flushPromises();
    expect(visible.find('[aria-label="关闭"]').exists()).toBe(true);
    visible.unmount();
  });
});
