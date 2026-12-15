import { flushPromises, mount } from '@vue/test-utils';
import { describe, expect, it, onTestFinished, vi } from 'vitest';
import type { Retention, Site } from '../model';
import SiteStatus from './SiteStatus.vue';

const today = '2026-12-14';
function site(id: string, state?: Retention['state'], remaining: number | null = null): Site {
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
          remaining,
          days: 30,
          last: '',
          due: '',
          revision: '',
          label: 'private-label',
          source: 'private-source',
          reason: 'private-reason',
        }
      : null,
  };
}

function render(sites: Site[], privacy = false) {
  const get = vi.fn(async (path: string) => ({
    site_id: new URLSearchParams(path.split('?')[1]).get('site_id'),
    today,
    signed_today: true,
  }));
  const wrapper = mount(SiteStatus, {
    props: { sites, today, privacy, api: { get, put: vi.fn() }, pluginId: 'SiteInsights' },
  });
  onTestFinished(() => wrapper.unmount());
  const names = () => wrapper.findAll('.status-site b').map((el) => el.text());
  const summary = () => wrapper.findAll('.retention-summary button');
  const button = (label: string) => summary().find((el) => el.text().startsWith(label))!;
  const select = () => wrapper.get<HTMLSelectElement>('select[aria-label="保号筛选"]');
  return { wrapper, get, names, summary, button, select };
}

describe('站点状态保号概览', () => {
  it('按全部快照计数，临期含今日，卡片不分页且筛选不改变总数', async () => {
    const { wrapper, summary, names, select, button } = render([
      site('A', 'ok'),
      site('B', 'soon', 5),
      site('C', 'today', 0),
      site('D', 'overdue', -2),
      site('E', 'exempt'),
      site('F', 'pending'),
      site('G', 'soon', 1),
      site('H', 'disabled'),
      site('I', 'unconfigured'),
      site('J'),
    ]);
    expect(wrapper.get('.retention-filter').text()).toContain('保号需关注 4 站');
    expect(summary().map((el) => el.text().replace(/\s/g, ''))).toEqual([
      '临期3',
      '超期1',
      '待确认1',
      '正常1',
      '免登录1',
    ]);
    expect(names()).toEqual(['D', 'C', 'G', 'B', 'F', 'A']);
    const labels = wrapper.findAll('.status-actions button').map((b) => b.text());
    expect(labels).not.toContain('上一页');
    expect(labels).not.toContain('下一页');
    await wrapper.get('.si-row > button').trigger('click');
    expect(wrapper.emitted('more')).toHaveLength(1);
    await button('临期').trigger('click');
    expect(names()).toEqual(['C', 'G', 'B']);
    expect(select().element.value).toBe('near');
    expect(button('临期').attributes('aria-pressed')).toBe('true');
    expect(button('正常').get('b').text()).toBe('1');
    await button('临期').trigger('click');
    expect(select().element.value).toBe('all');
    expect(names()[0]).toBe('D');
    await select().setValue('today');
    expect(names()).toEqual(['C']);
    await select().setValue('soon');
    expect(names()).toEqual(['G', 'B']);
    await select().setValue('urgent');
    expect(names()).toEqual(['D', 'C', 'G', 'B']);
    await wrapper.get('.retention-filter > button').trigger('click');
    expect(select().element.value).toBe('all');
  });

  it('概览和原筛选双向联动，已签到仍待确认，切换不重复核验', async () => {
    const { wrapper, names, select, button, get } = render([
      site('A', 'ok'),
      site('B', 'exempt'),
      site('C', 'pending'),
      site('D', 'overdue'),
    ]);
    await flushPromises();
    expect(get).toHaveBeenCalledTimes(8);
    for (const [label, key, id] of [
      ['正常', 'ok', 'A'],
      ['免登录', 'exempt', 'B'],
      ['超期', 'overdue', 'D'],
      ['待确认', 'pending', 'C'],
    ]) {
      await button(label).trigger('click');
      expect(select().element.value).toBe(key);
      expect(names()).toEqual([id]);
    }
    await flushPromises();
    expect(wrapper.get('.status-sign').text()).toBe('已签到');
    expect(wrapper.text()).toContain('签到不算登录');
    expect(button('待确认').get('b').text()).toBe('1');
    await select().setValue('ok');
    expect(button('正常').attributes('aria-pressed')).toBe('true');
    expect(button('待确认').attributes('aria-pressed')).toBe('false');
    await flushPromises();
    expect(get).toHaveBeenCalledTimes(8);
    expect(wrapper.get('.si-icon').attributes('href')).toBe('https://private.invalid/');
    await wrapper.get('.si-detail-action').trigger('click');
    expect(wrapper.emitted('open')).toEqual([['A']]);
    await wrapper.get('.status-actions button').trigger('click');
    await flushPromises();
    expect(get).toHaveBeenCalledTimes(10);
    expect(get).toHaveBeenCalledWith('plugin/SiteInsights/attendance?site_id=A&refresh=true');
    expect(get).toHaveBeenLastCalledWith('plugin/SiteInsights/profile?site_id=A&refresh=true');
  });

  it('隐私模式只显示状态，缺少保号数据时隐藏概览并恢复全部站点', async () => {
    const { wrapper, names, button, select } = render([site('A', 'pending')], true);
    expect(wrapper.html()).not.toMatch(/private-|private\.invalid/);
    expect(wrapper.get('.status-level').text()).toBe('待确认');
    await button('临期').trigger('click');
    expect(wrapper.text()).toContain('没有符合条件的站点');
    await wrapper.setProps({ sites: [site('B')] });
    expect(wrapper.find('.retention-filter').exists()).toBe(false);
    expect(wrapper.text()).not.toContain('保号');
    expect(names()).toEqual(['B']);
    await wrapper.setProps({ sites: [site('C', 'ok')] });
    expect(select().element.value).toBe('all');
    expect(names()).toEqual(['C']);
  });
});
