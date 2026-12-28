import { flushPromises, mount } from '@vue/test-utils';
import { describe, expect, it, onTestFinished, vi } from 'vitest';
import type { Retention, Site } from '../model';
import SiteStatus from './SiteStatus.vue';

const today = '2026-12-14';
function site(id: string, state?: Retention['state'], elapsed = 0): Site {
  const label =
    state === 'exempt'
      ? '已保号'
      : state === 'pending'
        ? '请核对站点保留等级'
        : state === 'ok' || state === 'overdue'
          ? `未保号 · 距上次动向已过 ${elapsed} 天`
          : state === 'disabled'
            ? '已停用'
            : state === 'unconfigured'
              ? '未配置'
              : '';
  return {
    id,
    name: id,
    url: 'https://private.invalid/path',
    icon: 'https://private.invalid/icon',
    username: 'private-user',
    level: 'private-level',
    joined: '',
    updated: '',
    history: [],
    alerts: [],
    scarcity: [],
    retention: state
      ? {
          state,
          elapsed,
          threshold: 20,
          last: '2026-11-01',
          last_at: '2026-11-01 09:00:00',
          label,
          source: 'private-source',
          reason: 'private-reason',
          revision: 'r1',
        }
      : null,
  };
}

function render(sites: Site[], privacy = false, post = vi.fn()) {
  const get = vi.fn(async (path: string) => ({
    site_id: new URLSearchParams(path.split('?')[1]).get('site_id'),
    today,
    signed_today: true,
  }));
  const wrapper = mount(SiteStatus, {
    props: {
      sites,
      today,
      privacy,
      api: { get, post, put: vi.fn() },
      pluginId: 'SiteInsights',
    },
  });
  onTestFinished(() => wrapper.unmount());
  const names = () => wrapper.findAll('.status-site b').map((el) => el.text());
  const summary = () => wrapper.findAll('.retention-summary button');
  const button = (label: string) => summary().find((el) => el.text().startsWith(label))!;
  return { wrapper, get, post, names, summary, button };
}

describe('站点状态保号概览', () => {
  it('按全部快照计数，已过阈值优先，卡片不分页且筛选不改变总数', async () => {
    const { wrapper, summary, names, button } = render([
      site('A', 'ok', 3),
      site('B', 'ok', 19),
      site('C', 'overdue', 20),
      site('D', 'overdue', 25),
      site('E', 'exempt'),
      site('F', 'pending'),
      site('G', 'overdue', 30),
      site('H', 'disabled'),
      site('I', 'unconfigured'),
      site('J'),
    ]);
    expect(wrapper.get('.retention-filter').text()).toContain('超过阈值');
    expect(summary().map((el) => el.text().replace(/\s/g, ''))).toEqual([
      '超过阈值3站',
      '未保号5',
      '待确认1',
      '已保号1',
      '未配置1',
      '已停用1',
    ]);
    expect(names()).toEqual(['G', 'D', 'C', 'F', 'B', 'A', 'E', 'I', 'H', 'J']);
    const labels = wrapper.findAll('.status-actions button').map((b) => b.text());
    expect(labels).not.toContain('上一页');
    expect(labels).not.toContain('下一页');
    await wrapper.get('.si-row > button').trigger('click');
    expect(wrapper.emitted('more')).toHaveLength(1);
    await button('未保号').trigger('click');
    expect(names()).toEqual(['G', 'D', 'C', 'B', 'A']);
    expect(button('未保号').attributes('aria-pressed')).toBe('true');
    expect(button('待确认').get('.stat-num').text()).toBe('1');
    await button('未保号').trigger('click');
    expect(button('未保号').attributes('aria-pressed')).toBe('false');
    expect(names()[0]).toBe('G');
    await button('超过阈值').trigger('click');
    expect(names()).toEqual(['G', 'D', 'C']);
    expect(button('超过阈值').attributes('aria-pressed')).toBe('true');
    await button('已保号').trigger('click');
    expect(names()).toEqual(['E']);
    await button('待确认').trigger('click');
    expect(names()).toEqual(['F']);
    await button('未配置').trigger('click');
    expect(names()).toEqual(['I']);
    await button('已停用').trigger('click');
    expect(names()).toEqual(['H']);
    await button('超过阈值').trigger('click');
    expect(names()).toEqual(['G', 'D', 'C']);
    await button('超过阈值').trigger('click');
    expect(button('超过阈值').attributes('aria-pressed')).toBe('false');
    expect(names()[0]).toBe('G');
  });

  it('概览和原筛选双向联动，已签到仍待确认，切换不重复核验', async () => {
    const { wrapper, names, button, get } = render([
      site('A', 'ok', 4),
      site('B', 'exempt'),
      site('C', 'pending'),
      site('D', 'overdue', 27),
    ]);
    await flushPromises();
    expect(get).toHaveBeenCalledTimes(8);
    expect(wrapper.text()).toContain('未保号');
    expect(wrapper.get('.status-level .ret-detail').text()).toBe('距上次动向已过 27 天');
    for (const [label, ids] of [
      ['未保号', ['D', 'A']],
      ['已保号', ['B']],
      ['待确认', ['C']],
    ] as const) {
      await button(label).trigger('click');
      expect(names()).toEqual([...ids]);
      expect(button(label).attributes('aria-pressed')).toBe('true');
      expect(button('已停用').attributes('aria-pressed')).toBe('false');
    }
    await flushPromises();
    expect(wrapper.get('.status-sign').text()).toBe('已签到');
    expect(wrapper.text()).not.toContain('签到不算登录');
    expect(button('待确认').get('.stat-num').text()).toBe('1');
    await button('已保号').trigger('click');
    expect(button('未保号').attributes('aria-pressed')).toBe('false');
    expect(button('待确认').attributes('aria-pressed')).toBe('false');
    await flushPromises();
    expect(get).toHaveBeenCalledTimes(8);
    expect(wrapper.get('.si-icon').attributes('href')).toBe('https://private.invalid/');
    await wrapper.get('.si-detail-action').trigger('click');
    expect(wrapper.emitted('open')).toEqual([['B']]);
    await wrapper.get('.status-actions button').trigger('click');
    await flushPromises();
    expect(get).toHaveBeenCalledTimes(10);
    expect(get).toHaveBeenCalledWith('plugin/SiteInsights/attendance?site_id=B&refresh=true');
    expect(get).toHaveBeenLastCalledWith('plugin/SiteInsights/profile?site_id=B&refresh=true');
  });

  it('隐私模式只显示状态，缺少保号数据时隐藏概览并恢复全部站点', async () => {
    const { wrapper, names, button } = render([site('A', 'pending')], true);
    expect(wrapper.html()).not.toMatch(/private-|private\.invalid/);
    expect(wrapper.get('.status-level').text()).toBe('待确认');
    await button('未保号').trigger('click');
    expect(wrapper.text()).toContain('没有符合条件的站点');
    await wrapper.setProps({ sites: [site('B')] });
    expect(wrapper.find('.retention-filter').exists()).toBe(false);
    expect(wrapper.text()).not.toContain('保号');
    expect(names()).toEqual(['B']);
    await wrapper.setProps({ sites: [site('C', 'ok', 5)] });
    expect(button('未保号').attributes('aria-pressed')).toBe('false');
    expect(names()).toEqual(['C']);
  });

  it('每站刷新按钮触发单站刷新，轮询状态后通知重载快照', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    onTestFinished(() => {
      vi.useRealTimers();
    });
    let running = true;
    const post = vi.fn(async () => ({
      started: true,
      running: true,
      total: 1,
      done: 0,
      failed: 0,
      site_id: 'A',
      message: '正在刷新站点数据…',
    }));
    const get = vi.fn(async (path: string) => {
      if (path.endsWith('/refresh'))
        return {
          started: true,
          running,
          total: 1,
          done: running ? 0 : 1,
          failed: 0,
          site_id: 'A',
          message: running ? '正在刷新站点数据…' : '刷新完成：1 站',
        };
      return { site_id: 'A', today, signed_today: true };
    });
    const w = mount(SiteStatus, {
      props: {
        sites: [site('A', 'exempt')],
        today,
        api: { get, post, put: vi.fn() },
        pluginId: 'SiteInsights',
      },
    });
    onTestFinished(() => w.unmount());
    await flushPromises();
    const button = w.get('.status-refresh');
    expect(button.text()).toBe('刷新');
    await button.trigger('click');
    expect(post).toHaveBeenCalledWith('plugin/SiteInsights/refresh', { site_id: 'A', force: true });
    expect(w.get('.status-refresh').text()).toBe('刷新中…');
    running = false;
    await vi.advanceTimersByTimeAsync(500);
    await flushPromises();
    expect(get).toHaveBeenCalledWith('plugin/SiteInsights/refresh');
    expect(w.emitted('refresh')).toHaveLength(1);
    expect(w.get('.status-refresh').text()).toBe('刷新');
  });
});
