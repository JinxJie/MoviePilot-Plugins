import { flushPromises, mount } from '@vue/test-utils';
import { describe, expect, it, vi } from 'vitest';
import { settings, type Point, type Site, type Snapshot } from '../model';
import AppPage from './AppPage.vue';

const today = '2026-12-18';

function point(day: string): Point {
  return {
    day,
    issue: '',
    upload: 1,
    download: 1,
    ratio: 1,
    seeding: 1,
    size: 1,
    bonus: 1,
    leeching: 0,
    unread: 0,
    up: 1,
    down: 1,
    seed_delta: null,
    size_delta: null,
    bonus_delta: null,
  };
}

function site(name: string, day: string): Site {
  return {
    id: '1',
    name,
    icon: '',
    username: '',
    level: '',
    joined: '',
    updated: '',
    alerts: [],
    scarcity: [],
    history: [point(day)],
  };
}

function snapshot(name: string, day: string): Snapshot {
  return { today, sites: [site(name, day)], next_day_at: '' } as unknown as Snapshot;
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((done) => {
    resolve = done;
  });
  return { promise, resolve };
}

type PageVm = {
  data: Snapshot;
  period: number;
  historyDays: number;
  refresh: (reset?: boolean, days?: number) => Promise<void>;
};

function host(handler: (path: string) => Promise<unknown> | unknown, pluginId = 'First') {
  const calls: string[] = [];
  const get = vi.fn((path: string) => {
    calls.push(path);
    if (path.endsWith('/preferences')) return Promise.resolve(settings());
    if (path.endsWith('/directory')) return Promise.resolve({ sites: [] });
    if (path.includes('/attendance?')) {
      return Promise.resolve({ site_id: '1', today, signed_today: null });
    }
    if (path.includes('/snapshot?')) return Promise.resolve(handler(path));
    return Promise.resolve({});
  });
  return { calls, props: { pluginId, api: { get, put: vi.fn() } } };
}

describe('历史补全与刷新、实例切换的竞态', () => {
  it('插件切换后旧实例的长周期历史不再合并，新实例回到默认周期', async () => {
    const stale = deferred<unknown>();
    const { calls, props } = host((path) =>
      path.includes('plugin/First/') && path.includes('days=365')
        ? stale.promise
        : snapshot(path.includes('plugin/First/') ? '旧实例站' : '新实例站', '2026-12-17'),
    );
    const w = mount(AppPage, { props });
    try {
      await flushPromises();
      const vm = w.vm as unknown as PageVm;
      vm.period = 365;
      await flushPromises();
      expect(calls).toContain('plugin/First/snapshot?days=365');
      await w.setProps({ pluginId: 'Second' });
      await flushPromises();
      expect(calls).toContain('plugin/Second/snapshot?days=7');
      stale.resolve(snapshot('旧实例站', '2026-01-01'));
      await flushPromises();
      expect(vm.data.sites[0].name).toBe('新实例站');
      expect(vm.data.sites[0].history[0].day).toBe('2026-12-17');
    } finally {
      w.unmount();
    }
  });

  it('整体刷新后迟到的历史结果不再覆盖新数据', async () => {
    const stale = deferred<unknown>();
    const fresh = deferred<unknown>();
    let yearCalls = 0;
    const { props } = host((path) => {
      if (!path.includes('days=365')) return snapshot('样本站', '2026-12-17');
      yearCalls += 1;
      return yearCalls === 1 ? stale.promise : fresh.promise;
    });
    const w = mount(AppPage, { props });
    try {
      await flushPromises();
      const vm = w.vm as unknown as PageVm;
      vm.period = 365;
      await flushPromises();
      expect(yearCalls).toBe(1);
      await vm.refresh(false, 7);
      await flushPromises();
      expect(yearCalls).toBe(2);
      stale.resolve(snapshot('样本站', '2026-01-01'));
      await flushPromises();
      expect(vm.data.sites[0].history[0].day).toBe('2026-12-17');
      fresh.resolve(snapshot('样本站', '2026-11-01'));
      await flushPromises();
      expect(vm.data.sites[0].history[0].day).toBe('2026-11-01');
    } finally {
      w.unmount();
    }
  });
});
