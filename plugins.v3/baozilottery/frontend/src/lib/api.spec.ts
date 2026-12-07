import { describe, expect, it } from 'vitest';
import { configFromResponse, DEFAULT_CONFIG, snapshotFromResponse } from './api';

describe('snapshotFromResponse', () => {
  it('投影工作台快照并忽略未识别字段', () => {
    const snapshot = snapshotFromResponse({
      state: 'running',
      running: true,
      starting: false,
      pending: true,
      pending_detail: '2026-12-04 · 10 次',
      unknown_guard: false,
      enabled: true,
      balance: { value: '4905', time: '2026-12-04T10:00:00+08:00' },
      today: { rounds: 1, count: 10, cost: 1000, magic: 5, pnl: -995, wins: 1, thankyou: 9 },
      total: { rounds: 2, count: 11, cost: 1100, magic: 5, pnl: -1095, wins: 1, thankyou: 10 },
      daily: [{ date: '2026-12-04', count: 10, cost: 1000, magic: 5, pnl: -995 }],
      prizes: [
        { name: '魔力 5', type: 'magic', count: 1 },
        { name: '', type: 'other', count: 3 },
      ],
      records: [
        {
          number: 2,
          time: '2026-12-04T10:00:00+08:00',
          count: 10,
          cost: 1000,
          earned: 5,
          pnl: -995,
          balance: 4905,
          prizes: [['魔力 5', 1], ['谢谢参与', 9], ['bad']],
        },
      ],
      scope: { limit: 200, rounds: 2, from: '2026-12-03', to: '2026-12-04' },
      next_run: '2026-12-05T10:00:00+08:00',
      interval: 8,
      mode: 'auto',
    });

    expect(snapshot.state).toBe('running');
    expect(snapshot.balance).toEqual({ value: 4905, time: '2026-12-04T10:00:00+08:00' });
    expect(snapshot.total.pnl).toBe(-1095);
    expect(snapshot.prizes).toEqual([{ name: '魔力 5', type: 'magic', count: 1 }]);
    expect(snapshot.records[0].prizes).toEqual([
      ['魔力 5', 1],
      ['谢谢参与', 9],
    ]);
    expect(snapshot.scope.rounds).toBe(2);
  });

  it('未知状态回退为空闲且空余额保持 null', () => {
    const snapshot = snapshotFromResponse({ state: 'mystery', balance: { value: null } });

    expect(snapshot.state).toBe('idle');
    expect(snapshot.balance.value).toBeNull();
    expect(snapshot.today.count).toBe(0);
    expect(snapshot.interval).toBe(8);
  });

  it('抽奖自动兑换与邀请回收独立投影，合计和奖品次数不重复累加', () => {
    const split = {
      count: 10,
      cost: 1000,
      magic: 60005,
      pnl: 59005,
      draw_magic: 10005,
      reclaim_count: 2,
      reclaim_magic: 50000,
      invite_conversion_count: 1,
      invite_conversion_magic: 10000,
      reclaim_unconfirmed: 1,
    };
    const prizes = [
      { name: '临时邀请（已达上限，自动兑换 10,000 魔力）', type: 'invite', count: 1 },
      { name: '魔力 5', type: 'magic', count: 1 },
      { name: '谢谢参与', type: 'thankyou', count: 8 },
    ];
    const snapshot = snapshotFromResponse({
      today: { ...split, rounds: 1, wins: 2, thankyou: 8 },
      total: { ...split, rounds: 1, wins: 2, thankyou: 8 },
      daily: [{ ...split, date: '2026-12-07' }],
      records: [
        { ...split, earned: split.magic, prizes: prizes.map(({ name, count }) => [name, count]) },
      ],
      prizes,
      last_stop_reason: '已达到本轮目标',
    });

    for (const summary of [snapshot.today, snapshot.total, snapshot.daily[0]]) {
      expect(summary).toMatchObject(split);
      expect(summary.magic).toBe(summary.draw_magic! + summary.reclaim_magic!);
      expect(summary.pnl).toBe(summary.magic - summary.cost);
    }
    expect(snapshot.today.wins).toBe(2);
    expect(snapshot.prizes).toEqual(prizes);
    expect(snapshot.records[0]).toMatchObject({
      count: 10,
      earned: 60005,
      draw_magic: 10005,
      reclaim_count: 2,
      reclaim_magic: 50000,
    });
    expect(snapshot.last_stop_reason).toBe('已达到本轮目标');
    expect(snapshot.error).toBeNull();
  });

  it('兼容旧响应，不从邀请奖品或余额猜测回收，缺少字段归零', () => {
    const legacy = { count: 1, cost: 100, magic: 10000, pnl: 9900 };
    const snapshot = snapshotFromResponse({
      today: legacy,
      total: legacy,
      daily: [{ ...legacy, date: '2026-12-07' }],
      balance: { value: 1000000 },
      prizes: [{ name: '临时邀请（已达上限，自动兑换 10,000 魔力）', type: 'invite', count: 1 }],
      records: [{ count: 1, earned: 10000 }],
    });

    for (const summary of [snapshot.today, snapshot.total, snapshot.daily[0]]) {
      expect(summary).toMatchObject({
        ...legacy,
        draw_magic: 10000,
        reclaim_count: 0,
        reclaim_magic: 0,
        invite_conversion_count: 0,
        invite_conversion_magic: 0,
        reclaim_unconfirmed: 0,
      });
    }
    expect(snapshot.records[0]).toMatchObject({
      earned: 10000,
      draw_magic: 10000,
      reclaim_count: 0,
      reclaim_magic: 0,
    });
    expect(snapshot.last_stop_reason).toBeNull();
  });

  it('无效的新统计字段转为零，显式零抽奖收益不会被合计覆盖', () => {
    const snapshot = snapshotFromResponse({
      today: {
        magic: 25000,
        draw_magic: 0,
        reclaim_count: '1',
        reclaim_magic: '25000',
        invite_conversion_magic: 'bad',
      },
      total: {
        reclaim_count: Number.NaN,
        reclaim_magic: Number.POSITIVE_INFINITY,
        reclaim_unconfirmed: 'bad',
      },
      daily: [{ date: '2026-12-07', reclaim_magic: 'bad' }],
      records: [{ earned: 25000, draw_magic: 0, reclaim_magic: 'bad' }],
      last_stop_reason: 123,
    });

    expect(snapshot.today).toMatchObject({
      magic: 25000,
      draw_magic: 0,
      reclaim_count: 1,
      reclaim_magic: 25000,
      invite_conversion_magic: 0,
    });
    expect(snapshot.total).toMatchObject({
      reclaim_count: 0,
      reclaim_magic: 0,
      reclaim_unconfirmed: 0,
    });
    expect(snapshot.daily[0].reclaim_magic).toBe(0);
    expect(snapshot.records[0]).toMatchObject({ earned: 25000, draw_magic: 0, reclaim_magic: 0 });
    expect(snapshot.last_stop_reason).toBeNull();
  });

  it('保留独立回收记录的编号与类型，供记录页单独标注', () => {
    const snapshot = snapshotFromResponse({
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

    expect(snapshot.records[0]).toMatchObject({
      id: 7,
      type: 'reclaim',
      count: 0,
      earned: 25000,
      draw_magic: 0,
      reclaim_count: 1,
      reclaim_magic: 25000,
      pnl: 25000,
    });
  });

  it('无对象输入时直接报错', () => {
    expect(() => snapshotFromResponse('bad')).toThrow('工作台接口返回的数据格式无效');
  });
});

describe('configFromResponse', () => {
  it('优先读取嵌套配置并补齐默认值', () => {
    const config = configFromResponse({ success: true, data: { interval: 12 } });

    expect(config.interval).toBe(12);
    expect(config.cookie_source).toBe(DEFAULT_CONFIG.cookie_source);
  });

  it('保留显式 false 布尔值', () => {
    const config = configFromResponse({ enabled: false, auto_reclaim: false });

    expect(config.enabled).toBe(false);
    expect(config.auto_reclaim).toBe(false);
  });
});
