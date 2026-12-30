import { flushPromises, mount } from '@vue/test-utils';
import { h, KeepAlive, nextTick, ref } from 'vue';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { settings, type Site } from '../model';
import AppPage from './AppPage.vue';
import Dashboard from './Dashboard.vue';
import SiteStatus from './SiteStatus.vue';

const today = '2026-12-14';
const tomorrow = '2026-12-15';
const midnight = '2026-12-15T00:00:00+05:30';
const next = '2026-12-16T00:00:00+05:30';
const site: Site = {
  id: '1',
  name: '样本站',
  icon: '',
  username: '私密账号',
  level: '',
  joined: '',
  updated: '',
  alerts: [],
  history: [],
  scarcity: [],
};
function host() {
  const snapshot = vi
    .fn()
    .mockResolvedValueOnce({ today, sites: [site], next_day_at: midnight })
    .mockResolvedValue({ today: tomorrow, sites: [site], next_day_at: next });
  const attendance = vi
    .fn()
    .mockResolvedValueOnce({ site_id: '1', today, signed_today: true })
    .mockResolvedValue({ site_id: '1', today: tomorrow, signed_today: false });
  const get = vi.fn(async (path: string) => {
    if (path.endsWith('/directory')) return { sites: [] };
    if (path.includes('/snapshot?')) return snapshot();
    if (path.includes('/attendance?')) return attendance();
    return settings({ privacy: true });
  });
  return { snapshot, attendance, props: { pluginId: 'Clone', api: { get, put: vi.fn() } } };
}

async function visibility(hidden: boolean) {
  vi.spyOn(document, 'hidden', 'get').mockReturnValue(hidden);
  document.dispatchEvent(new Event('visibilitychange'));
  await flushPromises();
}

describe('MoviePilot 跨日刷新', () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['Date', 'setTimeout', 'clearTimeout'] });
    vi.setSystemTime(Date.parse(midnight) - 1000);
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });
  it('按含时区的午夜刷新并预约下一天，隐私模式下不显示账号，卸载后清理定时器', async () => {
    const { props, snapshot, attendance } = host();
    const w = mount(AppPage, { props });
    try {
      await flushPromises();
      expect(w.get('.status-sign').text()).toBe('已签到');
      await vi.advanceTimersByTimeAsync(999);
      expect(snapshot).toHaveBeenCalledTimes(1);
      await vi.advanceTimersByTimeAsync(1);
      expect(snapshot).toHaveBeenCalledTimes(2);
      expect(attendance).toHaveBeenCalledTimes(2);
      expect(w.get('.status-sign').text()).toBe('未签到');
      expect(w.html()).not.toContain('私密账号');
      expect(vi.getTimerCount()).toBe(1);
    } finally {
      w.unmount();
    }
    expect(vi.getTimerCount()).toBe(0);
    await visibility(false);
    await vi.advanceTimersByTimeAsync(86400000);
    expect(snapshot).toHaveBeenCalledTimes(2);
  });
  it('隐藏时不加载或访问站点，同日恢复复用核验，跨日恢复只核验新快照', async () => {
    await visibility(true);
    const { props, snapshot, attendance } = host();
    const w = mount(AppPage, { props });
    try {
      await flushPromises();
      expect(props.api.get).not.toHaveBeenCalled();
      await visibility(false);
      await visibility(true);
      await visibility(false);
      expect(attendance).toHaveBeenCalledTimes(1);
      await visibility(true);
      await vi.advanceTimersByTimeAsync(2000);
      expect(snapshot).toHaveBeenCalledTimes(1);
      expect(attendance).toHaveBeenCalledTimes(1);
      await visibility(false);
      expect(snapshot).toHaveBeenCalledTimes(2);
      expect(attendance).toHaveBeenCalledTimes(2);
      expect(w.get('.status-sign').text()).toBe('未签到');
    } finally {
      w.unmount();
    }
  });
  it('手动刷新跨过午夜时不并发，旧结果返回后补刷一次，旧时间戳不引发循环', async () => {
    const { props, snapshot } = host();
    let finish!: (value: unknown) => void;
    const stale = { today, sites: [], next_day_at: midnight };
    snapshot
      .mockReset()
      .mockResolvedValueOnce(stale)
      .mockReturnValueOnce(
        new Promise((done) => {
          finish = done;
        }),
      )
      .mockResolvedValue(stale);
    const w = mount(AppPage, { props });
    try {
      await flushPromises();
      await w.get('[aria-label="刷新全部站点数据"]').trigger('click');
      await vi.advanceTimersByTimeAsync(2000);
      expect(snapshot).toHaveBeenCalledTimes(2);
      finish(stale);
      await flushPromises();
      expect(snapshot).toHaveBeenCalledTimes(3);
      await vi.advanceTimersByTimeAsync(60000);
      expect(snapshot).toHaveBeenCalledTimes(3);
    } finally {
      w.unmount();
    }
  });
  it('编辑期间保留草稿，退出设置后再补刷', async () => {
    const { props, snapshot } = host();
    const w = mount(AppPage, { props });
    try {
      await flushPromises();
      await w.get('[aria-label="设置"]').trigger('click');
      await vi.waitFor(() => expect(w.find('[name="retention"]').exists()).toBe(true));
      await w.get('[name="retention"]').setValue(true);
      await w.get('[name="retention_notify_days"]').setValue('42');
      expect(w.text()).toContain('距上次动向达到该天数后发送保号提醒');
      expect(w.text()).toContain('保留等级留空时依次参考官方站规和社区建议');
      await vi.advanceTimersByTimeAsync(2000);
      expect(snapshot).toHaveBeenCalledTimes(1);
      expect(w.get<HTMLInputElement>('[name="retention_notify_days"]').element.value).toBe('42');
      await w
        .findAll('button')
        .find((button) => button.text() === '取消')!
        .trigger('click');
      await flushPromises();
      expect(snapshot).toHaveBeenCalledTimes(2);
    } finally {
      w.unmount();
    }
  });
  it('跨日失败不循环，回到前台可重新尝试', async () => {
    const { props, snapshot } = host();
    snapshot
      .mockReset()
      .mockResolvedValueOnce({ today, sites: [site], next_day_at: midnight })
      .mockRejectedValueOnce(new Error('offline'))
      .mockRejectedValueOnce(new Error('offline'))
      .mockResolvedValue({ today: tomorrow, sites: [site], next_day_at: next });
    const w = mount(AppPage, { props });
    try {
      await flushPromises();
      await vi.advanceTimersByTimeAsync(1000);
      await vi.advanceTimersByTimeAsync(350);
      await flushPromises();
      expect(snapshot).toHaveBeenCalledTimes(3);
      expect(w.get('[role="alert"]').text()).toContain('读取失败');
      await vi.advanceTimersByTimeAsync(60000);
      expect(snapshot).toHaveBeenCalledTimes(3);
      await visibility(true);
      await visibility(false);
      await flushPromises();
      expect(snapshot).toHaveBeenCalledTimes(4);
      expect(w.get('.status-sign').text()).toBe('未签到');
    } finally {
      w.unmount();
    }
  });
  it('首次读取失败自动重试，偏好读取失败时仍展示快照', async () => {
    const { snapshot } = host();
    snapshot
      .mockReset()
      .mockRejectedValueOnce(new Error('aborted'))
      .mockResolvedValue({ today, sites: [site], next_day_at: midnight });
    const get = vi.fn(async (path: string) => {
      if (path.includes('/snapshot?')) return snapshot();
      if (path.endsWith('/preferences')) throw new Error('offline');
      if (path.includes('/attendance?')) return { site_id: '1', today, signed_today: true };
      return { sites: [] };
    });
    const w = mount(AppPage, { props: { pluginId: 'Clone', api: { get, put: vi.fn() } } });
    try {
      await flushPromises();
      await vi.advanceTimersByTimeAsync(350);
      await flushPromises();
      expect(snapshot).toHaveBeenCalledTimes(2);
      expect(w.find('[role="alert"]').exists()).toBe(false);
      expect(w.findAll('.si-tile')).toHaveLength(4);
    } finally {
      w.unmount();
    }
  });
  it('仪表盘失活暂停，重新激活时只补刷已到期的快照', async () => {
    const { props, snapshot } = host();
    const show = ref(true);
    const w = mount({
      render: () => h(KeepAlive, () => (show.value ? h(Dashboard, props) : null)),
    });
    try {
      await flushPromises();
      show.value = false;
      await nextTick();
      expect(vi.getTimerCount()).toBe(0);
      show.value = true;
      await flushPromises();
      expect(snapshot).toHaveBeenCalledTimes(1);
      show.value = false;
      await nextTick();
      await vi.advanceTimersByTimeAsync(2000);
      expect(snapshot).toHaveBeenCalledTimes(1);
      show.value = true;
      await flushPromises();
      expect(snapshot).toHaveBeenCalledTimes(2);
      expect(w.text()).toContain('12月15日');
      expect(props.api.get).toHaveBeenCalledWith('plugin/Clone/snapshot?days=7');
    } finally {
      w.unmount();
    }
  });
  it('仅 today 改变也会重查签到，忽略前一天迟到的结果', async () => {
    const { props, attendance } = host();
    let finish!: (value: unknown) => void;
    attendance
      .mockReset()
      .mockReturnValueOnce(
        new Promise((done) => {
          finish = done;
        }),
      )
      .mockResolvedValue({ site_id: '1', today: tomorrow, signed_today: false });
    const w = mount(SiteStatus, { props: { ...props, sites: [site], today } });
    try {
      await w.setProps({ today: tomorrow });
      finish({ site_id: '1', today, signed_today: true });
      await flushPromises();
      expect(attendance).toHaveBeenCalledTimes(2);
      expect(w.get('.status-sign').text()).toBe('未签到');
    } finally {
      w.unmount();
    }
  });
});
