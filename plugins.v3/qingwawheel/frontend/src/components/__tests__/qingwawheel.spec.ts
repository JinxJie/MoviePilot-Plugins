import { afterEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import AppPage from '../AppPage.vue';
import Config from '../Config.vue';
import Page from '../Page.vue';
import SettingsEditor from '../SettingsEditor.vue';
import { previewConfig, previewPluginId, previewSnapshot } from '../../dev/fixtures';
import { DEFAULT_CONFIG } from '../../lib/api';
import type { HostApi, PluginConfig, WorkbenchSnapshot } from '../../types';

function makeApi(initial = previewSnapshot, configOverrides: Partial<PluginConfig> = {}) {
  let snapshot: WorkbenchSnapshot = structuredClone(initial);
  let config: PluginConfig = { ...previewConfig, ...configOverrides };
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
      config = { ...next, onlyonce: false, stop_current: false, confirm_unknown_mail: false };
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

afterEach(() => {
  vi.restoreAllMocks();
  for (const key of Object.keys(document.documentElement.dataset)) {
    if (key.startsWith('mpShell')) delete document.documentElement.dataset[key];
  }
});

describe('QingWaWheel frontend', () => {
  it('renders QingWa identity and the four workbench pages', async () => {
    window.scrollTo = vi.fn();
    const { api } = makeApi();
    const wrapper = mount(AppPage, { props: { api, pluginId: previewPluginId } });
    await flushPromises();
    expect(wrapper.text()).toContain('青蛙');
    expect(wrapper.text()).toContain('蝌蚪');
    expect(wrapper.text()).not.toMatch(/PANDA|HHCLUB/);
    expect(api.post).not.toHaveBeenCalled();
    expect(wrapper.findAll('[role="tab"]')).toHaveLength(4);
    await selectTab(wrapper, '统计').trigger('click');
    expect(wrapper.text()).toContain('每日净收益');
    await selectTab(wrapper, '抽奖记录').trigger('click');
    expect(wrapper.text()).toContain('站点中奖记录');
    expect(wrapper.text()).toContain('VIP 体验');
    expect(wrapper.text()).not.toContain('uid');
    await selectTab(wrapper, '任务设置').trigger('click');
    expect(wrapper.text()).toContain('站点与凭据');
    expect(wrapper.find('#qingwawheel-batch').exists()).toBe(true);
    wrapper.unmount();
  });

  it('confirms the known maximum cost before starting and uses explicit actions', async () => {
    window.scrollTo = vi.fn();
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true);
    const { api } = makeApi({ ...previewSnapshot, cost_per_draw: 3000 });
    const wrapper = mount(AppPage, { props: { api, pluginId: previewPluginId } });
    await flushPromises();
    const start = wrapper.findAll('button').find((item) => item.text().includes('立即执行'))!;
    await start.trigger('click');
    await flushPromises();
    expect(confirm).toHaveBeenCalledWith(expect.stringContaining('最高约 3,000 蝌蚪'));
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

  it('submits only supported config fields and preserves the selected batch count', async () => {
    const wrapper = mount(SettingsEditor, {
      props: {
        initialConfig: { ...previewConfig, cookie: 'stale=value', unsupported_mail_action: true },
      },
    });
    await wrapper.get('#qingwawheel-batch').setValue('10');
    await wrapper.get('#qingwawheel-max-count').setValue('10');
    await wrapper.get('form').trigger('submit');
    const saved = wrapper.emitted('save')?.[0][0] as PluginConfig;
    expect(saved.batch_size).toBe(10);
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
        'clean_mail',
        'confirm_unknown_mail',
      ].sort(),
    );
    wrapper.unmount();
  });

  it('syncs the round limit to the selected batch so 5/10 batches actually run', async () => {
    const wrapper = mount(SettingsEditor, { props: { initialConfig: { ...previewConfig } } });
    await wrapper.get('#qingwawheel-batch').setValue('10');
    expect((wrapper.get('#qingwawheel-max-count').element as HTMLInputElement).value).toBe('10');
    expect(wrapper.text()).toContain('已将每轮上限同步为 10 抽');
    await wrapper.get('#qingwawheel-batch').setValue('5');
    expect((wrapper.get('#qingwawheel-max-count').element as HTMLInputElement).value).toBe('5');
    await wrapper.get('form').trigger('submit');
    const saved = wrapper.emitted('save')?.[0][0] as PluginConfig;
    expect(saved.batch_size).toBe(5);
    expect(saved.max_count).toBe(5);
    wrapper.unmount();
  });

  it('offers a one-click fix for a legacy config whose batch exceeds the limit', async () => {
    const wrapper = mount(SettingsEditor, {
      props: { initialConfig: { ...previewConfig, batch_size: 10, max_count: 1 } },
    });
    expect(wrapper.text()).toContain('启动会被拒绝');
    await wrapper.get('form').trigger('submit');
    expect(wrapper.emitted('save')).toBeUndefined();
    const fix = wrapper.findAll('button').find((item) => item.text().includes('将上限改为 10 抽'))!;
    await fix.trigger('click');
    await wrapper.get('form').trigger('submit');
    const saved = wrapper.emitted('save')?.[0][0] as PluginConfig;
    expect(saved.batch_size).toBe(10);
    expect(saved.max_count).toBe(10);
    wrapper.unmount();
  });

  it('explains the batch conflict before starting and opens the settings tab', async () => {
    window.scrollTo = vi.fn();
    const alert = vi.spyOn(window, 'alert').mockImplementation(() => {});
    const { api } = makeApi(previewSnapshot, { batch_size: 10, max_count: 1 });
    const wrapper = mount(AppPage, { props: { api, pluginId: previewPluginId } });
    await flushPromises();
    await wrapper
      .findAll('button')
      .find((item) => item.text().includes('立即执行'))!
      .trigger('click');
    await flushPromises();
    expect(alert).toHaveBeenCalledWith(expect.stringContaining('小于所选 10 连抽'));
    expect(api.post).not.toHaveBeenCalledWith(`plugin/${previewPluginId}/workbench/start`, {});
    expect(
      wrapper
        .findAll('[role="tab"]')
        .find((item) => item.text().includes('任务设置'))!
        .attributes('aria-selected'),
    ).toBe('true');
    wrapper.unmount();
  });

  it('defaults both mail switches off and explains their scope in the existing strategy group', async () => {
    expect(DEFAULT_CONFIG).toMatchObject({ clean_mail: false, confirm_unknown_mail: false });
    const wrapper = mount(SettingsEditor);
    const strategy = wrapper.get('#settings-lottery');
    for (const name of ['clean-mail', 'confirm-unknown-mail']) {
      const id = `qingwawheel-${name}`;
      const input = strategy.get<HTMLInputElement>(`#${id}`);
      expect(input.element.checked).toBe(false);
      expect(input.attributes('role')).toBe('switch');
      expect(strategy.get(`label[for="${id}"]`).find('input').attributes('id')).toBe(id);
      expect(strategy.get(`#${id}-help`).text()).toContain('默认关闭');
    }
    expect(strategy.get('#qingwawheel-clean-mail-help').text()).toContain(
      '「幸运大转盘 中奖通知」',
    );
    expect(strategy.text()).toContain('不删除其他信件');
    expect(strategy.text()).toContain('当前待确认或历史未知结果未经核对时保留');
    expect(strategy.text()).toContain('配置重载或服务关闭不清信');
    expect(strategy.text()).toContain('已在站点核对所有未知抽奖结果');
    expect(strategy.text()).toContain('不补记抽奖或收益统计');
    expect(wrapper.findAll('.settings-toc > a')).toHaveLength(3);
    await wrapper.get('form').trigger('submit');
    expect(wrapper.emitted('save')?.[0][0]).toMatchObject({
      clean_mail: false,
      confirm_unknown_mail: false,
    });
    wrapper.unmount();
  });

  it.each([
    [true, false],
    [false, true],
    [true, true],
  ])('submits independent mail switches clean=%s confirm=%s', async (clean, confirm) => {
    const wrapper = mount(SettingsEditor);
    await wrapper.get('#qingwawheel-clean-mail').setValue(clean);
    await wrapper.get('#qingwawheel-confirm-unknown-mail').setValue(confirm);
    expect(wrapper.emitted('save')).toBeUndefined();
    await wrapper.get('form').trigger('submit');
    expect(wrapper.emitted('save')?.[0][0]).toMatchObject({
      clean_mail: clean,
      confirm_unknown_mail: confirm,
    });
    wrapper.unmount();
  });

  it('keeps persisted clean_mail while editing other fields and can persist it off', async () => {
    window.scrollTo = vi.fn();
    const { api } = makeApi(previewSnapshot, { clean_mail: true });
    const wrapper = mount(AppPage, { props: { api, pluginId: previewPluginId } });
    await flushPromises();
    await selectTab(wrapper, '任务设置').trigger('click');
    expect(wrapper.get<HTMLInputElement>('#qingwawheel-clean-mail').element.checked).toBe(true);
    await wrapper.get('#qingwawheel-interval').setValue('9');
    await wrapper.get('input[aria-label="手动填写 Cookie"]').setValue(true);
    await wrapper.get('#qingwawheel-cookie').setValue('uid=offline');
    await wrapper.get('input[aria-label="手动填写 Cookie"]').setValue(false);
    await wrapper.get('form').trigger('submit');
    await flushPromises();
    expect(api.put).toHaveBeenLastCalledWith(
      `plugin/${previewPluginId}`,
      expect.objectContaining({ interval: 9, cookie_source: 'site', clean_mail: true }),
    );
    expect(wrapper.get<HTMLInputElement>('#qingwawheel-clean-mail').element.checked).toBe(true);
    await wrapper.get('#qingwawheel-clean-mail').setValue(false);
    await wrapper.get('form').trigger('submit');
    await flushPromises();
    expect(api.put).toHaveBeenLastCalledWith(
      `plugin/${previewPluginId}`,
      expect.objectContaining({ clean_mail: false, confirm_unknown_mail: false }),
    );
    await wrapper
      .findAll('button')
      .find((button) => button.text() === '重新读取')!
      .trigger('click');
    await flushPromises();
    expect(wrapper.get<HTMLInputElement>('#qingwawheel-clean-mail').element.checked).toBe(false);
    expect(api.put).toHaveBeenCalledTimes(2);
    expect(api.post).not.toHaveBeenCalled();
    wrapper.unmount();
  });

  it('saves mail settings through the existing API and resets confirmation from backend reload', async () => {
    window.scrollTo = vi.fn();
    const { api } = makeApi();
    const wrapper = mount(AppPage, { props: { api, pluginId: previewPluginId } });
    await flushPromises();
    await selectTab(wrapper, '任务设置').trigger('click');
    await wrapper.get('#qingwawheel-clean-mail').setValue(true);
    await wrapper.get('#qingwawheel-confirm-unknown-mail').setValue(true);
    expect(api.put).not.toHaveBeenCalled();
    await wrapper.get('form').trigger('submit');
    await flushPromises();
    expect(api.put).toHaveBeenLastCalledWith(
      `plugin/${previewPluginId}`,
      expect.objectContaining({ clean_mail: true, confirm_unknown_mail: true }),
    );
    expect(api.get).toHaveBeenCalledWith(`plugin/${previewPluginId}`);
    expect(wrapper.get<HTMLInputElement>('#qingwawheel-clean-mail').element.checked).toBe(true);
    expect(wrapper.get<HTMLInputElement>('#qingwawheel-confirm-unknown-mail').element.checked).toBe(
      false,
    );
    await wrapper.get('form').trigger('submit');
    await flushPromises();
    expect(api.put).toHaveBeenLastCalledWith(
      `plugin/${previewPluginId}`,
      expect.objectContaining({ clean_mail: true, confirm_unknown_mail: false }),
    );
    expect(api.put).toHaveBeenCalledTimes(2);
    expect(api.post).not.toHaveBeenCalled();
    wrapper.unmount();
  });

  it('switches to manual Cookie, normalizes the header and requires a value', async () => {
    const wrapper = mount(SettingsEditor, { props: { initialConfig: { ...previewConfig } } });
    await wrapper.get('input[aria-label="手动填写 Cookie"]').setValue(true);
    await wrapper.get('#qingwawheel-cookie').setValue('Cookie: uid=1; pass=abc;\ninvite=2 ');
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
    expect(wrapper.findAll('.bar-group i').map((item) => item.classes())).toEqual([
      ['bar-positive'],
      ['bar-negative'],
      ['bar-neutral'],
    ]);
    expect(wrapper.get('.chart-total').classes()).toContain('neutral');
    expect(wrapper.get('.chart-card .badge').classes()).toContain('badge-muted');
    await selectTab(wrapper, '抽奖记录').trigger('click');
    expect(
      wrapper
        .findAll('.records-card > .table-scroll tbody tr td:nth-child(5)')
        .map((item) => item.classes()),
    ).toEqual([['positive'], ['negative'], ['neutral']]);
    expect(
      wrapper
        .findAll('.records-card > .table-scroll tbody tr td:nth-child(4)')
        .map((item) => item.classes()),
    ).toEqual([['positive'], ['neutral'], ['positive']]);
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
    expect(
      wrapper
        .findAll('button')
        .find((item) => item.text().includes('立即执行'))!
        .attributes('disabled'),
    ).toBeDefined();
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

  it('shows archived unknown history and clears it only after confirmation', async () => {
    window.scrollTo = vi.fn();
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true);
    const archived = structuredClone(previewSnapshot);
    archived.unknown_history = [{ count: 10, cost: 20000, time: '2026-12-05 20:00:00' }];
    const { api } = makeApi(archived);
    const wrapper = mount(AppPage, { props: { api, pluginId: previewPluginId } });
    await flushPromises();
    expect(wrapper.text()).toContain('有 1 笔历史结果未计入统计');
    expect(wrapper.text()).toContain('20,000');
    await wrapper
      .findAll('button')
      .find((item) => item.text().includes('已在站点核对，清除提示'))!
      .trigger('click');
    await flushPromises();
    expect(confirm).toHaveBeenCalledWith(expect.stringContaining('只清除提示'));
    expect(api.post).toHaveBeenCalledWith(`plugin/${previewPluginId}/workbench/resolve`, {
      consumed: false,
    });
    wrapper.unmount();
  });

  it('configuration page uses QingWa branding and emits through the host contract', async () => {
    const { api } = makeApi();
    const wrapper = mount(Config, {
      props: { api, pluginId: previewPluginId, initialConfig: previewConfig },
    });
    expect(wrapper.text()).toContain('青蛙抽奖设置');
    await wrapper.get('#qingwawheel-batch').setValue('5');
    await wrapper.get('#qingwawheel-max-count').setValue('5');
    await wrapper.get('#qingwawheel-clean-mail').setValue(true);
    await wrapper.get('#qingwawheel-confirm-unknown-mail').setValue(true);
    await wrapper.get('form').trigger('submit');
    const config = wrapper.emitted('save')?.[0][0] as PluginConfig;
    expect(config).toMatchObject({ batch_size: 5, clean_mail: true, confirm_unknown_mail: true });
    expect(api.put).not.toHaveBeenCalled();
    wrapper.unmount();
  });

  it.each([1, 5, 10])(
    'accepts supported batch %i and preserves an explicit zero reserve',
    async (batch) => {
      const wrapper = mount(SettingsEditor, {
        props: {
          initialConfig: {
            ...previewConfig,
            batch_size: batch,
            max_count: Math.max(1, batch),
            reserve_beans: 0,
          },
        },
      });
      expect(
        wrapper.findAll('#qingwawheel-batch option').map((option) => option.attributes('value')),
      ).toEqual(['1', '5', '10']);
      await wrapper.get('form').trigger('submit');
      expect(wrapper.emitted('save')?.[0][0]).toMatchObject({
        batch_size: batch,
        reserve_beans: 0,
      });
      wrapper.unmount();
    },
  );

  it.each([0, 20, 50, 100])(
    'rejects unsupported batch %i without sending a save',
    async (batch) => {
      const wrapper = mount(SettingsEditor, {
        props: { initialConfig: { ...previewConfig, batch_size: batch } },
      });
      await wrapper.get('form').trigger('submit');
      expect(wrapper.emitted('save')).toBeUndefined();
      expect(wrapper.text()).toContain('请选择有效的单次抽奖批量');
      wrapper.unmount();
    },
  );

  it('keeps local and cached site records visible when site history returns HTTP 500', async () => {
    window.scrollTo = vi.fn();
    const snapshot = structuredClone(previewSnapshot);
    snapshot.site_records.records = [
      { created_at: '2026-12-01', result: '上次同步徽章', cost_bonus: 2500 },
    ];
    const { api } = makeApi(snapshot);
    const wrapper = mount(AppPage, { props: { api, pluginId: previewPluginId } });
    await flushPromises();
    await selectTab(wrapper, '抽奖记录').trigger('click');
    expect(wrapper.get('.site-record-error').text()).toContain('HTTP 500');
    expect(wrapper.get('.site-record-error').text()).toContain('本地抽奖账本仍保留');
    expect(wrapper.findAll('.records-card > .table-scroll tbody tr')).toHaveLength(3);
    expect(wrapper.text()).toContain('上次同步徽章');
    await wrapper
      .findAll('button')
      .find((button) => button.text().includes('刷新站点记录'))!
      .trigger('click');
    await flushPromises();
    expect(wrapper.findAll('.records-card > .table-scroll tbody tr')).toHaveLength(3);
    expect(api.post).toHaveBeenCalledWith(`plugin/${previewPluginId}/workbench/refresh`, {
      page: 1,
      limit: 50,
    });
    wrapper.unmount();
  });

  it('shows confirmed earnings without valuing unconverted VIP or badge prizes', async () => {
    const snapshot = structuredClone(previewSnapshot);
    snapshot.today = { rounds: 1, count: 1, cost: 2500, earned: 0, pnl: -2500, wins: 2 };
    snapshot.prizes = [
      { name: 'VIP 待确认', type: 'vip', count: 1, total: 1, value: 250000 },
      { name: '徽章待确认', type: 'badge', count: 1, total: 1, value: 100000 },
    ];
    const { api } = makeApi(snapshot);
    const wrapper = mount(AppPage, { props: { api, pluginId: previewPluginId } });
    await flushPromises();
    expect(wrapper.get('.stats-grid .stat-value.negative').text()).toContain('-2,500');
    expect(wrapper.text()).toContain('获得 0');
    expect(wrapper.text()).toContain('枚');
    expect(wrapper.text()).not.toContain('+350,000');
    wrapper.unmount();
  });

  it('follows App host themes for both surfaces and scrolls the App root on tab changes', async () => {
    document.documentElement.dataset.mpShellPlatform = 'ios';
    document.documentElement.dataset.mpShellTheme = 'dark';
    await flushPromises();
    window.scrollTo = vi.fn();
    const { api } = makeApi();
    const wrapper = mount(AppPage, { props: { api, pluginId: previewPluginId } });
    const config = mount(Config, { props: { initialConfig: previewConfig } });
    await flushPromises();
    expect(wrapper.attributes('data-host')).toBe('app');
    expect(config.attributes('data-host')).toBe('app');
    expect(wrapper.attributes('data-theme')).toBe('dark');
    expect(config.attributes('data-theme')).toBe('dark');
    const scroll = vi.fn();
    Object.defineProperty(wrapper.element, 'scrollTo', { value: scroll, configurable: true });
    await selectTab(wrapper, '统计').trigger('click');
    expect(scroll).toHaveBeenCalledWith({ top: 0, behavior: 'smooth' });
    expect(window.scrollTo).not.toHaveBeenCalled();
    document.documentElement.dataset.mpShellTheme = 'light';
    await flushPromises();
    expect(wrapper.attributes('data-theme')).toBe('light');
    expect(config.attributes('data-theme')).toBe('light');
    wrapper.unmount();
    config.unmount();
  });

  it('only forwards Page close when the host provided a close callback', async () => {
    const { api } = makeApi();
    const wrapper = mount(Page, { props: { api, pluginId: previewPluginId } });
    await flushPromises();
    expect(wrapper.find('button[aria-label="关闭"]').exists()).toBe(false);
    wrapper.unmount();
    const onClose = vi.fn();
    const closable = mount(Page, { props: { api, pluginId: previewPluginId, onClose } });
    await flushPromises();
    await closable.get('button[aria-label="关闭"]').trigger('click');
    expect(onClose).toHaveBeenCalledOnce();
    closable.unmount();
  });
});
