import { flushPromises, mount } from '@vue/test-utils';
import { describe, expect, it, vi } from 'vitest';
import RetentionDetail from './RetentionDetail.vue';
import RetentionSettings from './RetentionSettings.vue';
import SiteStatus from './SiteStatus.vue';
import { settings, type Config, type Entry, type Retention, type Site } from '../model';

const today = '2026-12-14';
function retention(state: Retention['state'], extra = {}) {
  return {
    state,
    days: 30,
    remaining: state === 'overdue' ? -2 : 5,
    last: '2026-11-14',
    due: '2026-12-15',
    source: '站规',
    reason: '按当前规则判定',
    revision: state === 'pending' ? '' : 'r1',
    label: state === 'overdue' ? '已逾期' : '正常',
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
    retention_days: [7, 3, 1],
    ...overrides,
  });
}

describe('保号总览和配置', () => {
  it('按保号状态统计筛选并将逾期、今日和临期排在前面', async () => {
    const sites = [
      site('正常站', 'ok'),
      site('逾期站', 'overdue'),
      site('临期站', 'soon'),
      site('今日站', 'today'),
      site('豁免站', 'exempt'),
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
      expect(wrapper.get('.retention-filter').text()).toContain('保号需关注 3 站');
      const rows = () =>
        wrapper.findAll('.status-row').filter((row) => !row.classes('status-head'));
      expect(rows()[0].text()).toContain('逾期站');
      expect(rows()[1].text()).toContain('今日站');
      expect(rows()[2].text()).toContain('临期站');
      await wrapper.get('select[aria-label="保号筛选"]').setValue('urgent');
      expect(rows()).toHaveLength(3);
      await wrapper.get('select[aria-label="保号筛选"]').setValue('ok');
      expect(rows()).toHaveLength(1);
      expect(rows()[0].text()).toContain('正常站');
    } finally {
      wrapper.unmount();
    }
  });

  it('确认采用社区建议后将等级复制到豁免列表，并校验周期边界', async () => {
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
              days: 30,
              exempt: ['User'],
              periods: {},
            },
          },
        }),
        sites: [entry],
        failed: false,
      },
    });
    try {
      await flushPromises();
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
      expect(collect?.retention_days).toEqual([7, 3, 1]);
      await wrapper.get('input[name="rule_days"]').setValue('3651');
      expect(wrapper.vm.collect()).toBeUndefined();
      await flushPromises();
      expect(wrapper.get('[role="alert"]').text()).toContain('3650');
    } finally {
      wrapper.unmount();
    }
  });
});

describe('保号详情', () => {
  it('显示实际周期、来源和豁免等级，并按确认日期提交后刷新', async () => {
    const post = vi.fn(async (path: string) =>
      path.endsWith('/refresh-login')
        ? { saved: false, message: '未读取到个人中心日期，请手动补录。' }
        : { success: true, data: { saved: true, message: '已保存' } },
    );
    const wrapper = mount(RetentionDetail, {
      props: {
        api: { get: vi.fn(), put: vi.fn(), post },
        pluginId: 'SiteInsights',
        site: site('海湾', 'pending', { revision: 'r2', source: '站规-海湾', days: 45 }),
        config: baseConfig({
          retention_rules: {
            海湾: {
              enabled: true,
              days: 60,
              exempt: ['Power User'],
              periods: {},
            },
          },
        }),
        today,
        busy: false,
      },
    });
    try {
      await flushPromises();
      expect(wrapper.text()).toContain('实际周期');
      expect(wrapper.text()).toContain('45 天');
      expect(wrapper.text()).toContain('站规-海湾');
      expect(wrapper.text()).toContain('Power User');
      await wrapper.get('input[type="date"]').setValue('2026-12-13');
      expect((wrapper.get('input[type="date"]').element as HTMLInputElement).value).toBe(
        '2026-12-13',
      );
      await wrapper
        .findAll('button')
        .find((button) => button.text().includes('确认这一天'))!
        .trigger('click');
      await wrapper
        .findAll('button')
        .find((button) => button.text().includes('确认并刷新'))!
        .trigger('click');
      await flushPromises();
      expect(post).toHaveBeenCalledWith('plugin/SiteInsights/confirm-login', {
        site_id: '海湾',
        day: '2026-12-13',
        revision: 'r2',
      });
      expect(wrapper.emitted('refresh')).toHaveLength(2);
    } finally {
      wrapper.unmount();
    }
  });

  it('隐私模式不展示来源、等级和站点链接，停用状态不显示等待刷新提示', () => {
    const wrapper = mount(RetentionDetail, {
      props: {
        api: { get: vi.fn(), put: vi.fn() },
        pluginId: 'SiteInsights',
        site: site('私密站', 'disabled', {
          source: 'secret-source',
          reason: 'secret-reason',
          revision: '',
        }),
        config: baseConfig({
          privacy: true,
          retention_rules: {
            私密站: {
              enabled: false,
              days: null,
              exempt: ['VIP'],
              periods: {},
            },
          },
        }),
        today,
        busy: false,
      },
    });
    expect(wrapper.text()).not.toContain('secret-source');
    expect(wrapper.text()).not.toContain('secret-reason');
    expect(wrapper.text()).not.toContain('VIP');
    expect(wrapper.find('.retention-home').exists()).toBe(false);
    expect(wrapper.text()).not.toContain('等待下一次数据刷新');
    wrapper.unmount();
  });

  it('切换实例后重置日期，忽略旧提交，站点链接只使用首页', async () => {
    let resolveManual!: (value: unknown) => void;
    const post = vi.fn((path: string) =>
      path.endsWith('/refresh-login')
        ? Promise.resolve({ saved: false, message: '未读取' })
        : new Promise<unknown>((done) => {
            resolveManual = done;
          }),
    );
    const wrapper = mount(RetentionDetail, {
      props: {
        api: { get: vi.fn(), put: vi.fn(), post },
        pluginId: 'Demo',
        today,
        busy: false,
        config: baseConfig(),
        site: { ...site('A', 'soon'), url: 'https://a.invalid/path?q=1' },
      },
    });
    try {
      await flushPromises();
      expect(wrapper.get('a').attributes('href')).toBe('https://a.invalid/');
      const date = wrapper.get<HTMLInputElement>('input[type=date]');
      await date.setValue('2026-12-12');
      await wrapper
        .findAll('button')
        .find((button) => button.text().includes('确认这一'))!
        .trigger('click');
      await wrapper
        .findAll('button')
        .find((button) => button.text().includes('确认并刷新'))!
        .trigger('click');
      expect(
        post.mock.calls.filter(([path]) => String(path).endsWith('/confirm-login')),
      ).toHaveLength(1);
      await wrapper.setProps({ pluginId: 'Clone', site: { ...site('B', 'soon'), url: 'broken' } });
      resolveManual({ saved: true, message: '旧实例' });
      await flushPromises();
      expect(date.element.value).toBe(today);
      expect(wrapper.find('a').exists()).toBe(false);
      expect(wrapper.text()).not.toMatch(/旧实例|确认并刷新/);
      // 两次进入站点各回读一次，迟到的手动提交不能触发第三次刷新。
      expect(wrapper.emitted('refresh')).toHaveLength(2);
    } finally {
      wrapper.unmount();
    }
  });

  it('只有无 revision 的待确认状态显示等待刷新提示', () => {
    const wrapper = mount(RetentionDetail, {
      props: {
        api: { get: vi.fn(), put: vi.fn() },
        pluginId: 'SiteInsights',
        site: site('待确认站', 'pending', { revision: '' }),
        config: baseConfig(),
        today,
        busy: false,
      },
    });
    expect(wrapper.text()).toContain('等待下一次数据刷新');
    wrapper.unmount();
  });
});
