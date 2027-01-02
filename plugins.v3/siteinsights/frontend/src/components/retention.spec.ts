import { flushPromises, mount } from '@vue/test-utils';
import { describe, expect, it, vi } from 'vitest';
import RetentionDetail from './RetentionDetail.vue';
import RetentionSettings from './RetentionSettings.vue';
import SiteStatus from './SiteStatus.vue';
import { settings, type Config, type Entry, type Retention, type Site } from '../model';

const today = '2026-12-14';
function retention(state: Retention['state'], extra = {}) {
  const elapsed = state === 'exempt' ? 0 : state === 'pending' ? null : 5;
  const label =
    state === 'exempt'
      ? '已保号'
      : state === 'pending'
        ? '待确认'
        : state === 'disabled'
          ? '已停用'
          : `未保号 · 距上次动向已过 ${elapsed} 天`;
  return {
    state,
    elapsed,
    threshold: 20,
    last: '2026-11-14',
    last_at: '2026-11-14 09:00:00',
    source: '站点个人中心',
    reason: '按当前规则判定',
    label,
    ...extra,
  } as NonNullable<Site['retention']>;
}
function site(name: string, state: Retention['state'], extra = {}) {
  return {
    id: name,
    name,
    icon: '',
    url: `https://${name}.invalid/`,
    username: 'private-user',
    level: 'Power User',
    joined: '',
    updated: '',
    alerts: [],
    scarcity: [],
    history: [],
    retention: retention(state, extra),
  } as Site;
}
function baseConfig(overrides: Partial<Config> = {}) {
  return settings({
    retention: true,
    retention_notify: true,
    retention_time: '08:30',
    retention_notify_days: 20,
    ...overrides,
  });
}

describe('保号总览和配置', () => {
  it('按保号状态统计筛选并将超过阈值、待确认、未达阈值和已保号依次排在前面', async () => {
    const sites = [
      site('正常站', 'ok', { elapsed: 3, label: '未保号 · 距上次动向已过 3 天' }),
      site('逾期站', 'overdue', {
        elapsed: 25,
        label: '未保号 · 距上次动向已过 25 天',
      }),
      site('观察站', 'overdue', {
        elapsed: 21,
        label: '未保号 · 距上次动向已过 21 天',
      }),
      site('豁免站', 'exempt'),
      site('待确认站', 'pending'),
    ];
    const get = vi.fn(async (path: string) => {
      const id = new URLSearchParams(path.split('?')[1]).get('site_id') ?? '';
      return { site_id: id, today, signed_today: true };
    });
    const wrapper = mount(SiteStatus, {
      props: { sites, today, api: { get, put: vi.fn() }, pluginId: 'SiteInsights' },
    });
    try {
      await flushPromises();
      expect(wrapper.get('.retention-filter').text()).toContain('超过阈值');
      expect(wrapper.findAll('.retention-summary button')).toHaveLength(6);
      const tile = (label: string) =>
        wrapper.findAll('.retention-summary button').find((b) => b.text().startsWith(label))!;
      const rows = () =>
        wrapper.findAll('.status-row').filter((row) => !row.classes('status-head'));
      expect(rows().map((row) => row.find('.status-site b').text())).toEqual([
        '逾期站',
        '观察站',
        '待确认站',
        '正常站',
        '豁免站',
      ]);
      const first = rows()[0];
      expect(first.get('.status-level .ret-head').text()).toBe('未保号');
      expect(first.get('.status-level .ret-detail').text()).toBe('距上次动向已过 25 天');
      expect(first.get('.status-level .ret-days').text()).toBe('25');
      expect(first.get('.status-level .ret-days').classes()).toContain('ret-over');
      expect(rows()[3].get('.status-level .ret-days').text()).toBe('3');
      expect(rows()[3].get('.status-level .ret-days').classes()).not.toContain('ret-over');
      expect(rows()[4].get('.status-level .ret-state-text').classes()).toContain('ret-exempt');
      await tile('超过阈值').trigger('click');
      expect(rows()).toHaveLength(2);
      await tile('未保号').trigger('click');
      expect(rows()).toHaveLength(3);
      await tile('已保号').trigger('click');
      expect(rows()).toHaveLength(1);
      expect(rows()[0].text()).toContain('豁免站');
    } finally {
      wrapper.unmount();
    }
  });

  it('确认采用社区建议后将等级复制到保留等级，并校验提醒阈值边界', async () => {
    const entry: Entry = {
      id: 'site-1',
      name: '海湾',
      suggestion: { definition: '站规参考', levels: ['Power User', 'VIP'] },
    };
    const wrapper = mount(RetentionSettings, {
      props: {
        config: baseConfig({
          retention_rules: {
            'site-1': {
              enabled: true,
              exempt: ['User'],
            },
          },
        }),
        sites: [entry],
        failed: false,
      },
    });
    try {
      await flushPromises();
      const rules = wrapper
        .findAll('.si-rkind')
        .find((block) => block.get('.si-rkind-title b').text() === '逐站保号规则')!;
      await rules.get('.si-rkind-trigger').trigger('click');
      await rules.get('.si-rule-head').trigger('click');
      const adopt = wrapper
        .findAll('button')
        .find((button) => button.text() === '一键采用社区建议');
      expect(adopt).toBeTruthy();
      await adopt!.trigger('click');
      await wrapper
        .findAll('button')
        .find((button) => button.text() === '确认采用')!
        .trigger('click');
      const collect = wrapper.vm.collect();
      expect(collect?.retention_rules['site-1'].exempt).toEqual(['User', 'Power User', 'VIP']);
      expect(collect?.retention_notify_days).toBe(20);
      await wrapper.get('input[name="retention_notify_days"]').setValue('0');
      expect(wrapper.vm.collect()).toBeUndefined();
      await flushPromises();
      expect(wrapper.get('[role="alert"]').text()).toContain('1 至 3650');
      await wrapper.get('input[name="retention_notify_days"]').setValue('45');
      expect(wrapper.vm.collect()?.retention_notify_days).toBe(45);
    } finally {
      wrapper.unmount();
    }
  });
});

describe('保号详情', () => {
  it('达到保留账号等级显示已保号（绿色加粗），不再显示剩余天数', () => {
    const wrapper = mount(RetentionDetail, {
      props: {
        api: { get: vi.fn(), put: vi.fn(), post: vi.fn() },
        pluginId: 'SiteInsights',
        site: site('海湾', 'exempt', { policy_source: '站点官方规则' }),
        config: baseConfig({
          retention_rules: {
            海湾: { enabled: true, exempt: ['Power User'] },
          },
        }),
        today,
        busy: false,
      },
    });
    try {
      expect(wrapper.get('.ret-state').text()).toBe('已保号');
      expect(wrapper.get('.ret-state .ret-state-text').classes()).toContain('ret-exempt');
      expect(wrapper.text()).toContain('当前等级达到站点保留账号等级，账号已保号。');
      expect(wrapper.text()).toContain('站点官方规则');
      expect(wrapper.text()).toContain('Power User');
      expect(wrapper.text()).not.toMatch(/剩余|封存|到期/);
      expect(wrapper.find('.retention-profile').exists()).toBe(false);
    } finally {
      wrapper.unmount();
    }
  });

  it('未保号显示距上次动向已过天数（红色加粗），打开详情自动读取个人中心并刷新', async () => {
    const post = vi.fn(async () => ({
      saved: true,
      last_login: '2026-11-19',
      last_at: '2026-11-19 09:00:00',
      message: '已读取站点个人中心。',
    }));
    const wrapper = mount(RetentionDetail, {
      props: {
        api: { get: vi.fn(), put: vi.fn(), post },
        pluginId: 'SiteInsights',
        site: site('海湾', 'overdue', { elapsed: 25, label: '未保号 · 距上次动向已过 25 天' }),
        config: baseConfig({
          retention_rules: {
            海湾: { enabled: true, exempt: ['Power User'] },
          },
        }),
        today,
        busy: false,
      },
    });
    try {
      await flushPromises();
      expect(wrapper.get('.ret-state').text()).toBe('未保号 · 距上次动向已过 25 天');
      expect(wrapper.get('.ret-state .ret-state-text').classes()).not.toContain('ret-exempt');
      expect(wrapper.get('.ret-state .ret-days').text()).toBe('25');
      expect(wrapper.get('.ret-state .ret-days').classes()).toContain('ret-over');
      expect(wrapper.text()).toContain(
        '距上次动向已过 25 天，已达到 20 天提醒阈值，建议尽快登录站点保持账号活跃。',
      );
      expect(wrapper.findAll('.ret-headline')).toHaveLength(1);
      expect(wrapper.text()).not.toContain('距上次动向已过 25 天，已达到 20 天提醒阈值。\n');
      expect(wrapper.text()).toContain('已过天数');
      expect(wrapper.text()).toContain('提醒阈值');
      expect(wrapper.text()).toContain('站点个人中心');
      expect(post).toHaveBeenCalledWith('plugin/SiteInsights/refresh-login', { site_id: '海湾' });
      expect(wrapper.emitted('refresh')).toHaveLength(1);
      expect(wrapper.text()).toContain('已读取站点个人中心。');
    } finally {
      wrapper.unmount();
    }
  });

  it('未达到提醒阈值时天数数字不标红，提示文案不重复', async () => {
    const post = vi.fn(async () => ({ saved: false, message: '未读取到站点最近动向。' }));
    const wrapper = mount(RetentionDetail, {
      props: {
        api: { get: vi.fn(), put: vi.fn(), post },
        pluginId: 'SiteInsights',
        site: site('海湾', 'ok', { elapsed: 5, label: '未保号 · 距上次动向已过 5 天' }),
        config: baseConfig(),
        today,
        busy: false,
      },
    });
    try {
      await flushPromises();
      expect(wrapper.get('.ret-state .ret-days').text()).toBe('5');
      expect(wrapper.get('.ret-state .ret-days').classes()).not.toContain('ret-over');
      expect(wrapper.text()).toContain('尚未达到提醒阈值（20 天）。');
      expect(wrapper.find('.retention-facts b.si-neg').exists()).toBe(false);
    } finally {
      wrapper.unmount();
    }
  });

  it('隐私模式只显示状态，不展示来源、等级和站点链接', () => {
    const wrapper = mount(RetentionDetail, {
      props: {
        api: { get: vi.fn(), put: vi.fn() },
        pluginId: 'SiteInsights',
        site: site('私密站', 'disabled', {
          source: 'secret-source',
          reason: 'secret-reason',
          label: '已停用',
        }),
        config: baseConfig({
          privacy: true,
          retention_rules: {
            私密站: { enabled: false, exempt: ['VIP'] },
          },
        }),
        today,
        busy: false,
      },
    });
    try {
      expect(wrapper.get('.ret-state').text()).toBe('已停用');
      expect(wrapper.text()).not.toContain('secret-source');
      expect(wrapper.text()).not.toContain('secret-reason');
      expect(wrapper.text()).not.toContain('VIP');
      expect(wrapper.find('.retention-home').exists()).toBe(false);
    } finally {
      wrapper.unmount();
    }
  });

  it('缺少最近动向时显示待确认原因并自动读取个人中心', async () => {
    const post = vi.fn(async () => ({ saved: false, message: '尚未读取到站点最近动向时间。' }));
    const wrapper = mount(RetentionDetail, {
      props: {
        api: { get: vi.fn(), put: vi.fn(), post },
        pluginId: 'SiteInsights',
        site: site('待确认站', 'pending', { reason: '', label: '待确认' }),
        config: baseConfig(),
        today,
        busy: false,
      },
    });
    try {
      await flushPromises();
      expect(wrapper.get('.ret-state').text()).toBe('待确认');
      expect(wrapper.text()).toContain('尚未读取到最近动向时间，请刷新站点数据。');
      expect(wrapper.text()).toContain('刷新站点数据后会重新读取最近动向。');
      expect(post).toHaveBeenCalledWith('plugin/SiteInsights/refresh-login', {
        site_id: '待确认站',
      });
      expect(wrapper.emitted('refresh')).toHaveLength(1);
    } finally {
      wrapper.unmount();
    }
  });
});
