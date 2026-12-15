import { flushPromises, mount } from '@vue/test-utils';
import { describe, expect, it, vi } from 'vitest';
import { settings, type Retention, type Site } from '../model';
import RetentionDetail from './RetentionDetail.vue';
import RetentionSettings from './RetentionSettings.vue';
import SiteStatus from './SiteStatus.vue';
import AppPage from './AppPage.vue';
import Directory from './Directory.vue';

const today = '2026-12-14';
const config = settings({ retention: true });
function site(id: string, state: Retention['state'], remaining: number | null = null): Site {
  return {
    id,
    name: `测试站${id}`,
    history: [],
    alerts: [],
    scarcity: [],
    username: '',
    level: '',
    joined: '',
    updated: '',
    icon: '',
    url: 'https://example.invalid/',
    retention: {
      state,
      remaining,
      revision: 'initial',
      days: 30,
      last: '',
      due: '',
      label: '',
      reason: '等级信息',
      source: '手动确认（私密来源）',
    },
  };
}
function detail() {
  const post = vi.fn(async (path: string) =>
    path.endsWith('/refresh-login')
      ? { saved: false, message: '未读取到个人中心日期，请手动补录。' }
      : { saved: true, message: '已记录' },
  );
  const wrapper = mount(RetentionDetail, {
    props: {
      config,
      api: { post, get: vi.fn(), put: vi.fn() },
      pluginId: 'SiteInsightsClone',
      site: site('1', 'pending'),
      today,
      busy: false,
    },
  });
  return { wrapper, post };
}

describe('官方站规', () => {
  const official = {
    normal_days: 45,
    parked_days: 90,
    exempt_min_level: 'Power User',
    parked_exempt_min_level: 'Elite User',
    zero_days: 7,
    action: '禁用',
    browser_only: true,
    conflict: true,
    sources: [
      'https://example.invalid/rules.php',
      'http://example.invalid',
      'javascript:alert(1)',
      'https://user:pwd@example.invalid/',
      'broken',
    ].map((url) => ({ title: '帮助条款', url, quotes: ['<img src=x>原文'] })),
  };
  function monitored() {
    const s = site('1', 'exempt');
    Object.assign(s.retention!, {
      revision: '',
      official,
      verified_at: '2026-12-11T12:30:00',
      parked: null,
      policy_source: '自定义豁免',
      policy_note: '站规有变更',
      zero_warning: '请核实新户流量',
    });
    return s;
  }
  function render(s: Site, post = vi.fn()) {
    return mount(RetentionDetail, {
      props: {
        config,
        api: { get: vi.fn(), put: vi.fn(), post },
        pluginId: 'Clone',
        site: s,
        today,
        busy: false,
      },
    });
  }
  it('展示核验日期、实际规则与独立新户提醒，原文仅允许安全 HTTPS 链接', async () => {
    const s = monitored();
    const w = render(s);
    const list = mount(Directory, { props: { sites: [s], config, today, saving: false } });
    try {
      for (const text of [
        '自定义豁免',
        '实际周期30 天',
        '封存状态未知',
        '45 天',
        '90 天',
        'Power User',
        'Elite User',
        '7 天',
        '禁用',
        '仅浏览器',
        '存在冲突',
        '站规有变更',
        '2026-12-11',
        '请核实新户流量',
      ])
        expect(w.text()).toContain(text);
      expect(w.get('details').attributes('open')).toBeUndefined();
      expect(w.get('details').text()).toContain('<img src=x>原文');
      expect(w.find('details img').exists()).toBe(false);
      expect(w.findAll('details a')).toHaveLength(1);
      expect(w.get('details a').attributes()).toMatchObject({
        href: official.sources[0].url,
        target: '_blank',
        rel: 'noopener noreferrer',
      });
      expect(list.text()).toContain('请核实新户流量');
      for (const parked of [true, false]) {
        await w.setProps({ site: { ...s, retention: { ...s.retention!, parked } } });
        expect(w.text()).toContain(parked ? '已封存' : '未封存');
      }
      await list.setProps({ config: settings({ privacy: true, retention: true }) });
      expect(list.text()).not.toContain('请核实新户流量');
    } finally {
      w.unmount();
      list.unmount();
    }
  });
  it.each(['pending', 'exempt'] as const)(
    '无账号或免登录（%s）当天未核验时自动采集一次，手动刷新不带自动标志',
    async (state) => {
      const s = monitored();
      s.retention!.state = state;
      if (state === 'pending') s.retention!.verified_at = '';
      const post = vi.fn().mockResolvedValue({ saved: true, message: '已核验' });
      const w = render(s, post);
      try {
        await flushPromises();
        expect(post).toHaveBeenCalledWith('plugin/Clone/refresh-rules', {
          site_id: '1',
          automatic: true,
        });
        expect(w.emitted('refresh')).toHaveLength(1);
        await w.setProps({ site: { ...s, retention: { ...s.retention!, verified_at: today } } });
        await flushPromises();
        expect(post).toHaveBeenCalledTimes(1);
        await w.get('.retention-official button').trigger('click');
        await flushPromises();
        expect(post).toHaveBeenLastCalledWith('plugin/Clone/refresh-rules', { site_id: '1' });
        expect(post).toHaveBeenCalledTimes(2);
      } finally {
        w.unmount();
      }
    },
  );
  it('跨日等手动站规请求完成再补核验，快照回读和忙碌切换不会重复触发', async () => {
    const s = monitored();
    s.retention!.verified_at = today;
    let finish!: (value: unknown) => void;
    const post = vi
      .fn()
      .mockReturnValueOnce(
        new Promise((done) => {
          finish = done;
        }),
      )
      .mockResolvedValue({ saved: false, message: '私密失败信息' });
    const w = render(s, post);
    try {
      await w.get('.retention-official button').trigger('click');
      await w.setProps({
        today: '2026-12-15',
        config: settings({ privacy: true, retention: true }),
      });
      expect(post).toHaveBeenCalledTimes(1);
      expect(w.get('.retention-official button').attributes('disabled')).toBeDefined();
      await w.setProps({ busy: true });
      finish({ saved: true, message: '私密手动消息' });
      await flushPromises();
      expect(w.emitted('refresh')).toHaveLength(1);
      expect(post).toHaveBeenCalledTimes(1);
      await w.setProps({ busy: false });
      await flushPromises();
      expect(post).toHaveBeenLastCalledWith('plugin/Clone/refresh-rules', {
        site_id: '1',
        automatic: true,
      });
      await w.setProps({ busy: true, site: { ...s } });
      await w.setProps({ busy: false });
      expect(post).toHaveBeenCalledTimes(2);
      expect(w.html()).not.toMatch(/私密|example.invalid|Power User/);
      await w.setProps({
        today: '2026-12-16',
        site: { ...s, retention: { ...s.retention!, verified_at: '2026-12-16' } },
      });
      expect(post).toHaveBeenCalledTimes(2);
    } finally {
      w.unmount();
    }
  });
  it('个人中心跨日补读一次，修订号改变不会触发第二次', async () => {
    const { wrapper: w, post } = detail();
    try {
      await flushPromises();
      await w.setProps({ today: '2026-12-15', busy: true });
      expect(post).toHaveBeenCalledTimes(1);
      await w.setProps({ busy: false });
      await flushPromises();
      const s = site('1', 'pending');
      s.retention!.revision = 'new';
      await w.setProps({ site: s });
      expect(post).toHaveBeenCalledTimes(2);
      expect(post).toHaveBeenLastCalledWith('plugin/SiteInsightsClone/refresh-login', {
        site_id: '1',
      });
      expect(w.emitted('refresh')).toHaveLength(2);
    } finally {
      w.unmount();
    }
  });
  it('无账号也可手动刷新，失败可重试，切到隐私模式不回显站规或接口消息', async () => {
    const s = monitored();
    s.retention!.state = 'pending';
    s.retention!.verified_at = `${today}T08:00:00`;
    const post = vi
      .fn()
      .mockResolvedValueOnce({ saved: false, message: '私密消息' })
      .mockResolvedValue({ saved: true, message: '私密消息' });
    const w = render(s, post);
    try {
      const refresh = () => w.get('.retention-official button').trigger('click');
      expect(post).not.toHaveBeenCalled();
      await refresh();
      await flushPromises();
      expect(post).toHaveBeenCalledWith('plugin/Clone/refresh-rules', { site_id: '1' });
      expect(w.text()).toContain('私密消息');
      expect(w.emitted('refresh')).toHaveLength(1);
      await w.setProps({ config: settings({ privacy: true, retention: true }) });
      expect(w.html()).not.toMatch(
        /私密|帮助条款|新户流量|封存状态|自定义豁免|2026-12-11|Power User|原文|站规有变更|example.invalid/,
      );
      await refresh();
      await flushPromises();
      expect(w.text()).toContain('已更新站规');
      expect(w.text()).not.toContain('私密消息');
      expect(w.emitted('refresh')).toHaveLength(2);
    } finally {
      w.unmount();
    }
  });
  it('读取时锁定按钮，切换实例后忽略旧规则结果，停用站点无刷新入口', async () => {
    let resolve!: (response: unknown) => void;
    const post = vi.fn(
      () =>
        new Promise((done) => {
          resolve = done;
        }),
    );
    const s = monitored();
    s.retention!.verified_at = today;
    const w = render(s, post);
    try {
      expect(post).not.toHaveBeenCalled();
      const button = w.get('.retention-official button');
      await button.trigger('click');
      expect(button.attributes('disabled')).toBeDefined();
      await button.trigger('click');
      expect(post).toHaveBeenCalledTimes(1);
      await w.setProps({ pluginId: 'Next', site: site('2', 'disabled') });
      resolve({ saved: true, message: '旧规则' });
      await flushPromises();
      expect(w.text()).not.toMatch(/旧规则|重新获取规则/);
      expect(w.emitted('refresh')).toBeUndefined();
    } finally {
      w.unmount();
    }
  });
  it.each(['业务失败', '网络失败'])(
    '个人中心%s后只回读一次快照，手动刷新站规不重复读取登录',
    async (failure) => {
      let snapshots = 0;
      const get = vi.fn(async (path: string) => {
        if (path.endsWith('/preferences')) return config;
        if (!path.includes('/snapshot?')) return {};
        const s = site('1', 'pending');
        s.retention!.revision = `rev-${++snapshots}`;
        if (snapshots === 2) s.retention!.policy_note = '未读到有效站规';
        if (snapshots === 3) s.retention!.official = official;
        return { today, sites: [s] };
      });
      const post = vi.fn(async (path: string) => {
        if (path.endsWith('/refresh-rules')) return { saved: true, message: '已重新采集' };
        if (failure === '网络失败') throw new Error('offline');
        return { saved: false, message: '未读取到登录日期' };
      });
      const w = mount(AppPage, { props: { pluginId: 'Clone', api: { get, put: vi.fn(), post } } });
      try {
        await flushPromises();
        await w.get('.si-status .si-detail-action').trigger('click');
        await flushPromises();
        expect(post).toHaveBeenCalledTimes(1);
        expect(post).toHaveBeenCalledWith('plugin/Clone/refresh-login', { site_id: '1' });
        expect(snapshots).toBe(2);
        expect(w.text()).toContain('未读到有效站规');
        await w.get('.retention-official button').trigger('click');
        await flushPromises();
        expect(post).toHaveBeenCalledTimes(2);
        expect(snapshots).toBe(3);
        expect(w.text()).toContain('已重新采集');
        expect(w.text()).toContain('帮助条款');
        expect(w.text()).not.toContain('未读到有效站规');
      } finally {
        w.unmount();
      }
    },
  );
});

describe('逐站保号', () => {
  it('补录日期须二次确认，修改日期或账号后重新确认，成功才刷新', async () => {
    const { wrapper: w, post } = detail();
    await flushPromises();
    expect(w.emitted('refresh')).toHaveLength(1);
    const manual = () => w.findAll('button').find((button) => button.text().includes('确认这一'))!;
    const date = w.get('input[type=date]');
    await date.setValue('2026-12-15');
    expect(manual().attributes('disabled')).toBeDefined();
    await date.setValue('2026-12-12');
    await manual().trigger('click');
    expect(w.text()).toContain('确认并刷新');
    await date.setValue('2026-12-13');
    expect(w.text()).not.toContain('确认并刷新');
    await manual().trigger('click');
    const updated = site('1', 'pending');
    updated.retention!.revision = 'updated';
    await w.setProps({ site: updated });
    expect(w.text()).not.toContain('确认并刷新');
    await manual().trigger('click');
    expect(
      post.mock.calls.filter(([path]) => String(path).endsWith('/confirm-login')),
    ).toHaveLength(0);
    await w
      .findAll('button')
      .find((button) => button.text().includes('确认并刷新'))!
      .trigger('click');
    await flushPromises();
    expect(post).toHaveBeenCalledWith('plugin/SiteInsightsClone/confirm-login', {
      site_id: '1',
      day: '2026-12-13',
      revision: 'updated',
    });
    expect(w.emitted('refresh')).toHaveLength(2);
    w.unmount();
  });
  it('打开详情自动读取个人中心，成功后刷新并提示', async () => {
    const post = vi.fn(async (path: string) =>
      path.endsWith('/refresh-login')
        ? { saved: true, last_login: '2026-12-10', message: '已读取站点个人中心的最近登录日期。' }
        : { saved: false, message: '未读取' },
    );
    const w = mount(RetentionDetail, {
      props: {
        config,
        api: { post, get: vi.fn(), put: vi.fn() },
        pluginId: 'SiteInsights',
        site: site('1', 'pending'),
        today,
        busy: false,
      },
    });
    await flushPromises();
    expect(post).toHaveBeenCalledWith('plugin/SiteInsights/refresh-login', { site_id: '1' });
    expect(w.text()).toContain('已读取站点个人中心的最近登录日期');
    expect(w.emitted('refresh')).toHaveLength(1);
    w.unmount();
  });
  it('隐私模式隐藏依据与链接，提交失败可重试', async () => {
    const { wrapper: w, post } = detail();
    await flushPromises();
    await w.setProps({ config: settings({ retention: true, privacy: true }) });
    expect(w.find('a').exists()).toBe(false);
    expect(w.text()).not.toMatch(/等级信息|手动确认（私密来源）/);
    post.mockImplementation(async (path: string) =>
      path.endsWith('/refresh-login')
        ? { saved: false, message: '未读取' }
        : { saved: false, message: '请刷新后重试' },
    );
    const manual = () => w.findAll('button').find((button) => button.text().includes('确认这一'))!;
    await manual().trigger('click');
    await w
      .findAll('button')
      .find((button) => button.text().includes('确认并刷新'))!
      .trigger('click');
    await flushPromises();
    expect(w.findAll('[role=status]').some((node) => node.text().includes('请刷新后重试'))).toBe(
      true,
    );
    expect(w.emitted('refresh')).toHaveLength(1);
    const retry = w.findAll('button').find((button) => button.text().includes('确认并刷新'))!;
    expect(retry.attributes('disabled')).toBeUndefined();
    await w
      .findAll('button')
      .find((button) => button.text() === '取消')!
      .trigger('click');
    expect(manual().attributes('disabled')).toBeUndefined();
    w.unmount();
  });
  it('开启即跟随全局，保留旧站点停用设置，清除旧签到选项', async () => {
    const legacy = { enabled: false, days: 60, exempt: [], periods: {}, allow_signin: true };
    const w = mount(RetentionSettings, {
      attachTo: document.body,
      props: {
        config: settings({ retention_rules: { '1': legacy } }),
        failed: false,
        sites: [
          { id: '1', name: '甲' },
          { id: '2', name: '乙' },
        ],
      },
    });
    expect(w.get('fieldset').isVisible()).toBe(false);
    expect(w.find('[name=allow_signin]').exists()).toBe(false);
    await w.get('[name=retention]').setValue(true);
    expect(w.get('fieldset').isVisible()).toBe(true);
    expect(w.vm.collect()).toMatchObject({
      retention: true,
      retention_notify: false,
      retention_period: 30,
      retention_community: false,
    });
    expect(w.text()).toContain('跟随全局');
    expect(w.text()).toContain('签到成功不算登录');
    await w.get('[name=retention_period]').setValue(0);
    expect(w.vm.collect()).toBeUndefined();
    await w.get('[name=retention_period]').setValue(45);
    await w.get('[name=retention_community]').setValue(true);
    const result = w.vm.collect();
    expect(result).toMatchObject({
      retention_period: 45,
      retention_community: true,
      retention_rules: { '1': { enabled: false, days: 60 } },
    });
    expect(result?.retention_rules['2']).toBeUndefined();
    expect(result?.retention_rules['1']).not.toHaveProperty('allow_signin');
    await w.get('[name=retention]').setValue(false);
    expect(w.vm.collect()?.retention).toBe(false);
    w.unmount();
  });
  it('建议经确认才合并，保留未返回站点，拒绝同名等级的冲突周期', async () => {
    const original = {
      enabled: true,
      days: 30,
      periods: { 'Power User': 60 },
      exempt: ['VIP'],
    };
    const w = mount(RetentionSettings, {
      props: {
        config: settings({ retention: true, retention_rules: { '1': original, '2': original } }),
        failed: false,
        sites: [
          {
            id: '1',
            name: '测试站',
            suggestion: { definition: 'demo.ts', levels: ['VIP', 'Master'] },
          },
        ],
      },
    });
    await w.get('input[name=retention_days]').setValue('1,7，3 7');
    await w.get('.suggestion button').trigger('click');
    expect(w.vm.collect()?.retention_rules['1'].exempt).toEqual(['VIP']);
    await w.get('.suggestion button').trigger('click');
    expect(w.vm.collect()).toMatchObject({
      retention_days: [7, 3, 1],
      retention_rules: { '1': { exempt: ['VIP', 'Master'] }, '2': original },
    });
    await w
      .findAll('button')
      .find((b) => b.text() === '添加等级')!
      .trigger('click');
    const inputs = w.findAll('.period-inputs');
    await inputs[1].get('input[type=text]').setValue('power   USER');
    await inputs[1].get('input[type=number]').setValue(12);
    expect(w.vm.collect()).toBeUndefined();
    w.unmount();
  });
  it('总览与站点列表临期优先，待确认单列，关闭监控后没有空筛选', async () => {
    const sites = [
      site('1', 'pending'),
      site('2', 'soon', 5),
      site('3', 'overdue', -2),
      site('4', 'soon', 1),
    ];
    const w = mount(SiteStatus, {
      props: { sites, today, api: { get: vi.fn(), put: vi.fn() }, pluginId: 'SiteInsights' },
    });
    await w.get('select').setValue('urgent');
    expect(w.text()).not.toContain('测试站1');
    expect(w.text()).toMatch(/测试站3.*测试站4.*测试站2/);
    w.unmount();
    const list = mount(Directory, { props: { sites, config, today, saving: false } });
    await list.get('select[aria-label=筛选]').setValue('保号待确认');
    expect(list.findAll('article')).toHaveLength(1);
    expect(list.get('article').text()).toContain('测试站1');
    await list.setProps({ config: settings() });
    expect(list.get('.si-filters').text()).not.toContain('保号');
    list.unmount();
  });
});
