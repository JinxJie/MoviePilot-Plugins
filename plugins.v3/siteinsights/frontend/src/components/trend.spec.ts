import { mount } from '@vue/test-utils';
import { describe, expect, it, vi } from 'vitest';
import { type Point, type Site, fmt } from '../model';
import { daily, indexAt, plot, summarize } from './trend';
import Trend from './Trend.vue';

const days = ['2024-02-27', '2024-02-28', '2024-02-29'];
const today = days[2];
const point = (day: string, values: Partial<Point>): Point => ({
  day,
  issue: '',
  upload: null,
  download: null,
  ratio: null,
  seeding: null,
  size: null,
  bonus: null,
  leeching: null,
  unread: null,
  up: null,
  down: null,
  seed_delta: null,
  size_delta: null,
  bonus_delta: null,
  ...values,
});
const site = (id: string, history: Point[] = []): Site => ({
  id,
  name: `站点${id}`,
  icon: '',
  username: '',
  level: '',
  joined: '',
  updated: '',
  alerts: [],
  scarcity: [],
  history,
});
const a = site('A', [
  point(days[0], { up: 0, down: 10, size: 2 ** 40 }),
  point(today, { up: 30, down: 5, size: 2 ** 41, upload: 100, download: 50, bonus: 55 }),
]);
const b = site('B', [point(today, { up: 10, upload: 60, download: 10 })]);

describe('趋势数据', () => {
  it('保留真实零值、部分数据、缺失和加权分享率', () => {
    expect(daily([a, b], days, 'up')).toMatchObject({
      samples: [0, null, 40],
      counts: [1, 0, 2],
      partial: 1,
      count: 2,
      total: 40,
      mean: 20,
    });
    expect(daily([a, b], days, 'net').samples).toEqual([-10, null, 25]);
    expect(daily([a, b], days, 'ratio').samples[2]).toBeCloseTo(160 / 60);
    expect(daily([a], days, 'ratio').counts).toEqual([0, 0, 1]);
    expect(summarize([null, null], 'up').total).toBeNull();
    expect(summarize([1, null], 'size').total).toBeNull();
  });
  it('跨缺失处断线，单点居中，正负柱共享零轴', () => {
    const chart = plot([[1, null, 2, 3]]);
    expect(chart.lines[0].path.match(/[ML]/g)).toEqual(['M', 'M', 'L']);
    expect(plot([[0]]).lines[0].points[0]).toMatchObject({ x: 50, y: 50, marker: true });
    expect(plot([[-10, 10]], true).zero).toBe(50);
    expect(plot([[null]]).empty).toBe(true);
    expect(indexAt(-1, 366)).toBe(0);
    expect(indexAt(1, 366)).toBe(365);
  });
});

describe('趋势交互', () => {
  it('双指标、缺失提示、单站积分及切换折线', async () => {
    const wrapper = mount(Trend, { props: { sites: [a, b], days, selected: '', metric: 'both' } });
    expect(wrapper.get('.si-values').text()).toContain(fmt(40));
    expect(wrapper.get('.si-values').text()).toContain(fmt(15));
    expect(wrapper.find('.si-note').exists()).toBe(false);
    expect(wrapper.text()).not.toContain('部分站点');
    expect(wrapper.text()).not.toContain('积分');
    await wrapper.get('.si-trend-segment button:last-child').trigger('click');
    expect(wrapper.findAll('path')).toHaveLength(2);
    await wrapper.setProps({ sites: [a], detail: true, selected: days[1] });
    expect(wrapper.text()).toContain('当日无记录');
    await wrapper.get('.si-options button:last-child').trigger('click');
    expect(wrapper.emitted('update:metric')).toEqual([['bonus']]);
    await wrapper.setProps({ metric: 'bonus', selected: today });
    expect(wrapper.get('.si-value strong').text()).toBe('55');
  });
  it('点击切换选中和清除，拖动后合成点击不重复触发', async () => {
    const wrapper = mount(Trend, { props: { sites: [a], days, selected: '', metric: 'up' } });
    const chart = wrapper.get('[role=slider]');
    vi.spyOn(chart.element, 'getBoundingClientRect').mockReturnValue(new DOMRect(10, 0, 300, 200));
    await chart.trigger('click', { clientX: 20 });
    await wrapper.setProps({ selected: days[0] });
    await chart.trigger('click', { clientX: 20 });
    await chart.trigger('pointerdown', {
      pointerId: 1,
      clientX: 20,
      button: 0,
      pointerType: 'touch',
    });
    await chart.trigger('pointermove', { pointerId: 1, clientX: 305, pointerType: 'touch' });
    await chart.trigger('pointerup', { pointerId: 1, clientX: 305, pointerType: 'touch' });
    await wrapper.setProps({ selected: today });
    await chart.trigger('click', { clientX: 305 });
    await wrapper.get('.si-clear').trigger('click');
    expect(wrapper.emitted('update:selected')).toEqual([[days[0]], [''], [today], ['']]);
  });
  it('单日空记录仍可用键盘选择和清除', async () => {
    const wrapper = mount(Trend, {
      props: { sites: [b], days: [days[0]], selected: '', metric: 'size' },
    });
    expect(wrapper.text()).toContain('暂无记录');
    await wrapper.get('[role=slider]').trigger('keydown', { key: 'ArrowRight' });
    await wrapper.get('[role=slider]').trigger('keydown', { key: 'Escape' });
    expect(wrapper.emitted('update:selected')).toEqual([[days[0]], ['']]);
  });
});
