import { afterEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import AppPage from '../AppPage.vue';
import Config from '../Config.vue';
import SettingsEditor from '../SettingsEditor.vue';
import { previewConfig, previewPluginId, previewSnapshot } from '../../dev/fixtures';
import type { HostApi, PluginConfig, WorkbenchSnapshot } from '../../types';

function makeApi(initial = previewSnapshot) {
  let snapshot: WorkbenchSnapshot = structuredClone(initial);
  let config: PluginConfig = { ...previewConfig };
  const api: HostApi = {
    get: vi.fn(async (path: string) => {
      if (path.endsWith('/workbench')) return structuredClone(snapshot);
      if (path === `plugin/${previewPluginId}`) return { ...config };
      if (path === `plugin/form/${previewPluginId}`) return { model: { ...config } };
      throw new Error(`unexpected GET ${path}`);
    }),
    post: vi.fn(async (path: string) => {
      if (path.endsWith('/workbench/start'))
        snapshot = { ...snapshot, running: true, state: 'running' };
      if (path.endsWith('/workbench/stop'))
        snapshot = { ...snapshot, running: false, state: 'idle' };
      return { success: true, message: '操作已完成' };
    }),
    put: vi.fn(async (_path: string, next: Record<string, unknown>) => {
      config = { ...next, onlyonce: false, stop_current: false };
      return { success: true, message: '配置已保存' };
    }),
  };
  return { api, getSnapshot: () => snapshot };
}

function selectTab(wrapper: ReturnType<typeof mount>, label: string) {
  const tab = wrapper.findAll('[role="tab"]').find((item) => item.text().includes(label));
  if (!tab) throw new Error(`Missing tab: ${label}`);
  return tab;
}

afterEach(() => vi.restoreAllMocks());

describe('PandaPTWheel frontend', () => {
  it('renders Panda identity and the four workbench pages', async () => {
    window.scrollTo = vi.fn();
    const { api } = makeApi();
    const wrapper = mount(AppPage, { props: { api, pluginId: previewPluginId } });
    await flushPromises();
    expect(wrapper.text()).toContain('PANDA');
    expect(wrapper.text()).not.toContain('HHCLUB');
    expect(wrapper.findAll('[role="tab"]')).toHaveLength(4);
    await selectTab(wrapper, '统计').trigger('click');
    expect(wrapper.text()).toContain('每日净收益');
    await selectTab(wrapper, '抽奖记录').trigger('click');
    expect(wrapper.text()).toContain('站点中奖记录');
    expect(wrapper.text()).toContain('VIP 体验');
    expect(wrapper.text()).not.toContain('uid');
    await selectTab(wrapper, '任务设置').trigger('click');
    expect(wrapper.text()).toContain('站点与凭据');
    expect(wrapper.find('#pandaptwheel-batch').exists()).toBe(true);
    wrapper.unmount();
  });

  it('confirms the known maximum cost before starting and uses explicit actions', async () => {
    window.scrollTo = vi.fn();
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true);
    const { api } = makeApi();
    const wrapper = mount(AppPage, { props: { api, pluginId: previewPluginId } });
    await flushPromises();
    const start = wrapper.findAll('button').find((item) => item.text().includes('立即执行'))!;
    await start.trigger('click');
    await flushPromises();
    expect(confirm).toHaveBeenCalledWith(expect.stringContaining('最高约 2,000,000 魔力'));
    expect(api.post).toHaveBeenCalledWith(`plugin/${previewPluginId}/workbench/start`, {});
    expect(api.post).not.toHaveBeenCalledWith(`plugin/${previewPluginId}/workbench/stop`, {});
    wrapper.unmount();
  });

  it('manual refresh calls the read-only refresh endpoint then rereads the local snapshot', async () => {
    window.scrollTo = vi.fn();
    const { api } = makeApi();
    const wrapper = mount(AppPage, { props: { api, pluginId: previewPluginId } });
    await flushPromises();
    const refresh = wrapper.findAll('button').find((item) => item.text().includes('刷新数据'))!;
    await refresh.trigger('click');
    await flushPromises();
    expect(api.post).toHaveBeenCalledWith(`plugin/${previewPluginId}/workbench/refresh`, {
      page: 1,
      limit: 50,
    });
    expect(api.get).toHaveBeenCalledWith(`plugin/${previewPluginId}/workbench`);
    wrapper.unmount();
  });

  it('syncs the round cap when switching to a bulk draw and offers a one-click fix', async () => {
    const wrapper = mount(SettingsEditor, {
      props: { initialConfig: { ...previewConfig, batch_size: 1, max_count: 1 } },
    });
    await wrapper.get('#pandaptwheel-batch').setValue('10');
    expect((wrapper.get('#pandaptwheel-max-count').element as HTMLInputElement).value).toBe('10');
    expect(wrapper.text()).toContain('已把「每轮最多抽取次数」同步为 10 次');

    await wrapper.get('#pandaptwheel-max-count').setValue('1');
    await wrapper.get('form').trigger('submit');
    expect(wrapper.emitted('save')).toBeUndefined();
    expect(wrapper.text()).toContain('不能小于单次批量');

    await wrapper.get('.batch-conflict button').trigger('click');
    expect((wrapper.get('#pandaptwheel-max-count').element as HTMLInputElement).value).toBe('10');
    await wrapper.get('form').trigger('submit');
    expect((wrapper.emitted('save')?.[0][0] as PluginConfig).max_count).toBe(10);
    wrapper.unmount();
  });

  it('submits only supported config fields and preserves the selected batch count', async () => {
    const wrapper = mount(SettingsEditor, {
      props: { initialConfig: { ...previewConfig, cookie: 'stale=value' } },
    });
    await wrapper.get('#pandaptwheel-batch').setValue('100');
    await wrapper.get('form').trigger('submit');
    const saved = wrapper.emitted('save')?.[0][0] as PluginConfig;
    expect(saved.batch_size).toBe(100);
    expect(saved.cookie_source).toBe('site');
    expect(saved.cookie).toBe('');
    expect(Object.keys(saved).sort()).toEqual(
      [
        'enabled',
        'cron',
        'interval',
        'max_count',
        'reserve_beans',
        'notify',
        'notify_interval',
        'grand_stop',
        'gambler_mode',
        'big_prize_keywords',
        'onlyonce',
        'stop_current',
        'batch_size',
        'cookie_source',
        'cookie',
      ].sort(),
    );
    wrapper.unmount();
  });

  it('switches to manual Cookie, normalizes the header and requires a value', async () => {
    const wrapper = mount(SettingsEditor, { props: { initialConfig: { ...previewConfig } } });
    await wrapper.get('input[aria-label="手动填写 Cookie"]').setValue(true);
    await wrapper.get('#pandaptwheel-cookie').setValue('Cookie: uid=1; pass=abc;\ninvite=2 ');
    await wrapper.get('form').trigger('submit');
    const manual = wrapper.emitted('save')?.[0][0] as PluginConfig;
    expect(manual.cookie_source).toBe('manual');
    expect(manual.cookie).toBe('uid=1; pass=abc; invite=2');
    wrapper.unmount();

    const blank = mount(SettingsEditor, {
      props: { initialConfig: { ...previewConfig, cookie_source: 'manual', cookie: '  ' } },
    });
    await blank.get('form').trigger('submit');
    expect(blank.emitted('save')).toBeUndefined();
    expect(blank.text()).toContain('必须填写有效 Cookie');
    blank.unmount();
  });

  it('omits the cost estimate when the unit cost or round cap is unknown', async () => {
    window.scrollTo = vi.fn();
    vi.spyOn(window, 'confirm').mockReturnValue(false);
    const unknownCost = { ...previewSnapshot, cost_per_draw: null };
    const { api } = makeApi(unknownCost);
    const wrapper = mount(AppPage, { props: { api, pluginId: previewPluginId } });
    await flushPromises();
    await wrapper
      .findAll('button')
      .find((item) => item.text().includes('立即执行'))!
      .trigger('click');
    expect(window.confirm).toHaveBeenCalledWith(expect.stringContaining('无法计算预估消耗'));
    expect(api.post).not.toHaveBeenCalledWith(`plugin/${previewPluginId}/workbench/start`, {});
    wrapper.unmount();
  });

  it('applies green positive and red negative classes in chart and records', async () => {
    window.scrollTo = vi.fn();
    const mixed = structuredClone(previewSnapshot);
    mixed.daily = [
      { date: 'positive', count: 1, cost: 1, earned: 4, pnl: 3 },
      { date: 'negative', count: 1, cost: 4, earned: 1, pnl: -3 },
      { date: 'zero', count: 1, cost: 0, earned: 0, pnl: 0 },
    ];
    const { api } = makeApi(mixed);
    const wrapper = mount(AppPage, { props: { api, pluginId: previewPluginId } });
    await flushPromises();
    await selectTab(wrapper, '统计').trigger('click');
    expect(wrapper.findAll('.bar-group b').map((item) => item.classes())).toEqual([
      ['positive'],
      ['negative'],
      ['neutral'],
    ]);
    wrapper.unmount();
  });

  it('shows archived unknown batches without blocking and can clear them', async () => {
    window.scrollTo = vi.fn();
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true);
    const archived = structuredClone(previewSnapshot);
    archived.unknown_history = [
      {
        time: '2026-12-06T21:17:00+08:00',
        count: 10,
        cost: 20000,
        reason: '运行中结果不明，已归档',
      },
    ];
    const { api } = makeApi(archived);
    const wrapper = mount(AppPage, { props: { api, pluginId: previewPluginId } });
    await flushPromises();
    expect(wrapper.text()).toContain('有 1 笔历史结果未计入统计');
    // 不阻塞：仍可直接执行。
    expect(
      wrapper
        .findAll('button')
        .find((item) => item.text().includes('立即执行'))!
        .attributes('disabled'),
    ).toBeUndefined();
    await wrapper
      .findAll('button')
      .find((item) => item.text().includes('已在站点核对，清除提示'))!
      .trigger('click');
    await flushPromises();
    expect(confirm).toHaveBeenCalled();
    expect(api.post).toHaveBeenCalledWith(`plugin/${previewPluginId}/workbench/resolve`, {
      consumed: false,
    });
    wrapper.unmount();
  });

  it('surfaces an unknown paid outcome and requires an explicit manual resolution', async () => {
    window.scrollTo = vi.fn();
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true);
    const guarded = structuredClone(previewSnapshot);
    guarded.outcome_unknown = { count: 10, cost: 20000, time: '2026-12-05 20:00:00' };
    const { api } = makeApi(guarded);
    const wrapper = mount(AppPage, { props: { api, pluginId: previewPluginId } });
    await flushPromises();
    expect(wrapper.text()).toContain('上一笔付费提交结果待确认');
    expect(wrapper.text()).toContain('20,000');
    await wrapper
      .findAll('button')
      .find((item) => item.text().includes('站点已扣费'))!
      .trigger('click');
    await flushPromises();
    expect(confirm).toHaveBeenCalledWith(expect.stringContaining('只补记消耗'));
    expect(api.post).toHaveBeenCalledWith(`plugin/${previewPluginId}/workbench/resolve`, {
      consumed: true,
    });
    wrapper.unmount();
  });

  it('configuration page uses Panda branding and emits through the host contract', async () => {
    const { api } = makeApi();
    const wrapper = mount(Config, {
      props: { api, pluginId: previewPluginId, initialConfig: previewConfig },
    });
    expect(wrapper.text()).toContain('PANDA 抽奖设置');
    await wrapper.get('#pandaptwheel-batch').setValue('50');
    await wrapper.get('form').trigger('submit');
    const config = wrapper.emitted('save')?.[0][0] as PluginConfig;
    expect(config.batch_size).toBe(50);
    expect(api.put).not.toHaveBeenCalled();
    wrapper.unmount();
  });
});
