import { afterEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import AppPage from '../AppPage.vue';
import Config from '../Config.vue';
import SettingsEditor from '../SettingsEditor.vue';
import { previewConfig, previewPluginId, previewSnapshot } from '../../dev/fixtures';
import type {
  DailySummary,
  HostApi,
  PluginConfig,
  RoundRecord,
  WorkbenchSnapshot,
} from '../../types';

function makeApi() {
  let currentConfig: PluginConfig = { ...previewConfig };
  let currentSnapshot: WorkbenchSnapshot = structuredClone(previewSnapshot);
  const getWorkbench = vi.fn(async () => structuredClone(currentSnapshot));
  const api: HostApi = {
    get: vi.fn(async (path: string) => {
      if (path.endsWith('/workbench')) return getWorkbench();
      if (path === `plugin/${previewPluginId}`) return { ...currentConfig };
      if (path === `plugin/form/${previewPluginId}`)
        return { model: { ...currentConfig }, default_config: { ...previewConfig } };
      throw new Error(`unexpected GET ${path}`);
    }),
    post: vi.fn(async (path: string) => {
      if (path.endsWith('/start'))
        currentSnapshot = { ...currentSnapshot, state: 'running', running: true };
      if (path.endsWith('/stop'))
        currentSnapshot = { ...currentSnapshot, state: 'idle', running: false };
      return { success: true, message: '动作已接受' };
    }),
    put: vi.fn(async (_path: string, next: Record<string, unknown>) => {
      currentConfig = {
        ...next,
        cron: String(next.cron || '5 0 * * *'),
        onlyonce: false,
        stop_current: false,
      };
      return { success: true, message: '配置已保存' };
    }),
  };
  return {
    api,
    getWorkbench,
    getConfig: () => currentConfig,
    setConfig: (value: PluginConfig) => {
      currentConfig = value;
    },
    setSnapshot: (value: WorkbenchSnapshot) => {
      currentSnapshot = value;
    },
  };
}

function selectView(wrapper: ReturnType<typeof mount>, label: string) {
  const tab = wrapper.findAll('[role="tab"]').find((item) => item.text().includes(label));
  if (!tab) throw new Error(`Missing tab: ${label}`);
  return tab;
}

function beforeMount(): void {
  window.scrollTo = vi.fn();
}

afterEach(() => {
  vi.useRealTimers();
});

describe('HHLottery federation frontend', () => {
  it('keeps preview fixture profit values consistent', () => {
    expect(previewSnapshot.retained.earned - previewSnapshot.retained.cost).toBe(
      previewSnapshot.retained.pnl,
    );
    expect(previewSnapshot.daily.reduce((total, entry) => total + entry.pnl, 0)).toBe(
      previewSnapshot.retained.pnl,
    );
    for (const record of previewSnapshot.records) {
      expect(record.earned - record.cost).toBe(record.pnl);
    }
  });

  it('shows all-time cumulative pnl on the overview instead of the retained window', async () => {
    beforeMount();
    const { api } = makeApi();
    const wrapper = mount(AppPage, { props: { api, pluginId: previewPluginId } });
    await flushPromises();

    const overview = wrapper.get('[role="tabpanel"]').text();
    expect(overview).toContain('累计盈亏');
    expect(overview).not.toContain('保留轮次盈亏');
    expect(overview).toContain('+94,700');
    expect(overview).toContain('累计 24 轮');
    // 保留窗盈亏 74,500 不应再作为该卡片主数值出现。
    expect(overview).not.toContain('+74,500');
    wrapper.unmount();
  });

  it('falls back to retained totals when the backend has no cumulative field', async () => {
    beforeMount();
    const { api, setSnapshot } = makeApi();
    const legacy = structuredClone(previewSnapshot) as unknown as Record<string, unknown>;
    delete legacy.total;
    setSnapshot(legacy as unknown as WorkbenchSnapshot);
    const wrapper = mount(AppPage, { props: { api, pluginId: previewPluginId } });
    await flushPromises();

    const overview = wrapper.get('[role="tabpanel"]').text();
    expect(overview).toContain('累计盈亏');
    expect(overview).toContain('+74,500');
    wrapper.unmount();
  });

  it('renders all four workbench views and toggles theme', async () => {
    beforeMount();
    const { api } = makeApi();
    const wrapper = mount(AppPage, { props: { api, pluginId: previewPluginId } });
    await flushPromises();

    expect(wrapper.text()).toContain('把每一次抽奖，交给计划');
    await selectView(wrapper, '统计').trigger('click');
    expect(wrapper.text()).toContain('每日净收益');
    await selectView(wrapper, '抽奖记录').trigger('click');
    expect(wrapper.text()).toContain('运行记录');
    await selectView(wrapper, '任务设置').trigger('click');
    expect(wrapper.text()).toContain('抽奖参数');
    expect(wrapper.findAll('input[data-config]').length).toBe(0);

    await wrapper.get('button[aria-label="切换深色主题"]').trigger('click');
    expect(wrapper.find('.hhlottery-root').attributes('data-theme')).toBe('dark');
    wrapper.unmount();
  });

  it('searches and filters real snapshot records', async () => {
    beforeMount();
    const { api } = makeApi();
    const wrapper = mount(AppPage, { props: { api, pluginId: previewPluginId } });
    await flushPromises();
    await selectView(wrapper, '抽奖记录').trigger('click');

    const rows = () => wrapper.findAll('tbody tr');
    expect(rows()).toHaveLength(3);
    await wrapper.get('input[aria-label="搜索运行记录"]').setValue('VIP');
    expect(rows()).toHaveLength(1);
    await wrapper.get('input[aria-label="搜索运行记录"]').setValue('');
    await wrapper.get('select[aria-label="按盈亏/停止状态筛选"]').setValue('stopped');
    expect(rows()).toHaveLength(2);
    expect(
      rows()
        .map((row) => row.text())
        .join(' '),
    ).toContain('余额低于保留线');
    wrapper.unmount();
  });

  it('validates settings, preserves internal keys, reloads, and reports save results', async () => {
    beforeMount();
    const { api, setConfig, getConfig } = makeApi();
    const wrapper = mount(AppPage, { props: { api, pluginId: previewPluginId } });
    await flushPromises();
    expect(api.get).toHaveBeenCalledWith(`plugin/form/${previewPluginId}`);
    await selectView(wrapper, '任务设置').trigger('click');

    await wrapper.get('#hhlottery-interval').setValue('0');
    await wrapper.get('form').trigger('submit');
    expect(wrapper.text()).toContain('兜底间隔必须是大于等于 1 的整数秒');
    expect(api.put).not.toHaveBeenCalled();

    setConfig({ ...getConfig(), interval: 12 });
    const reloadButton = wrapper
      .findAll('button')
      .find((button) => button.text().includes('重新读取'))!;
    await reloadButton.trigger('click');
    await flushPromises();
    expect((wrapper.get('#hhlottery-interval').element as HTMLInputElement).value).toBe('12');

    await wrapper.get('#hhlottery-interval').setValue('0');
    const resetButton = wrapper
      .findAll('button')
      .find((button) => button.text().includes('撤销修改'))!;
    await resetButton.trigger('click');
    expect((wrapper.get('#hhlottery-interval').element as HTMLInputElement).value).toBe('12');

    vi.mocked(api.put!).mockResolvedValueOnce({ success: false, message: '权限错误' });
    await wrapper.get('#hhlottery-reserve').setValue('123');
    await wrapper.get('form').trigger('submit');
    await flushPromises();
    expect(wrapper.text()).toContain('权限错误');
    expect(getConfig().reserve_beans).toBe(0);

    vi.mocked(api.put!).mockImplementationOnce(async (_path, next) => {
      setConfig({ ...next, onlyonce: false, stop_current: false } as PluginConfig);
      return { success: true, message: '保存成功' };
    });
    await wrapper.findAll('input[type="checkbox"]')[2].setValue(true);
    await wrapper.get('#hhlottery-reserve').setValue('123');
    await wrapper.get('form').trigger('submit');
    await flushPromises();

    expect(api.put).toHaveBeenCalledTimes(2);
    const sent = vi.mocked(api.put!).mock.calls[1][1];
    expect(sent.save_epoch).toBe(2);
    expect(sent.save_id).toBe('preview-save-id');
    expect(sent.current_save_version).toBe('2-2');
    expect(sent.onlyonce).toBe(true);
    expect(getConfig().onlyonce).toBe(false);
    expect(getConfig().stop_current).toBe(false);
    expect(wrapper.text()).toContain('一次性开关已复位');
    wrapper.unmount();
  });

  it('defaults partial settings and persists blank Cron as the backend default', async () => {
    beforeMount();
    const { api, getConfig, setConfig } = makeApi();
    setConfig({ interval: 12 });
    const wrapper = mount(AppPage, { props: { api, pluginId: previewPluginId } });
    await flushPromises();
    await selectView(wrapper, '任务设置').trigger('click');

    expect((wrapper.get('#hhlottery-interval').element as HTMLInputElement).value).toBe('12');
    expect((wrapper.findAll('input[type="checkbox"]')[1].element as HTMLInputElement).checked).toBe(
      true,
    );
    expect((wrapper.findAll('input[type="checkbox"]')[4].element as HTMLInputElement).checked).toBe(
      true,
    );

    await wrapper.get('#hhlottery-cron').setValue('');
    await wrapper.get('form').trigger('submit');
    await flushPromises();

    const sent = vi.mocked(api.put!).mock.calls[0][1];
    expect(sent.cron).toBe('');
    expect(getConfig().cron).toBe('5 0 * * *');
    expect((wrapper.get('#hhlottery-cron').element as HTMLInputElement).value).toBe('5 0 * * *');
    wrapper.unmount();
  });

  it('shows recent-day totals and units matching each prize type', async () => {
    beforeMount();
    const { api, setSnapshot } = makeApi();
    const pnl = [-2, 0, 3, 1, 5, -4, 7];
    setSnapshot({
      ...structuredClone(previewSnapshot),
      daily: Array.from({ length: 9 }, (_, index) => ({
        date: `day-${index + 1}`,
        count: 1,
        cost: 1,
        earned: 1,
        pnl: index < 2 ? 50_000 : (pnl[index - 2] ?? 0),
      })),
      prizes: [
        ...previewSnapshot.prizes,
        { name: '彩虹卡', type: 'rainbow', count: 1, total: 2, value: 2 },
        { name: '补签卡', type: 'makeup', count: 1, total: 1, value: 1 },
        { name: '改名卡', type: 'rename_card', count: 1, total: 1, value: 1 },
        { name: '憨豆', type: 'beans', count: 1, total: 100, value: 100 },
        { name: '未知奖品', type: 'other', count: 1, total: 4, value: 4 },
      ],
    });
    const wrapper = mount(AppPage, { props: { api, pluginId: previewPluginId } });
    await flushPromises();
    await selectView(wrapper, '统计').trigger('click');

    const chart = wrapper.get('.chart-card');
    expect(chart.text()).toContain('最近 7 个有记录日期');
    expect(chart.get('.chart-total').text()).toContain('+10');
    expect(chart.text()).not.toContain('day-1');
    expect(chart.text()).not.toContain('day-2');
    expect(wrapper.text()).toContain('保留轮次');
    expect(wrapper.text()).toContain('2 天');
    expect(wrapper.text()).toContain('3 个');
    expect(wrapper.text()).toContain('50 GB');
    expect(wrapper.text()).toContain('2 天');
    expect(wrapper.text()).toContain('1 个');
    expect(wrapper.text()).toContain('1 张');
    expect(wrapper.text()).toContain('100 豆');
    expect(wrapper.text()).toContain('4 数量');
    wrapper.unmount();
  });

  it('paints every signed value green for positive and red for negative', async () => {
    beforeMount();
    const { api, setSnapshot } = makeApi();
    const daily = (pnl: number[]): DailySummary[] =>
      Array.from({ length: 7 }, (_, index) => ({
        date: `day-${index + 1}`,
        count: 1,
        cost: 1,
        earned: 1,
        pnl: pnl[index] ?? 0,
      }));
    const record = (number: number, pnl: number): RoundRecord => ({
      number,
      time: `2026-12-0${number} 00:05:00`,
      count: 1,
      cost: 100,
      earned: 100 + pnl,
      pnl,
      balance: 960,
      stop_reason: '',
      wins: 0,
    });
    const base: WorkbenchSnapshot = {
      ...structuredClone(previewSnapshot),
      records: [record(3, -60), record(2, 0), record(1, 150)],
    };
    setSnapshot({ ...base, daily: daily([7, -4, 0, 5, 1, -2, 3]) });
    const wrapper = mount(AppPage, { props: { api, pluginId: previewPluginId } });
    await flushPromises();
    await selectView(wrapper, '统计').trigger('click');

    // 柱体与柱顶数值同色：负值红，其余（含 0）绿。
    const bars = wrapper.findAll('.bar-group');
    expect(bars.map((bar) => bar.get('i').classes())).toEqual([
      [],
      ['bar-negative'],
      [],
      [],
      [],
      ['bar-negative'],
      [],
    ]);
    expect(bars.map((bar) => bar.get('b').classes())).toEqual(
      [7, -4, 0, 5, 1, -2, 3].map((value) => [value < 0 ? 'negative' : 'positive']),
    );
    // 区间合计 +10：徽章与大数值都是绿。
    expect(wrapper.get('.chart-card .badge').classes()).toEqual(['badge', 'badge-success']);
    expect(wrapper.get('.chart-total').classes()).toEqual(['chart-total', 'positive']);
    expect(wrapper.get('.summary-number').classes()).toEqual(['summary-number', 'positive']);

    // 记录页：盈亏单元格与结束原因徽章正绿负红，负值不再用警告色。
    await selectView(wrapper, '抽奖记录').trigger('click');
    const signedCells = wrapper.findAll('tbody td.negative, tbody td.positive');
    expect(signedCells.map((cell) => [cell.text(), cell.classes()])).toEqual([
      ['-60 豆', ['negative']],
      ['0 豆', ['positive']],
      ['+150 豆', ['positive']],
    ]);
    expect(wrapper.findAll('tbody .badge').map((badge) => badge.classes())).toEqual([
      ['badge', 'badge-error'],
      ['badge', 'badge-primary'],
      ['badge', 'badge-primary'],
    ]);
    expect(wrapper.find('.badge-warning').exists()).toBe(false);

    // 区间与今日转负：合计徽章、大数值、摘要一起切红。
    setSnapshot({
      ...base,
      today: { ...base.today, pnl: -1200 },
      daily: daily([-7, 4, 0, -5, -1, -2, -3]),
    });
    await selectView(wrapper, '统计').trigger('click');
    await wrapper
      .findAll('button')
      .find((button) => button.text().includes('刷新数据'))!
      .trigger('click');
    await flushPromises();
    expect(wrapper.get('.chart-card .badge').classes()).toEqual(['badge', 'badge-error']);
    expect(wrapper.get('.chart-total').text()).toContain('-14');
    expect(wrapper.get('.chart-total').classes()).toEqual(['chart-total', 'negative']);
    expect(wrapper.get('.summary-number').classes()).toEqual(['summary-number', 'negative']);
    expect(
      wrapper.findAll('.bar-group i').map((bar) => bar.classes().includes('bar-negative')),
    ).toEqual([true, false, false, true, true, true, true]);
    wrapper.unmount();
  });

  it('blocks form edits and submissions while a request is pending', async () => {
    const wrapper = mount(SettingsEditor, {
      props: { initialConfig: previewConfig, saving: true },
    });
    expect(wrapper.get('.settings-sections').attributes('disabled')).toBeDefined();
    await wrapper.get('form').trigger('submit');
    expect(wrapper.emitted('save')).toBeUndefined();
    wrapper.unmount();
  });

  it('posts start and stop only after explicit clicks and refreshes each result', async () => {
    beforeMount();
    const { api, getWorkbench } = makeApi();
    const wrapper = mount(AppPage, { props: { api, pluginId: previewPluginId } });
    await flushPromises();

    const startButton = wrapper
      .findAll('button')
      .find((button) => button.text().includes('立即执行'))!;
    await startButton.trigger('click');
    await flushPromises();
    expect(api.post).toHaveBeenCalledWith(`plugin/${previewPluginId}/workbench/start`, {});
    expect(wrapper.text()).toContain('运行中');
    expect(getWorkbench).toHaveBeenCalledTimes(2);

    const stopButton = wrapper
      .findAll('button')
      .find((button) => button.text().includes('请求停止'))!;
    await stopButton.trigger('click');
    await flushPromises();
    expect(api.post).toHaveBeenLastCalledWith(`plugin/${previewPluginId}/workbench/stop`, {});
    expect(getWorkbench).toHaveBeenCalledTimes(3);
    wrapper.unmount();
  });

  it('does not overlap polls and clears its scheduled poll on unmount', async () => {
    beforeMount();
    vi.useFakeTimers();
    let resolveFirst!: (value: unknown) => void;
    let calls = 0;
    let activeRequests = 0;
    let maxActiveRequests = 0;
    const api: HostApi = {
      get: vi.fn((path: string) => {
        if (path.endsWith('/workbench')) {
          calls += 1;
          activeRequests += 1;
          maxActiveRequests = Math.max(maxActiveRequests, activeRequests);
          if (calls === 1)
            return new Promise((resolve) => {
              resolveFirst = (value) => {
                activeRequests -= 1;
                resolve(value);
              };
            });
          activeRequests -= 1;
          return Promise.resolve(previewSnapshot);
        }
        return Promise.resolve(previewConfig);
      }),
    };
    const wrapper = mount(AppPage, {
      props: { api, pluginId: previewPluginId, pollIntervalMs: 6000 },
    });
    await flushPromises();
    await vi.advanceTimersByTimeAsync(9000);
    expect(calls).toBe(1);

    resolveFirst(previewSnapshot);
    await flushPromises();
    await vi.advanceTimersByTimeAsync(6000);
    await flushPromises();
    expect(calls).toBe(2);
    expect(maxActiveRequests).toBe(1);
    wrapper.unmount();
    await vi.advanceTimersByTimeAsync(12_000);
    expect(calls).toBe(2);
  });

  it('keeps the host route when clicking settings group links', async () => {
    beforeMount();
    const scrollIntoView = vi.fn();
    Element.prototype.scrollIntoView = scrollIntoView;
    const { api } = makeApi();
    const wrapper = mount(AppPage, {
      props: { api, pluginId: previewPluginId },
      attachTo: document.body,
    });
    await flushPromises();
    await selectView(wrapper, '任务设置').trigger('click');

    const hashBefore = window.location.hash;
    const links = wrapper.findAll('.settings-toc a');
    expect(links).toHaveLength(3);
    await links[1].trigger('click');

    expect(window.location.hash).toBe(hashBefore);
    expect(scrollIntoView).toHaveBeenCalled();
    wrapper.unmount();
  });

  it('shows a close control only when the host provides a close listener', async () => {
    beforeMount();
    const { api } = makeApi();
    const onClose = vi.fn();
    const wrapper = mount(AppPage, {
      props: { api, pluginId: previewPluginId },
      attrs: { onClose },
    });
    await flushPromises();

    const closeButton = wrapper.get('button[aria-label="关闭"]');
    await closeButton.trigger('click');
    expect(onClose).toHaveBeenCalledTimes(1);
    wrapper.unmount();

    const standalone = mount(AppPage, { props: { api, pluginId: previewPluginId } });
    await flushPromises();
    expect(standalone.find('button[aria-label="关闭"]').exists()).toBe(false);
    standalone.unmount();
  });

  it('Config emits a complete config to the host without doing a duplicate PUT', async () => {
    const { api } = makeApi();
    const wrapper = mount(Config, {
      props: {
        api,
        pluginId: previewPluginId,
        sourcePluginId: 'HHLottery',
        initialConfig: { ...previewConfig, private_extension: 'retain-me' },
      },
    });
    await wrapper.get('#hhlottery-interval').setValue('12');
    await wrapper.get('form').trigger('submit');

    const emitted = wrapper.emitted('save')?.[0][0] as PluginConfig;
    expect(emitted.interval).toBe(12);
    expect(emitted.private_extension).toBe('retain-me');
    expect(api.put).not.toHaveBeenCalled();
    wrapper.unmount();
  });
});
