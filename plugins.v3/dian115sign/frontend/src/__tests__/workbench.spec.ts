import { afterEach, describe, expect, it, vi } from 'vitest';
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils';
import AppPage from '../components/AppPage.vue';
import Config from '../components/Config.vue';
import Page from '../components/Page.vue';
import { DEFAULT_CONFIG } from '../api';
import { previewWorkbench } from '../dev/fixtures';
import type { HostApi, PluginConfig } from '../types';

enableAutoUnmount(afterEach);
afterEach(() => {
  vi.useRealTimers();
  delete document.documentElement.dataset.mpShellPlatform;
  delete document.documentElement.dataset.mpShellTheme;
  delete document.documentElement.dataset.mpShellViewport;
});
// jsdom 没有滚动实现；「去配置」会调用它，断言目标即可。
Element.prototype.scrollIntoView = vi.fn();

function makeHost(options: { configured?: boolean; enabled?: boolean; failConfig?: boolean } = {}) {
  const rawWorkbench = structuredClone(previewWorkbench) as unknown as Record<string, unknown>;
  rawWorkbench.enabled = options.enabled ?? true;
  rawWorkbench.configured = options.configured ?? true;
  let config: PluginConfig = {
    ...DEFAULT_CONFIG,
    retry: 2,
    retry_interval: 10,
    internal_state: { version: 2 },
    token: 'stored-token',
  };
  const snapshot = rawWorkbench;
  const api: HostApi = {
    get: vi.fn(async (path: string) => {
      if (path.endsWith('/workbench')) return { success: true, data: structuredClone(snapshot) };
      if (options.failConfig) throw new Error('配置读取失败');
      if (path.startsWith('plugin/form/'))
        return {
          success: true,
          data: {
            model: structuredClone(config),
            default_config: { ...DEFAULT_CONFIG, unknown_default: 'retained' },
          },
        };
      return { success: true, data: structuredClone(config) };
    }),
    put: vi.fn(async (_path: string, next: Record<string, unknown>) => {
      config = { ...next, onlyonce: false };
      return { success: true, message: '已保存' };
    }),
    post: vi.fn(async () => ({ success: true, data: { code: 0, msg: '已签到', data: {} } })),
  };
  return {
    api,
    getConfig: () => config,
    addUnknown: () => {
      config.new_internal = 'added-while-editing';
      config.internal_state = { version: 3 };
      config.token = 'background-refreshed-token';
    },
  };
}
function setup(options: Parameters<typeof makeHost>[0] = {}) {
  const host = makeHost(options);
  const wrapper = mount(AppPage, {
    props: { api: host.api, pluginId: 'Dian115Sign.test', followUpIntervalMs: 0 },
  });
  return { ...host, wrapper };
}
async function tab(wrapper: ReturnType<typeof mount>, label: string) {
  const target = wrapper.findAll('[role="tab"]').find((item) => item.text().includes(label));
  if (!target) throw new Error(`Missing tab ${label}`);
  await target.trigger('click');
}
function activeTab(wrapper: ReturnType<typeof mount>): string {
  return wrapper
    .findAll('[role="tab"]')
    .find((item) => item.attributes('aria-selected') === 'true')!
    .text();
}

describe('signin workbench (two pages)', () => {
  it('has exactly two tabs and reads only local cache without any write', async () => {
    vi.useFakeTimers();
    const { wrapper, api } = setup();
    await flushPromises();
    expect(wrapper.findAll('[role="tab"]').map((item) => item.text())).toEqual(['状态', '设置']);
    expect(
      vi
        .mocked(api.get!)
        .mock.calls.map(([path]) => path)
        .sort(),
    ).toEqual(
      [
        'plugin/Dian115Sign.test',
        'plugin/Dian115Sign.test/workbench',
        'plugin/form/Dian115Sign.test',
      ].sort(),
    );
    await tab(wrapper, '设置');
    expect(activeTab(wrapper)).toBe('设置');
    await tab(wrapper, '状态');
    expect(activeTab(wrapper)).toBe('状态');
    expect(wrapper.find('[data-action="signin"]').exists()).toBe(false);
    expect(api.post).not.toHaveBeenCalled();
    expect(api.put).not.toHaveBeenCalled();
    expect(wrapper.get('.dian115sign-root').attributes('data-theme')).toBe('dark');
    await wrapper.get('[aria-label="切换浅色主题"]').trigger('click');
    expect(wrapper.get('.dian115sign-root').attributes('data-theme')).toBe('light');
    await vi.advanceTimersByTimeAsync(300_000);
    expect(api.get).toHaveBeenCalledTimes(3);
  });
  it('shows the site card summary, retry policy and record table', async () => {
    const { wrapper } = setup();
    await flushPromises();
    const card = wrapper.get('.forum-card');
    expect(card.text()).toContain('癫影');
    expect(card.text()).toContain('m.dian115.com');
    expect(card.text()).toContain('账号就绪');
    expect(card.text()).toContain('2 次 · 间隔 10 分钟');
    expect(wrapper.get('.summary-line').text()).toContain('今日已签到 1 / 1');
    expect(wrapper.get('.summary-line').text()).toContain('账号就绪 1 / 1');
    expect(wrapper.findAll('tbody tr')).toHaveLength(3);
    expect(wrapper.get('tbody').text()).toContain('签到失败');
  });
  it('filters records by status and pages ten at a time', async () => {
    const { wrapper } = setup();
    await flushPromises();
    await wrapper.get('[aria-label="按状态筛选"]').setValue('failed');
    expect(wrapper.findAll('tbody tr')).toHaveLength(1);
    expect(wrapper.get('tbody').text()).toContain('签到失败');
    await wrapper.get('[aria-label="按状态筛选"]').setValue('all');
    const host = makeHost();
    const many = structuredClone(previewWorkbench) as unknown as Record<string, unknown>;
    many.records = Array.from({ length: 13 }, (_, index) => ({
      date: `2026-12-${String(index + 1).padStart(2, '0')}`,
      time: '09:30:00',
      mode: 'normal',
      success: true,
      already: false,
      award: 1,
      balance: 100,
      streak: index,
    }));
    vi.mocked(host.api.get!).mockImplementation(async (path: string) => {
      if (path.endsWith('/workbench')) return { success: true, data: structuredClone(many) };
      if (path.startsWith('plugin/form/'))
        return { success: true, data: { model: { ...DEFAULT_CONFIG } } };
      return { success: true, data: { ...DEFAULT_CONFIG } };
    });
    const wrapper2 = mount(AppPage, { props: { api: host.api, pluginId: 'test' } });
    await flushPromises();
    expect(wrapper2.findAll('tbody tr')).toHaveLength(10);
    await wrapper2.get('.records-more button').trigger('click');
    expect(wrapper2.findAll('tbody tr')).toHaveLength(13);
  });
  it('expands and collapses the recent site records in place', async () => {
    const { wrapper } = setup();
    await flushPromises();
    expect(wrapper.find('.recent-panel').exists()).toBe(false);
    const button = wrapper.get('.forum-card-actions button');
    expect(button.attributes('aria-expanded')).toBe('false');
    await button.trigger('click');
    expect(wrapper.get('.recent-panel').text()).toContain('近期站点记录');
    expect(wrapper.get('.recent-panel').text()).toContain('普通签');
    await button.trigger('click');
    expect(wrapper.find('.recent-panel').exists()).toBe(false);
  });
  it('routes the disabled switch and unconfigured credentials into the right settings card', async () => {
    const disabled = setup({ enabled: false });
    await flushPromises();
    const open = disabled.wrapper
      .findAll('.summary-chip')
      .find((item) => item.text().includes('去开启'))!;
    await open.trigger('click');
    expect(activeTab(disabled.wrapper)).toBe('设置');
    disabled.wrapper.unmount();

    const unconfigured = setup({ configured: false });
    await flushPromises();
    expect(unconfigured.wrapper.get('.forum-card').text()).toContain('未配置凭证');
    const configure = unconfigured.wrapper
      .findAll('.forum-card-actions button')
      .find((item) => item.text() === '去配置')!;
    vi.mocked(Element.prototype.scrollIntoView).mockClear();
    await configure.trigger('click');
    expect(activeTab(unconfigured.wrapper)).toBe('设置');
    expect(Element.prototype.scrollIntoView).toHaveBeenCalledWith({ block: 'start' });
    expect((Element.prototype.scrollIntoView as ReturnType<typeof vi.fn>).mock.instances[0]).toBe(
      unconfigured.wrapper.get('.settings-card.forum-dian').element,
    );
  });
  it('keeps unsaved edits when switching between the two pages', async () => {
    const { wrapper } = setup();
    await flushPromises();
    await tab(wrapper, '设置');
    await wrapper.get('#dian-cron').setValue('5 8 * * *');
    await tab(wrapper, '状态');
    await tab(wrapper, '设置');
    expect((wrapper.get('#dian-cron').element as HTMLInputElement).value).toBe('5 8 * * *');
  });
  it('locks saving when the config could not be read', async () => {
    const { wrapper, api } = setup({ failConfig: true });
    await flushPromises();
    await tab(wrapper, '设置');
    expect(wrapper.text()).toContain('配置读取失败');
    expect(wrapper.find('fieldset').exists()).toBe(false);
    expect(api.put).not.toHaveBeenCalled();
  });
  it('saves only user edits on top of the latest config and keeps unknown fields', async () => {
    const { wrapper, api, getConfig, addUnknown } = setup();
    await flushPromises();
    await tab(wrapper, '设置');
    expect(wrapper.findAll('input[name]')).toHaveLength(13);
    await wrapper.get('#dian-retry').setValue(0);
    await wrapper.get('#dian-retry-interval').setValue(15);
    addUnknown();
    await wrapper.get('form').trigger('submit');
    await flushPromises();
    expect(api.put).toHaveBeenCalledTimes(1);
    const saved = vi.mocked(api.put!).mock.calls[0][1];
    expect(saved).toMatchObject({
      retry: 0,
      retry_interval: 15,
      notify: true,
      use_system_proxy: true,
      internal_state: { version: 3 },
      unknown_default: 'retained',
      new_internal: 'added-while-editing',
      token: 'background-refreshed-token',
    });
    expect(getConfig().retry).toBe(0);
    expect(wrapper.text()).toContain('配置已保存并重新读取');
    expect(activeTab(wrapper)).toBe('设置');
    expect(api.post).not.toHaveBeenCalled();
  });
  it('validates retry count, interval and cron before writing', async () => {
    const { wrapper, api } = setup();
    await flushPromises();
    await tab(wrapper, '设置');
    await wrapper.get('#dian-retry').setValue(-1);
    await wrapper.get('form').trigger('submit');
    expect(wrapper.text()).toContain('0 到 5');
    expect(api.put).not.toHaveBeenCalled();
    await wrapper.get('#dian-retry').setValue(0);
    await wrapper.get('#dian-retry-interval').setValue(0);
    await wrapper.get('form').trigger('submit');
    expect(wrapper.text()).toContain('1 到 240');
    expect(api.put).not.toHaveBeenCalled();
    await wrapper.get('#dian-retry-interval').setValue(10);
    await wrapper.get('#dian-cron').setValue('invalid');
    await wrapper.get('form').trigger('submit');
    expect(wrapper.text()).toContain('5 段');
    expect(api.put).not.toHaveBeenCalled();
  });
  it('returns to the status page with a notice after a one-time sign-in save', async () => {
    vi.useFakeTimers();
    const { wrapper, api } = setup();
    await flushPromises();
    await tab(wrapper, '设置');
    await wrapper.get('[name="onlyonce"]').setValue(true);
    await wrapper.get('form').trigger('submit');
    expect(api.put).not.toHaveBeenCalled();
    expect(wrapper.get('[role="alertdialog"]').text()).toContain('立即执行一次');
    await wrapper.get('[data-action="confirm"]').trigger('click');
    await flushPromises();
    expect(api.put).toHaveBeenCalledTimes(1);
    expect(activeTab(wrapper)).toBe('状态');
    expect(wrapper.get('.notice-banner').text()).toContain('立即签到一次');
    // 一次性任务后按 3 次静默读取收尾；running 为 false 时到此为止。
    for (let round = 0; round < 8; round += 1) {
      await vi.advanceTimersByTimeAsync(10);
      await flushPromises();
    }
    expect(wrapper.find('.notice-banner').exists()).toBe(false);
    expect(api.post).not.toHaveBeenCalled();
  });
  it('marks a web host and follows the App shell theme', async () => {
    const web = setup();
    await flushPromises();
    expect(web.wrapper.get('.dian115sign-root').attributes('data-host')).toBe('web');
    web.wrapper.unmount();

    document.documentElement.dataset.mpShellPlatform = 'ios';
    document.documentElement.dataset.mpShellTheme = 'light';
    document.documentElement.dataset.mpShellViewport = 'mobile-portrait';
    const app = setup();
    await flushPromises();
    await flushPromises();
    const root = app.wrapper.get('.dian115sign-root');
    expect(root.attributes('data-host')).toBe('app');
    expect(root.attributes('data-platform')).toBe('ios');
    expect(root.attributes('data-theme')).toBe('light');
  });
  it('shows the close button only when the host passes onClose', async () => {
    const { api } = makeHost();
    const bare = mount(Page, { props: { api, pluginId: 'test' } });
    await flushPromises();
    expect(bare.find('[aria-label="关闭"]').exists()).toBe(false);
    const close = vi.fn();
    const wrapper = mount(Page, { props: { api, pluginId: 'test' }, attrs: { onClose: close } });
    await flushPromises();
    await wrapper.get('[aria-label="关闭"]').trigger('click');
    expect(close).toHaveBeenCalledTimes(1);
  });
  it('emits the full config from the host config page without writing twice', async () => {
    const { api } = makeHost();
    const wrapper = mount(Config, { props: { api, pluginId: 'test' } });
    await flushPromises();
    await wrapper.get('#dian-retry').setValue(0);
    await wrapper.get('#dian-retry-interval').setValue(20);
    await wrapper.get('form').trigger('submit');
    await flushPromises();
    const event = wrapper.emitted('save')!;
    expect(event).toHaveLength(1);
    expect(event[0][0]).toMatchObject({
      retry: 0,
      retry_interval: 20,
      internal_state: { version: 2 },
      unknown_default: 'retained',
      onlyonce: false,
    });
    expect(api.put).not.toHaveBeenCalled();
    expect(api.post).not.toHaveBeenCalled();
  });
});
