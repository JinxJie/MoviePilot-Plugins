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
