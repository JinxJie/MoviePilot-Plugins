import { afterEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils';
import AppPage from './AppPage.vue';

let wrapper: VueWrapper | undefined;
afterEach(() => {
  wrapper?.unmount();
  vi.useRealTimers();
});

async function openWorkbench(payload: Record<string, unknown>) {
  wrapper = mount(AppPage, {
    props: {
      pluginId: 'BaoziLottery',
      api: { get: async () => payload },
      pollIntervalMs: 60000,
    },
  });
  await flushPromises();
  return wrapper;
}

async function openTab(page: VueWrapper, name: string) {
  const tab = page.findAll('[role="tab"]').find((item) => item.text().includes(name));
  expect(tab).toBeDefined();
  await tab!.trigger('click');
}

function statsRow(page: VueWrapper, label: string) {
  const row = page
    .findAll('[aria-label="今日与累计魔力收益明细"] tbody tr')
    .find((item) => item.find('td').text() === label);
  expect(row).toBeDefined();
  return row!
    .findAll('td')
    .slice(1)
    .map((item) => item.text());
}

describe('AppPage 配置保存超时', () => {
  it('允许 PUT 等待 35 秒收尾，保存后的 GET 仍在 10 秒超时', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    let configReads = 0;
    wrapper = mount(AppPage, {
      props: {
        pluginId: 'BaoziLottery',
        pollIntervalMs: 60000,
        api: {
          get: async (path) => {
            if (path.endsWith('/workbench') || ++configReads === 1) return {};
            return new Promise(() => {});
          },
          put: () =>
            new Promise((resolve) => {
              setTimeout(() => resolve({ message: '配置已保存。' }), 35_000);
            }),
        },
      },
    });
    await flushPromises();
    await openTab(wrapper, '任务设置');
    await flushPromises();
    const editor = wrapper.findComponent({ name: 'SettingsEditor' });
    editor.vm.$emit('save', { enabled: false });
    await flushPromises();
    await vi.advanceTimersByTimeAsync(10_001);
    expect(editor.props('saving')).toBe(true);
    expect(editor.props('error')).toBe('');
    await vi.advanceTimersByTimeAsync(24_999);
    expect(configReads).toBe(2);
    expect(editor.props('error')).toBe('');
    await vi.advanceTimersByTimeAsync(9_999);
    expect(editor.props('saving')).toBe(true);
    await vi.advanceTimersByTimeAsync(1);
    expect(editor.props('saving')).toBe(false);
    expect(editor.props('feedback')).toContain('配置已保存。 但重新读取失败');
    expect(editor.props('feedback')).not.toContain('保存失败');
    expect(editor.props('error')).toBe('请求超时，请稍后重试');
  });
});

describe('AppPage 收益拆分', () => {
  it('展示确认回收及抽奖内自动兑换，合计只读一次且奖品占比不含回收', async () => {
    const split = {
      rounds: 1,
      count: 10,
      cost: 1000,
      magic: 60005,
      pnl: 59005,
      wins: 2,
      thankyou: 8,
      draw_magic: 10005,
      reclaim_count: 2,
      reclaim_magic: 50000,
      invite_conversion_count: 1,
      invite_conversion_magic: 10000,
      reclaim_unconfirmed: 1,
    };
    const page = await openWorkbench({
      today: split,
      total: { ...split, cost: 61000, pnl: -995 },
      last_stop_reason: '已达到本轮目标',
      prizes: [
        { name: '临时邀请（已达上限，自动兑换 10,000 魔力）', type: 'invite', count: 1 },
        { name: '谢谢参与', type: 'thankyou', count: 9 },
      ],
      records: [{ number: 1, time: '2026-12-07T10:00:00+08:00', ...split, earned: 60005 }],
    });
    expect(page.find('[role="status"]').text()).toContain('上轮停止原因 已达到本轮目标');
    expect(page.findAll('[role="tab"]')).toHaveLength(4);
    await openTab(page, '统计');
    expect(statsRow(page, '抽奖获得魔力')).toEqual(['10,005', '10,005']);
    expect(statsRow(page, '其中：邀请达上限自动兑换次数')).toEqual(['1', '1']);
    expect(statsRow(page, '其中：邀请达上限自动兑换魔力')).toEqual(['10,000', '10,000']);
    expect(statsRow(page, '邀请回收数量')).toEqual(['2', '2']);
    expect(statsRow(page, '邀请回收获得魔力')).toEqual(['50,000', '50,000']);
    expect(statsRow(page, '回收数量 / 收益待确认')).toEqual(['1', '1']);
    expect(statsRow(page, '总获得魔力')).toEqual(['60,005', '60,005']);
    const pnl = page.findAll('[aria-label="今日与累计魔力收益明细"] tbody tr').at(-1)!;
    expect(pnl.findAll('td')[1].classes()).toContain('bz-up');
    expect(pnl.findAll('td')[2].classes()).toContain('bz-down');
    const distribution = page.findAll('.bz-table').at(-1)!;
    expect(distribution.findAll('tbody tr')).toHaveLength(2);
    expect(distribution.text()).toContain('10.0%');
    expect(distribution.text()).toContain('90.0%');
    expect(distribution.text()).not.toContain('回收');
    await openTab(page, '抽奖记录');
    expect(page.find('.bz-record').text()).toContain('10 次');
    expect(page.find('.bz-record-pnl').text()).toContain('总获得 60,005');
    expect(page.find('.bz-record-pnl').text()).toContain('抽奖 10,005 · 回收 2 个 / 50,000 魔力');
  });

  it('独立回收记录标注为回收，不伪装成零次抽奖', async () => {
    const page = await openWorkbench({
      records: [
        {
          id: 7,
          type: 'reclaim',
          time: '2026-12-08T00:05:00+08:00',
          count: 0,
          cost: 0,
          earned: 25000,
          draw_magic: 0,
          reclaim_count: 1,
          reclaim_magic: 25000,
          pnl: 25000,
          balance: null,
          prizes: [],
        },
      ],
    });
    await openTab(page, '抽奖记录');
    const record = page.find('.bz-record');
    expect(record.text()).toContain('邀请回收 · 独立入账');
    expect(record.text()).not.toContain('0 次');
    expect(record.text()).toContain('抽奖 0 · 回收 1 个 / 25,000 魔力');
  });

  it('旧响应保持原合计，新拆分显示零且不凭邀请奖品补算兑换', async () => {
    const legacy = {
      rounds: 1,
      count: 1,
      cost: 100,
      magic: 10000,
      pnl: 9900,
      wins: 1,
      thankyou: 0,
    };
    const page = await openWorkbench({
      today: legacy,
      total: legacy,
      prizes: [{ name: '临时邀请（已达上限，自动兑换 10,000 魔力）', type: 'invite', count: 1 }],
      records: [{ number: 1, count: 1, cost: 100, earned: 10000, pnl: 9900 }],
    });
    expect(page.find('[role="status"]').exists()).toBe(false);
    await openTab(page, '统计');
    expect(statsRow(page, '抽奖获得魔力')).toEqual(['10,000', '10,000']);
    for (const label of [
      '邀请回收数量',
      '邀请回收获得魔力',
      '其中：邀请达上限自动兑换次数',
      '其中：邀请达上限自动兑换魔力',
      '回收数量 / 收益待确认',
    ]) {
      expect(statsRow(page, label)).toEqual(['0', '0']);
    }
    expect(statsRow(page, '总获得魔力')).toEqual(['10,000', '10,000']);
    expect(page.text()).not.toMatch(/NaN|undefined/);
    await openTab(page, '抽奖记录');
    expect(page.find('.bz-record-pnl').text()).toContain('抽奖 10,000 · 回收 0 个 / 0 魔力');
  });
});
