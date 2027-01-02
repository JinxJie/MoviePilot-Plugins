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
function site(id: string, state: Retention['state'], elapsed = 5): Site {
  const label =
    state === 'exempt'
      ? '已保号'
      : state === 'pending'
        ? '待确认'
        : state === 'disabled'
          ? '已停用'
          : `未保号 · 距上次动向已过 ${elapsed} 天`;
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
      elapsed,
      threshold: 20,
      last: '2026-11-19',
      last_at: '2026-11-19 09:00:00',
      label,
      reason: '等级信息',
      source: '站点个人中心',
      revision: 'initial',
    },
  };
}
function detail() {
  const post = vi.fn(async (path: string) =>
    path.endsWith('/refresh-login')
      ? { saved: false, message: '未读取到站点最近动向。' }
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
    exempt_min_level: 'Power User',
    levels: ['Power User', 'Elite User', 'Torrent Master'],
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
    const s = site('1', 'exempt', 0);
    Object.assign(s.retention!, {
      revision: '',
      official,
      verified_at: '2026-12-11T12:30:00',
      policy_source: '自定义豁免',
      policy_note: '站规有变更',
      zero_warning: '请核实新户流量',
    });
    return s;
  }
  function render(s: Site, post = vi.fn(), day = today) {
    return mount(RetentionDetail, {
      props: {
        config,
        api: { get: vi.fn(), put: vi.fn(), post },
        pluginId: 'Clone',
        site: s,
        today: day,
        busy: false,
      },
    });
  }
  it('展示核验日期、保留账号等级与独立新户提醒，原文仅允许安全 HTTPS 链接', async () => {
    const s = monitored();
    const w = render(s);
    const list = mount(Directory, { props: { sites: [s], config, today, saving: false } });
    try {
      for (const text of [
        '自定义豁免',
        '45 天',
        'Power User',
        'Elite User',
        'Torrent Master',
        '7 天',
        '禁用',
        '仅浏览器',
        '存在冲突',
        '站规有变更',
        '2026-12-11',
        '请核实新户流量',
      ])
        expect(w.text()).toContain(text);
      expect(w.text()).not.toMatch(/封存/);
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
      expect(list.text()).toContain('已保号');
      expect(list.text()).not.toMatch(/剩余|到期/);
      await list.setProps({ config: settings({ privacy: true, retention: true }) });
      expect(list.text()).not.toContain('请核实新户流量');
    } finally {
      w.unmount();
      list.unmount();
    }
  });
  it('打开详情与跨日都不自动读取站规，仅手动刷新按钮请求', async () => {
    const s = monitored();
    s.retention!.verified_at = '';
    const post = vi.fn().mockResolvedValue({ saved: true, message: '已核验' });
    const w = render(s, post, '2026-12-21');
    try {
      await flushPromises();
      await w.setProps({ today: '2026-12-22' });
      await w.setProps({ today: '2026-12-28' });
      await flushPromises();
      expect(post).not.toHaveBeenCalled();
      await w.get('.ret-refresh-rules').trigger('click');
      await flushPromises();
      expect(post).toHaveBeenCalledWith('plugin/Clone/refresh-rules', { site_id: '1' });
      expect(post).toHaveBeenCalledTimes(1);
      expect(w.emitted('refresh')).toHaveLength(1);
    } finally {
      w.unmount();
    }
  });
  it('未保号站点打开详情自动读取个人中心，不自动采集站规', async () => {
    const s = site('1', 'pending');
    const post = vi.fn().mockResolvedValue({ saved: true, message: '已读取' });
    const w = render(s, post);
    try {
      await flushPromises();
      expect(post).toHaveBeenCalledTimes(1);
      expect(post).toHaveBeenCalledWith('plugin/Clone/refresh-login', { site_id: '1' });
    } finally {
      w.unmount();
    }
  });
  it('手动刷新站规完成会刷新快照，跨周与忙碌切换不会补发自动请求', async () => {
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
      await w.get('.ret-refresh-rules').trigger('click');
      await w.setProps({
        today: '2026-12-21',
        config: settings({ privacy: true, retention: true }),
      });
      expect(post).toHaveBeenCalledTimes(1);
      expect(w.get('.ret-refresh-rules').attributes('disabled')).toBeDefined();
      await w.setProps({ busy: true });
      finish({ saved: true, message: '私密手动消息' });
      await flushPromises();
      expect(w.emitted('refresh')).toHaveLength(1);
      expect(post).toHaveBeenCalledTimes(1);
      await w.setProps({ busy: false });
      await flushPromises();
      expect(post).toHaveBeenCalledTimes(1);
      expect(post).toHaveBeenLastCalledWith('plugin/Clone/refresh-rules', {
        site_id: '1',
      });
      expect(w.emitted('refresh')).toHaveLength(1);
      await w.setProps({ busy: true, site: { ...s } });
      await w.setProps({ busy: false });
      expect(post).toHaveBeenCalledTimes(1);
      expect(w.html()).not.toMatch(/私密|example.invalid|Power User/);
      await w.setProps({
        today: '2026-12-28',
        site: { ...s, retention: { ...s.retention!, verified_at: '2026-12-21' } },
      });
      await flushPromises();
      expect(post).toHaveBeenCalledTimes(1);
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
  it('手动刷新站规失败可重试，切到隐私模式不回显站规或接口消息', async () => {
    const s = monitored();
    s.retention!.verified_at = `${today}T08:00:00`;
    const post = vi
      .fn()
      .mockResolvedValueOnce({ saved: false, message: '私密消息' })
      .mockResolvedValue({ saved: true, message: '私密消息' });
    const w = render(s, post);
    try {
      const refresh = () => w.get('.ret-refresh-rules').trigger('click');
      expect(post).not.toHaveBeenCalled();
      await refresh();
      await flushPromises();
      expect(post).toHaveBeenCalledWith('plugin/Clone/refresh-rules', { site_id: '1' });
      expect(w.text()).toContain('私密消息');
      expect(w.emitted('refresh')).toHaveLength(1);
      await w.setProps({ config: settings({ privacy: true, retention: true }) });
      expect(w.html()).not.toMatch(
        /私密|帮助条款|新户流量|自定义豁免|2026-12-11|Power User|原文|站规有变更|example.invalid/,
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
      const button = w.get('.ret-refresh-rules');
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
        if (path.endsWith('/refresh')) return { started: false, running: false, message: '' };
        if (path.endsWith('/refresh-rules')) return { saved: true, message: '已重新采集' };
        if (failure === '网络失败') throw new Error('offline');
        return { saved: false, message: '未读取到站点最近动向。' };
      });
      const calls = (suffix: string) =>
        post.mock.calls.filter(([path]) => String(path).endsWith(suffix));
      const w = mount(AppPage, { props: { pluginId: 'Clone', api: { get, put: vi.fn(), post } } });
      try {
        await flushPromises();
        await w.get('.si-status .si-detail-action').trigger('click');
        await flushPromises();
        expect(calls('/refresh-login')).toHaveLength(1);
        expect(calls('/refresh-login')[0]).toEqual([
          'plugin/Clone/refresh-login',
          { site_id: '1' },
        ]);
        expect(snapshots).toBe(2);
        expect(w.text()).toContain('未读到有效站规');
        await w.get('.ret-refresh-rules').trigger('click');
        await flushPromises();
        expect(calls('/refresh-rules')).toHaveLength(1);
        expect(calls('/refresh-login')).toHaveLength(1);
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
  it('打开详情自动读取个人中心，成功后刷新并提示', async () => {
    const post = vi.fn(async (path: string) =>
      path.endsWith('/refresh-login')
        ? {
            saved: true,
            last_login: '2026-12-10',
            last_at: '2026-12-10 09:00:00',
            message: '已读取站点个人中心的最近动向。',
          }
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
    try {
      await flushPromises();
      expect(post).toHaveBeenCalledWith('plugin/SiteInsights/refresh-login', { site_id: '1' });
      expect(w.text()).toContain('已读取站点个人中心的最近动向');
      expect(w.emitted('refresh')).toHaveLength(1);
    } finally {
      w.unmount();
    }
  });
  it('隐私模式隐藏依据与链接，读取失败后可重试', async () => {
    const post = vi
      .fn()
      .mockResolvedValueOnce({ saved: false, message: '服务端私密消息' })
      .mockResolvedValue({ saved: true, message: '服务端私密消息' });
    const w = mount(RetentionDetail, {
      props: {
        config: settings({ retention: true, privacy: true }),
        api: { post, get: vi.fn(), put: vi.fn() },
        pluginId: 'SiteInsights',
        site: site('1', 'ok', 5),
        today,
        busy: false,
      },
    });
    try {
      await flushPromises();
      expect(w.find('a').exists()).toBe(false);
      expect(w.text()).not.toContain('服务端私密消息');
      expect(w.text()).toContain('未能读取个人中心，请稍后重试。');
      expect(w.emitted('refresh')).toHaveLength(1);
      await w
        .findAll('button')
        .find((button) => button.text() === '重新读取个人中心')!
        .trigger('click');
      await flushPromises();
      expect(w.text()).toContain('已读取站点个人中心。');
      expect(w.text()).not.toContain('服务端私密消息');
      expect(w.emitted('refresh')).toHaveLength(2);
    } finally {
      w.unmount();
    }
  });
  it('开启即跟随全局，保留旧站点停用设置，清除旧签到选项', async () => {
    const legacy = { enabled: false, days: 60, exempt: [], periods: {}, allow_signin: true };
    const w = mount(RetentionSettings, {
      attachTo: document.body,
      props: {
        config: settings({ retention_rules: { '1': legacy as never } }),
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
      retention_notify_days: 20,
      retention_community: false,
    });
    expect(w.text()).toContain('距上次动向达到该天数后发送保号提醒');
    expect(w.text()).toContain('签到成功不算登录');
    await w.get('[name=retention_notify_days]').setValue(0);
    expect(w.vm.collect()).toBeUndefined();
    await w.get('[name=retention_notify_days]').setValue(45);
    await w.get('[name=retention_community]').setValue(true);
    const result = w.vm.collect();
    expect(result).toMatchObject({
      retention_notify_days: 45,
      retention_community: true,
      retention_rules: { '1': { enabled: false, exempt: [] } },
    });
    expect(result?.retention_rules['2']).toBeUndefined();
    expect(result?.retention_rules['1']).not.toHaveProperty('allow_signin');
    await w.get('[name=retention]').setValue(false);
    expect(w.vm.collect()?.retention).toBe(false);
    w.unmount();
  });
  it('建议经确认才合并，保留未返回站点', async () => {
    const original = { enabled: true, exempt: ['VIP'] };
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
    try {
      const rules = w
        .findAll('.si-rkind')
        .find((block) => block.get('.si-rkind-title b').text() === '逐站保号规则')!;
      await rules.get('.si-rkind-trigger').trigger('click');
      await rules.get('.si-rule-head').trigger('click');
      await w.get('.suggestion button').trigger('click');
      expect(w.vm.collect()?.retention_rules['1'].exempt).toEqual(['VIP']);
      await w.get('.suggestion button').trigger('click');
      expect(w.vm.collect()).toMatchObject({
        retention_rules: {
          '1': { exempt: ['VIP', 'Master'] },
          '2': { enabled: true, exempt: ['VIP'] },
        },
      });
    } finally {
      w.unmount();
    }
  });
  it('总览与站点列表按阈值优先，待确认单列，关闭监控后没有空筛选', async () => {
    const sites = [
      site('1', 'pending'),
      site('2', 'overdue', 25),
      site('3', 'overdue', 21),
      site('4', 'ok', 3),
    ];
    const w = mount(SiteStatus, {
      props: { sites, today, api: { get: vi.fn(), put: vi.fn() }, pluginId: 'SiteInsights' },
    });
    try {
      await flushPromises();
      await w
        .findAll('.retention-summary button')
        .find((b) => b.text().startsWith('超过阈值'))!
        .trigger('click');
      const names = w.findAll('.status-site b').map((el) => el.text());
      expect(names).toEqual(['测试站2', '测试站3']);
      expect(w.text()).not.toContain('测试站1');
    } finally {
      w.unmount();
    }
    const list = mount(Directory, { props: { sites, config, today, saving: false } });
    try {
      await list.get('select[aria-label=筛选]').setValue('待确认');
      expect(list.findAll('article')).toHaveLength(1);
      expect(list.get('article').text()).toContain('测试站1');
      await list.get('select[aria-label=筛选]').setValue('未保号');
      expect(list.findAll('article')).toHaveLength(3);
      await list.setProps({ config: settings() });
      expect(list.get('.si-filters').text()).not.toContain('保号');
    } finally {
      list.unmount();
    }
  });
});
