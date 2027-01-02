import { flushPromises, mount } from '@vue/test-utils';
import { describe, expect, it, vi } from 'vitest';
import Config from './Config.vue';
import { settings } from '../model';

function render(valid = true) {
  const get = vi.fn(async (path: string) =>
    path.endsWith('/directory') ? { sites: [] } : { valid },
  );
  const w = mount(Config, {
    props: {
      pluginId: 'SiteInsights',
      api: { get, put: vi.fn() },
      initialConfig: {
        enabled: true,
        daily: true,
        cron: '5 8 * * *',
        top_n: 7,
      },
    },
  });
  return { w, get };
}

describe('统计报告', () => {
  it('校验并保存五段 Cron，通知跟随系统设置', async () => {
    expect(settings()).toMatchObject({
      enabled: false,
      notify: true,
      daily: true,
      cron: '0 */12 * * *',
    });
    expect(settings({ notify: false, daily: false })).toMatchObject({
      notify: false,
      daily: false,
    });
    const { w, get } = render();
    try {
      expect((w.get('input[name=cron]').element as HTMLInputElement).value).toBe('5 8 * * *');
      await w.get('input[name=cron]').setValue('*/15  8-18 * * mon-fri');
      await w.get('form').trigger('submit');
      await flushPromises();
      expect(get).toHaveBeenCalledWith(
        'plugin/SiteInsights/check-cron?cron=' + encodeURIComponent('*/15 8-18 * * mon-fri'),
      );
      const config = w.emitted('save')?.[0][0];
      expect(config).toMatchObject({
        cron: '*/15 8-18 * * mon-fri',
        notify: true,
        top_n: 7,
      });
      expect(Object.keys(config as object).sort()).toEqual(Object.keys(settings()).sort());
      expect(w.text()).toContain('跟随 MoviePilot');
    } finally {
      w.unmount();
    }
  });
  it('settings 为三类报告补齐默认汇报项目并规范化旧配置', () => {
    const all = ['summary', 'traffic', 'signin', 'online', 'bonus'];
    expect(settings().report_items).toEqual({ daily: all, weekly: all, monthly: all });
    expect(settings({ daily: true }).report_items).toEqual({
      daily: all,
      weekly: all,
      monthly: all,
    });
    const partial = settings({
      report_items: { daily: ['bonus', 'summary', 'unknown'], weekly: [] } as never,
    });
    expect(partial.report_items).toEqual({
      daily: ['summary', 'bonus'],
      weekly: [],
      monthly: all,
    });
    const malformed = settings({ report_items: { daily: 'summary', monthly: [] } as never });
    expect(malformed.report_items).toEqual({
      daily: all,
      weekly: all,
      monthly: [],
    });
  });
  it('站庆倒计时提醒为独立设置块，默认提前 7 天与每天 09:00，可开关、校验并保存', async () => {
    expect(settings()).toMatchObject({
      anniversary_notify: false,
      anniversary_days: 7,
      anniversary_cron: '0 9 * * *',
    });
    const { w, get } = render();
    try {
      const cards = w.findAll('.si-report-sections .si-card');
      expect(cards).toHaveLength(3);
      expect(cards[0].text()).toContain('定时报告');
      expect(cards[0].text()).toContain('报告发送时间（定时表达式）');
      expect(cards[1].text()).toContain('站庆倒计时提醒');
      expect(cards[1].text()).toContain('站庆提醒时间（定时表达式）');
      expect(cards[1].text()).not.toContain('每日统计');
      expect(cards[2].text()).toContain('系统健康检查');
      const block = w.get('.si-anniversary-config');
      const notify = block.get<HTMLInputElement>('input[name=anniversary_notify]');
      const days = block.get<HTMLInputElement>('input[name=anniversary_days]');
      const cron = block.get<HTMLInputElement>('input[name=anniversary_cron]');
      expect(notify.element.checked).toBe(false);
      expect(days.element.value).toBe('7');
      expect(days.element.disabled).toBe(true);
      expect(cron.element.value).toBe('0 9 * * *');
      expect(cron.element.disabled).toBe(true);
      await notify.setValue(true);
      expect(days.element.disabled).toBe(false);
      expect(cron.element.disabled).toBe(false);
      await days.setValue('0');
      await w.get('form').trigger('submit');
      expect(w.text()).toContain('站庆提醒天数请填写 1 至 365 的整数');
      expect(w.emitted('save')).toBeUndefined();
      await days.setValue('10');
      await cron.setValue('30  20 * * *');
      await w.get('form').trigger('submit');
      await flushPromises();
      expect(get).toHaveBeenCalledWith(
        'plugin/SiteInsights/check-cron?cron=' + encodeURIComponent('30 20 * * *'),
      );
      const config = w.emitted('save')?.[0][0];
      expect(config).toMatchObject({
        anniversary_notify: true,
        anniversary_days: 10,
        anniversary_cron: '30 20 * * *',
      });
    } finally {
      w.unmount();
    }
  });
  it('三类报告各有独立二级菜单，可展开并自由勾选汇报项目', async () => {
    const { w } = render();
    try {
      await w.get('nav[aria-label="设置分页"]').findAll('button')[5].trigger('click');
      const kinds = w.findAll('.si-report-kinds .si-rkind');
      expect(kinds).toHaveLength(3);
      expect(kinds.map((card) => card.get('.si-rkind-title b').text())).toEqual([
        '每日统计',
        '每周一汇报上周',
        '每月首日汇报上月',
      ]);
      const [daily, weekly, monthly] = kinds;
      for (const card of kinds) {
        expect(card.get('.si-rkind-trigger').attributes('aria-expanded')).toBe('false');
        expect(card.get('.si-rkind-trigger-count').text()).toBe('5/5');
        expect(card.get('.si-rkind-trigger-sum').text()).toBe('概览 · 流量 · 签到 · 在线 · 魔力');
      }
      await daily.get('.si-rkind-trigger').trigger('click');
      expect(daily.classes()).toContain('is-open');
      expect(daily.get('.si-rkind-trigger').attributes('aria-expanded')).toBe('true');
      const items = daily.findAll('.si-ir-item');
      expect(items).toHaveLength(5);
      expect(items.map((item) => item.get('.si-ir-text b').text())).toEqual([
        '累计概览',
        '流量明细',
        '签到状态',
        '站点在线',
        '魔力排行',
      ]);
      expect(items.every((item) => (item.get('input').element as HTMLInputElement).checked)).toBe(
        true,
      );
      expect((daily.findAll('.si-ir-tools button')[0].element as HTMLButtonElement).disabled).toBe(
        true,
      );

      await weekly.get('.si-rkind-trigger').trigger('click');
      await weekly.findAll('.si-ir-item input')[1].setValue(false);
      await weekly.findAll('.si-ir-item input')[4].setValue(false);
      expect(weekly.get('.si-rkind-trigger-sum').text()).toBe('概览 · 签到 · 在线');
      expect(weekly.get('.si-rkind-trigger-count').text()).toBe('3/5');
      expect(weekly.findAll('.si-ir-item.is-picked')).toHaveLength(3);
      expect(daily.findAll('.si-ir-item.is-picked')).toHaveLength(5);
      expect(monthly.findAll('.si-ir-item.is-picked')).toHaveLength(5);

      await w.get('form').trigger('submit');
      await flushPromises();
      expect(w.emitted('save')?.[0][0]).toMatchObject({
        report_items: {
          daily: ['summary', 'traffic', 'signin', 'online', 'bonus'],
          weekly: ['summary', 'signin', 'online'],
          monthly: ['summary', 'traffic', 'signin', 'online', 'bonus'],
        },
      });
    } finally {
      w.unmount();
    }
  });

  it('启用中的报告清空全部项目时阻止保存，关闭该报告后可保存', async () => {
    const get = vi.fn(async (path: string) =>
      path.endsWith('/directory') ? { sites: [] } : { valid: true },
    );
    const w = mount(Config, {
      props: {
        pluginId: 'SiteInsights',
        api: { get, put: vi.fn() },
        initialConfig: {
          enabled: true,
          daily: true,
          weekly: true,
          monthly: true,
          cron: '5 8 * * *',
        },
      },
    });
    try {
      await flushPromises();
      const daily = w.findAll('.si-report-kinds .si-rkind')[0];
      await daily.get('.si-rkind-trigger').trigger('click');
      const [selectAll, clear] = daily.findAll('.si-ir-tools button');
      await clear.trigger('click');
      expect(daily.classes()).toContain('is-invalid');
      expect(daily.get('.si-rkind-trigger-count').text()).toBe('0/5');
      expect(daily.get('.si-rkind-trigger-sum').text()).toBe('未选择项目');
      expect(daily.get('.si-ir-err').text()).toBe('至少保留 1 项，否则日报不会发送');
      await w.get('form').trigger('submit');
      await flushPromises();
      expect(w.emitted('save')).toBeUndefined();
      expect(get).not.toHaveBeenCalledWith(expect.stringContaining('check-cron'));

      await selectAll.trigger('click');
      expect(daily.find('.si-ir-err').exists()).toBe(false);
      expect(daily.findAll('.si-ir-item.is-picked')).toHaveLength(5);

      await clear.trigger('click');
      const dailySwitch = daily.get('.si-rkind-head input[type="checkbox"]');
      await dailySwitch.setValue(false);
      expect(daily.classes()).toContain('is-off');
      expect(daily.find('.si-ir-err').exists()).toBe(false);
      await w.get('form').trigger('submit');
      await flushPromises();
      expect(w.emitted('save')?.[0][0]).toMatchObject({
        daily: false,
        report_items: { daily: [] },
      });
    } finally {
      w.unmount();
    }
  });
  it('默认周期提供当天、7 天、30 天、一年磁贴并可切换保存', async () => {
    const { w } = render();
    try {
      const grid = w.get('.si-period-grid');
      const buttons = grid.findAll('button');
      expect(buttons.map((b) => b.get('span').text())).toEqual(['当天', '7 天', '30 天', '一年']);
      expect(buttons.map((b) => b.attributes('aria-pressed'))).toEqual([
        'false',
        'true',
        'false',
        'false',
      ]);
      await buttons[2].trigger('click');
      expect(buttons[2].classes()).toContain('active');
      await w.get('form').trigger('submit');
      await flushPromises();
      expect(w.emitted('save')?.[0][0]).toMatchObject({ days: 30 });
    } finally {
      w.unmount();
    }
  });
  it('自动刷新间隔默认 60 分钟并校验范围', async () => {
    const { w } = render();
    try {
      const input = w.get<HTMLInputElement>('input[name=refresh_interval_minutes]');
      expect(input.element.value).toBe('60');
      expect(w.text()).toContain('后台定时刷新站点数据的间隔');
      const proxySwitch = w.get<HTMLInputElement>('input[name=use_system_proxy]');
      expect(proxySwitch.element.checked).toBe(false);
      await input.setValue('0');
      await w.get('form').trigger('submit');
      await flushPromises();
      expect(w.emitted('save')).toBeUndefined();
      expect(w.text()).toContain('1 至 1440');
      await input.setValue('15');
      await proxySwitch.setValue(true);
      await w.get('form').trigger('submit');
      await flushPromises();
      expect(w.emitted('save')?.[0][0]).toMatchObject({
        refresh_interval_minutes: 15,
        use_system_proxy: true,
      });
    } finally {
      w.unmount();
    }
  });
  it('设置分组作为固定子页导航，切换不卸载配置项', async () => {
    const { w } = render();
    try {
      const nav = w.get('nav[aria-label="设置分页"]');
      expect(nav.findAll('button').map((b) => b.text())).toEqual([
        '外观与显示',
        '统计范围',
        '站点监护',
        '站点保号',
        '自动签到',
        '统计报告',
        '异常阈值',
      ]);
      expect(nav.element.parentElement?.classList.contains('si-settings-head')).toBe(true);
      const style = (key: string) =>
        w.get(`[data-settings-tab="${key}"]`).attributes('style') ?? '';
      expect(style('appearance')).toBe('');
      expect(style('scope')).toContain('display: none');
      await nav.findAll('button')[1].trigger('click');
      expect(nav.findAll('button')[1].attributes('aria-pressed')).toBe('true');
      expect(style('scope')).toBe('');
      expect(style('appearance')).toContain('display: none');
      expect(w.find('input[name=cron]').exists()).toBe(true);
      await nav.findAll('button')[5].trigger('click');
      expect(style('reports')).toBe('');
    } finally {
      w.unmount();
    }
  });
  it('系统健康检查开关与通知开关可保存', async () => {
    const { w } = render();
    try {
      await w.get('nav[aria-label="设置分页"]').findAll('button')[5].trigger('click');
      const enabled = w.get('input[name=diagnose_enabled]');
      const notify = w.get('input[name=diagnose_notify]');
      const interval = w.get('input[name=diagnose_interval_minutes]');
      expect((notify.element as HTMLInputElement).disabled).toBe(true);
      expect((interval.element as HTMLInputElement).disabled).toBe(true);
      expect((interval.element as HTMLInputElement).value).toBe('60');
      await enabled.setValue(true);
      expect((notify.element as HTMLInputElement).disabled).toBe(false);
      expect((interval.element as HTMLInputElement).disabled).toBe(false);
      await interval.setValue('30');
      await notify.setValue(true);
      await w.get('form').trigger('submit');
      await flushPromises();
      expect(w.emitted('save')?.[0][0]).toMatchObject({
        diagnose_enabled: true,
        diagnose_notify: true,
        diagnose_interval_minutes: 30,
      });
    } finally {
      w.unmount();
    }
  });
  it('无效表达式阻止启用，但可以关闭通知', async () => {
    const { w } = render(false);
    try {
      await w.get('input[name=cron]').setValue('60 33 * * *');
      await w.get('form').trigger('submit');
      await flushPromises();
      expect(w.emitted('save')).toBeUndefined();
      expect(w.get('[role=alert]').text()).toContain('定时表达式无效');
      await w
        .findAll('label')
        .find((l) => l.text() === '发送通知')!
        .get('input')
        .setValue(false);
      await w.get('form').trigger('submit');
      await flushPromises();
      expect(w.emitted('save')?.[0][0]).toMatchObject({ notify: false });
    } finally {
      w.unmount();
    }
  });
});

describe('自动签到站点批量选择', () => {
  it('签到/模拟登录站点折叠为二级菜单，全部站点模式禁用批量按钮', async () => {
    const get = vi.fn(async (path: string) => {
      if (path.endsWith('/directory'))
        return {
          sites: [
            { id: '1', name: '熊猫高清' },
            { id: '2', name: '猫站' },
            { id: '3', name: '青蛙' },
          ],
        };
      return { valid: true };
    });
    const w = mount(Config, {
      props: {
        pluginId: 'SiteInsights',
        api: { get, put: vi.fn() },
        initialConfig: {
          signin_enabled: true,
          signin_sites: ['1', '2'],
          signin_login_sites: ['all'],
        },
      },
    });
    try {
      await flushPromises();
      await w.get('nav[aria-label="设置分页"]').findAll('button')[4].trigger('click');
      const configs = w.findAll('.si-signin-config');
      expect(configs).toHaveLength(2);
      const [signin, login] = configs;
      expect(signin.get('.si-rkind-trigger-count').text()).toBe('2/3');
      expect(login.get('.si-rkind-trigger-sum').text()).toBe('全部站点（自动包含新增）');
      await signin.get('.si-rkind-trigger').trigger('click');
      await login.get('.si-rkind-trigger').trigger('click');
      expect(signin.get('.si-rkind').classes()).toContain('is-open');
      const checks = (block: (typeof configs)[number]) =>
        block
          .findAll('.si-site-grid input')
          .map((input) => (input.element as HTMLInputElement).checked);
      expect(checks(signin)).toEqual([true, true, false]);
      expect(checks(login)).toEqual([true, true, true]);
      const [selectAll, invert] = signin.findAll('.si-ir-tools button');
      expect(selectAll.text()).toBe('全选');
      expect(invert.text()).toBe('反选');
      const loginButtons = login.findAll('.si-ir-tools button');
      expect(loginButtons.every((b) => (b.element as HTMLButtonElement).disabled)).toBe(true);
      await invert.trigger('click');
      expect(checks(signin)).toEqual([false, false, true]);
      expect(signin.get('.si-rkind-trigger-count').text()).toBe('1/3');
      await w.get('form').trigger('submit');
      await flushPromises();
      expect(w.emitted('save')?.[0][0]).toMatchObject({
        signin_sites: ['3'],
        signin_login_sites: ['all'],
      });
      await selectAll.trigger('click');
      expect(checks(signin)).toEqual([true, true, true]);
      // 全部站点开关切换
      await signin.get('.si-ir-all input').setValue(true);
      expect(signin.get('.si-rkind-trigger-sum').text()).toBe('全部站点（自动包含新增）');
      expect(signin.get('.si-rkind-trigger-count').text()).toBe('全部');
      expect(signin.get('.si-site-grid').classes()).toContain('is-disabled');
      await signin.get('.si-ir-all input').setValue(false);
      expect(signin.get('.si-rkind-trigger-sum').text()).toBe('未选择站点');
      expect(signin.find('.si-ir-err').exists()).toBe(true);
      // 搜索只过滤列表，不改变已选站点
      await selectAll.trigger('click');
      await signin.get('.si-picker-search').setValue('猫站');
      expect(signin.findAll('.si-site-opt')).toHaveLength(1);
      expect(signin.get('.si-site-opt').text()).toBe('猫站');
    } finally {
      w.unmount();
    }
  });
});

function renderWithAdapters(privacy = false) {
  const get = vi.fn(async (path: string) => {
    if (path.endsWith('/directory')) return { sites: [{ id: '1', name: '熊猫高清' }] };
    return { valid: true };
  });
  const w = mount(Config, {
    props: {
      pluginId: 'SiteInsights',
      api: { get, put: vi.fn() },
      initialConfig: {
        enabled: true,
        cron: '5 8 * * *',
        privacy,
        site_adapters: {
          '1': {
            engine: 'nexusphp',
            profile_url: '/userdetails.php?id={uid}',
            rules_url: '',
            levels_url: '',
            level_name_xpath: '',
            last_login_xpath: '',
            seed_points_xpath: '',
            join_time_xpath: '',
            bonus_per_hour_xpath: '',
          },
        },
      },
    },
  });
  return { w, get };
}

describe('站点解析适配', () => {
  it('settings 保留旧模板并补齐所有字段，未知引擎回退自动识别', () => {
    const cfg = settings({
      site_adapters: {
        '1': {
          engine: 'unknown',
          profile_url: '/profile/{uid}',
          rules_url: '',
          levels_url: '',
          level_name_xpath: '',
          last_login_xpath: '',
          seed_points_xpath: '',
          join_time_xpath: '',
          bonus_per_hour_xpath: '',
        },
      },
    });
    expect(cfg.site_adapters['1']).toMatchObject({
      engine: '',
      profile_url: '/profile/{uid}',
      rules_url: '',
      levels_url: '',
      level_name_xpath: '',
      last_login_xpath: '',
      seed_points_xpath: '',
      join_time_xpath: '',
      bonus_per_hour_xpath: '',
    });
    expect(Object.keys(cfg).sort()).toEqual(Object.keys(settings()).sort());
  });

  it('配置模板、引擎与 XPath 后保存，非法模板阻止保存', async () => {
    const { w } = renderWithAdapters();
    try {
      await flushPromises();
      await w.get('nav[aria-label="设置分页"]').findAll('button')[3].trigger('click');
      const adapters = w.findAll('.si-rkind').find((b) => b.text().includes('站点解析适配'))!;
      await adapters.get('.si-rkind-trigger').trigger('click');
      await adapters.get('.si-rule-head').trigger('click');
      await w.get('[aria-label="个人中心 URL 模板"]').setValue('/profile/{uid}');
      await w.get('[aria-label="做种积分 XPath"]').setValue('//td[@class="v"]');
      await w.get('form').trigger('submit');
      await flushPromises();
      const saved = w.emitted('save')?.[0][0];
      expect(saved?.site_adapters['1']).toMatchObject({
        profile_url: '/profile/{uid}',
        seed_points_xpath: '//td[@class="v"]',
        engine: 'nexusphp',
      });
    } finally {
      w.unmount();
    }
    const invalid = renderWithAdapters();
    try {
      await flushPromises();
      await invalid.w.get('nav[aria-label="设置分页"]').findAll('button')[3].trigger('click');
      const invalidAdapters = invalid.w
        .findAll('.si-rkind')
        .find((b) => b.text().includes('站点解析适配'))!;
      await invalidAdapters.get('.si-rkind-trigger').trigger('click');
      await invalidAdapters.get('.si-rule-head').trigger('click');
      await invalid.w.get('[aria-label="个人中心 URL 模板"]').setValue('https://evil.invalid/x');
      await invalid.w.get('form').trigger('submit');
      await flushPromises();
      expect(invalid.w.emitted('save')).toBeUndefined();
      expect(invalid.w.text()).toContain('URL 模板不合法');
    } finally {
      invalid.w.unmount();
    }
  });

  it('隐私模式禁用输入但不丢失已有模板', async () => {
    const { w } = renderWithAdapters(true);
    try {
      await flushPromises();
      await w.get('nav[aria-label="设置分页"]').findAll('button')[3].trigger('click');
      const adapters = w.findAll('.si-rkind').find((b) => b.text().includes('站点解析适配'))!;
      await adapters.get('.si-rkind-trigger').trigger('click');
      await adapters.get('.si-rule-head').trigger('click');
      const input = w.get<HTMLInputElement>('[aria-label="个人中心 URL 模板"]');
      expect((input.element as HTMLInputElement).disabled).toBe(true);
      await w.get('form').trigger('submit');
      await flushPromises();
      expect(w.emitted('save')?.[0][0].site_adapters['1'].profile_url).toBe(
        '/userdetails.php?id={uid}',
      );
    } finally {
      w.unmount();
    }
  });
});

describe('自动签到设置', () => {
  it('无效重试关键词阻止保存', async () => {
    const { w } = render();
    try {
      await w.get('input[name=signin_retry_keyword]').setValue('[');
      await w.get('form').trigger('submit');
      await flushPromises();
      expect(w.emitted('save')).toBeUndefined();
      expect(w.get('[role=alert]').text()).toContain('重试关键词');
    } finally {
      w.unmount();
    }
  });

  it('隐私模式站点选项使用可区分的编号', async () => {
    const get = vi.fn(async (path: string) =>
      path.endsWith('/directory')
        ? {
            sites: [
              { id: '1', name: '站点 1' },
              { id: '2', name: '站点 2' },
            ],
          }
        : { valid: true },
    );
    const w = mount(Config, {
      props: {
        pluginId: 'SiteInsights',
        api: { get, put: vi.fn() },
        initialConfig: { privacy: true },
      },
    });
    try {
      await flushPromises();
      await w
        .get('nav[aria-label="设置分页"]')
        .findAll('button')
        .find((button) => button.text() === '自动签到')!
        .trigger('click');
      const labels = w
        .get('[data-settings-tab="signin"]')
        .findAll('label')
        .map((label) => label.text());
      expect(labels).toContain('站点 1');
      expect(labels).toContain('站点 2');
      expect(labels).not.toContain('站点');
    } finally {
      w.unmount();
    }
  });
});

describe('二级菜单扩展设置', () => {
  it('settings 补齐提醒/通知项目默认值并迁移旧 warn_unread', () => {
    expect(settings().alert_items).toEqual([
      'ratio',
      'idle',
      'seed_drop',
      'stale',
      'unread',
      'collect',
    ]);
    expect(settings().anniversary_items).toEqual(['countdown', 'date_years', 'opened']);
    expect(settings().diagnose_items).toEqual(['modules', 'network']);
    expect(settings().retention_notify_items).toEqual(['overdue', 'zero']);
    expect(settings().signin_notify_items).toEqual([
      'summary',
      'login_retry',
      'failures',
      'unconfirmed',
      'done',
    ]);
    const legacyOff = settings({ warn_unread: false } as never);
    expect(legacyOff.alert_items).toEqual(['ratio', 'idle', 'seed_drop', 'stale', 'collect']);
    expect('warn_unread' in legacyOff).toBe(false);
    const legacyOn = settings({ warn_unread: true } as never);
    expect(legacyOn.alert_items).toContain('unread');
    const custom = settings({
      alert_items: ['collect', 'ratio', 'unknown'],
      signin_notify_items: [],
    } as never);
    expect(custom.alert_items).toEqual(['ratio', 'collect']);
    expect(custom.signin_notify_items).toEqual([]);
  });

  it('排行数量移入三类报告菜单并同步，异常提醒项目可勾选、清空拦截', async () => {
    const get = vi.fn(async (path: string) =>
      path.endsWith('/directory') ? { sites: [] } : { valid: true },
    );
    const w = mount(Config, {
      props: {
        pluginId: 'SiteInsights',
        api: { get, put: vi.fn() },
        initialConfig: {
          enabled: true,
          daily: true,
          weekly: true,
          monthly: true,
          warn: true,
          cron: '5 8 * * *',
          top_n: 3,
        },
      },
    });
    try {
      await flushPromises();
      const topns = w.findAll('.si-ir-topn input');
      expect(topns).toHaveLength(3);
      expect(topns.map((input) => (input.element as HTMLInputElement).value)).toEqual([
        '3',
        '3',
        '3',
      ]);
      await topns[0].setValue('5');
      await topns[0].trigger('change');
      expect(
        w.findAll('.si-ir-topn input').map((input) => (input.element as HTMLInputElement).value),
      ).toEqual(['5', '5', '5']);

      const alert = w
        .findAll('.si-rkind')
        .find((block) => block.get('.si-rkind-title b').text() === '异常提醒')!;
      expect(alert.get('.si-rkind-trigger-count').text()).toBe('6/6');
      await alert.get('.si-rkind-trigger').trigger('click');
      expect(alert.classes()).toContain('is-open');
      const [selectAll, clear] = alert.findAll('.si-ir-tools button');
      for (let i = 0; i < 2; i++) await alert.findAll('.si-ir-item input')[i].setValue(false);
      expect(alert.get('.si-rkind-trigger-count').text()).toBe('4/6');
      expect(alert.get('.si-rkind-trigger-sum').text()).not.toContain('分享率');
      await clear.trigger('click');
      expect(alert.get('.si-rkind-trigger-count').text()).toBe('0/6');
      expect(alert.get('.si-ir-err').text()).toBe('至少保留 1 项，否则异常提醒不会发送');
      await w.get('form').trigger('submit');
      await flushPromises();
      expect(w.emitted('save')).toBeUndefined();
      expect(alert.classes()).toContain('is-open');
      await selectAll.trigger('click');
      expect(alert.get('.si-rkind-trigger-count').text()).toBe('6/6');
      expect(alert.find('.si-ir-err').exists()).toBe(false);
      await w.get('form').trigger('submit');
      await flushPromises();
      expect(w.emitted('save')?.[0][0]).toMatchObject({
        top_n: 5,
        warn: true,
        alert_items: ['ratio', 'idle', 'seed_drop', 'stale', 'unread', 'collect'],
      });
      // 关闭异常提醒后允许清空
      await w.get('input[name=warn]').setValue(false);
      await clear.trigger('click');
      expect(alert.find('.si-ir-err').exists()).toBe(false);
      expect(alert.classes()).toContain('is-off');
    } finally {
      w.unmount();
    }
  });

  it('签到/站庆/健康检查通知内容清空时拦截保存，恢复后可保存', async () => {
    const get = vi.fn(async (path: string) =>
      path.endsWith('/directory') ? { sites: [] } : { valid: true },
    );
    const w = mount(Config, {
      props: {
        pluginId: 'SiteInsights',
        api: { get, put: vi.fn() },
        initialConfig: {
          enabled: true,
          daily: true,
          warn: true,
          signin_notify: true,
          anniversary_notify: true,
          diagnose_enabled: true,
          diagnose_notify: true,
          cron: '5 8 * * *',
        },
      },
    });
    try {
      await flushPromises();
      const title = (text: string) =>
        w.findAll('.si-rkind').find((block) => block.get('.si-rkind-title b').text() === text)!;
      const snotify = title('发送签到通知');
      expect(snotify.get('.si-rkind-trigger-count').text()).toBe('5/5');
      const [, sClear] = snotify.findAll('.si-ir-tools button');
      await sClear.trigger('click');
      expect(snotify.get('.si-ir-err').text()).toBe('至少保留 1 项，否则签到通知不会发送');
      await w.get('form').trigger('submit');
      await flushPromises();
      expect(w.emitted('save')).toBeUndefined();
      expect(snotify.classes()).toContain('is-open');
      await snotify.get('.si-ir-tools button').trigger('click');

      const anniv = title('发送站庆提醒');
      expect(anniv.get('.si-rkind-trigger-count').text()).toBe('3/3');
      await anniv.get('.si-ir-item input').setValue(false);
      expect(anniv.get('.si-rkind-trigger-count').text()).toBe('2/3');
      await anniv.findAll('.si-ir-tools button')[1].trigger('click');
      await w.get('form').trigger('submit');
      await flushPromises();
      expect(w.emitted('save')).toBeUndefined();
      await anniv.get('.si-ir-tools button').trigger('click');

      const diag = title('异常时发送通知');
      expect(diag.get('.si-rkind-trigger-count').text()).toBe('2/2');
      await diag.findAll('.si-ir-tools button')[1].trigger('click');
      expect(diag.get('.si-ir-err').text()).toBe('至少保留 1 项，否则健康检查不会发送异常通知');
      await w.get('form').trigger('submit');
      await flushPromises();
      expect(w.emitted('save')).toBeUndefined();
      await diag.get('.si-ir-tools button').trigger('click');

      await w.get('form').trigger('submit');
      await flushPromises();
      expect(w.emitted('save')?.[0][0]).toMatchObject({
        signin_notify_items: ['summary', 'login_retry', 'failures', 'unconfirmed', 'done'],
        anniversary_items: ['countdown', 'date_years', 'opened'],
        diagnose_items: ['modules', 'network'],
      });
    } finally {
      w.unmount();
    }
  });

  it('首页指标二级菜单支持增删、上移与恢复默认', async () => {
    const { w } = render();
    try {
      const metrics = w
        .findAll('.si-rkind')
        .find((block) => block.get('.si-rkind-title b').text() === '首页指标')!;
      expect(metrics.get('.si-rkind-trigger-count').text()).toBe('4/11');
      await metrics.get('.si-madd').trigger('click');
      expect(metrics.get('.si-rkind-trigger-count').text()).toBe('5/11');
      await metrics.findAll('.si-mchipp button').at(-1)!.trigger('click');
      expect(metrics.get('.si-rkind-trigger-count').text()).toBe('4/11');
      for (let i = 0; i < 3; i++)
        await metrics.findAll('.si-mchipp button[aria-label^="移除"]').at(-1)!.trigger('click');
      expect(metrics.get('.si-rkind-trigger-count').text()).toBe('1/11');
      expect(metrics.get('.si-ir-err').text()).toContain('至少保留 1 个指标');
      expect(
        (metrics.get('.si-mchipp button[aria-label^="移除"]').element as HTMLButtonElement)
          .disabled,
      ).toBe(true);
      await metrics.findAll('.si-ir-tools button')[0].trigger('click');
      expect(metrics.get('.si-rkind-trigger-count').text()).toBe('4/11');
    } finally {
      w.unmount();
    }
  });

  it('站点范围二级菜单支持搜索、筛选与逐站编辑', async () => {
    const get = vi.fn(async (path: string) =>
      path.endsWith('/directory')
        ? {
            sites: [
              { id: '1', name: '熊猫高清' },
              { id: '2', name: '猫站' },
              { id: '3', name: '青蛙' },
            ],
          }
        : { valid: true },
    );
    const w = mount(Config, {
      props: {
        pluginId: 'SiteInsights',
        api: { get, put: vi.fn() },
        initialConfig: { enabled: true, cron: '5 8 * * *' },
      },
    });
    try {
      await flushPromises();
      const scope = w
        .findAll('.si-rkind')
        .find((block) => block.get('.si-rkind-title b').text() === '逐站设置')!;
      expect(scope.get('.si-rkind-trigger-count').text()).toBe('3 站');
      expect(scope.get('.si-rkind-trigger-sum').text()).toBe(
        '已排除 0 · 已分组 0 · 自定义分享率 0',
      );
      await scope.get('.si-rkind-trigger').trigger('click');
      expect(scope.findAll('.si-rule-row')).toHaveLength(3);
      await scope.get('.si-picker-search').setValue('猫站');
      expect(scope.findAll('.si-rule-row')).toHaveLength(1);
      expect(scope.get('.si-rule-name').text()).toBe('猫站');
      await scope.get('.si-picker-search').setValue('');
      await scope
        .findAll('.si-chip-btn')
        .find((b) => b.text() === '已排除')!
        .trigger('click');
      expect(scope.findAll('.si-rule-row')).toHaveLength(0);
      expect(scope.text()).toContain('没有符合条件的站点');
      await scope
        .findAll('.si-chip-btn')
        .find((b) => b.text() === '全部')!
        .trigger('click');
      await scope.get('.si-rule-head').trigger('click');
      const row = scope.get('.si-rule-row');
      await row.get('.si-rule-check input').setValue(true);
      expect(scope.get('.si-rkind-trigger-sum').text()).toContain('已排除 1');
      await row.get('input[type="text"]').setValue('主力');
      await row.get('input[type="text"]').trigger('change');
      expect(scope.get('.si-rule-meta').text()).toContain('分组 主力');
      await row.get('input[type="number"]').setValue('1.5');
      await row.get('input[type="number"]').trigger('change');
      expect(scope.get('.si-rule-meta').text()).toContain('分享率 1.5');
      await w.get('form').trigger('submit');
      await flushPromises();
      const saved = w.emitted('save')?.[0][0];
      expect(saved).toMatchObject({ excluded: ['1'], groups: { '1': '主力' } });
      expect(saved?.ratios['1']).toBe(1.5);
    } finally {
      w.unmount();
    }
  });

  it('保号提醒项目可清空拦截，逐站规则支持搜索筛选与展开', async () => {
    const get = vi.fn(async (path: string) =>
      path.endsWith('/directory')
        ? {
            sites: [
              { id: '1', name: '熊猫高清' },
              { id: '2', name: '猫站' },
            ],
          }
        : { valid: true },
    );
    const w = mount(Config, {
      props: {
        pluginId: 'SiteInsights',
        api: { get, put: vi.fn() },
        initialConfig: {
          enabled: true,
          cron: '5 8 * * *',
          retention: true,
          retention_notify: true,
          retention_rules: { '1': { enabled: false, exempt: [], no_community: false } },
          excluded: ['2'],
        },
      },
    });
    try {
      await flushPromises();
      await w.get('nav[aria-label="设置分页"]').findAll('button')[3].trigger('click');
      const notifyBlock = w
        .findAll('.si-rkind')
        .find((block) => block.get('.si-rkind-title b').text() === '发送保号提醒')!;
      expect(notifyBlock.get('.si-rkind-trigger-count').text()).toBe('2/2');
      await notifyBlock.get('.si-rkind-trigger').trigger('click');
      await notifyBlock.findAll('.si-ir-item input')[1].setValue(false);
      expect(notifyBlock.get('.si-rkind-trigger-count').text()).toBe('1/2');
      await notifyBlock.findAll('.si-ir-tools button')[1].trigger('click');
      expect(notifyBlock.get('.si-ir-err').text()).toBe('至少保留 1 项，否则保号提醒不会发送');
      await w.get('form').trigger('submit');
      await flushPromises();
      expect(w.emitted('save')).toBeUndefined();
      await notifyBlock.get('.si-ir-tools button').trigger('click');

      const rules = w
        .findAll('.si-rkind')
        .find((block) => block.get('.si-rkind-title b').text() === '逐站保号规则')!;
      expect(rules.get('.si-rkind-trigger-count').text()).toBe('2 站');
      await rules.get('.si-rkind-trigger').trigger('click');
      expect(rules.findAll('.si-rule-row')).toHaveLength(2);
      await rules.get('.si-picker-search').setValue('猫站');
      expect(rules.findAll('.si-rule-row')).toHaveLength(1);
      expect(rules.get('.si-rule-name').text()).toBe('猫站');
      expect(rules.get('.si-rule-meta').text()).toBe('已排除');
      await rules.get('.si-picker-search').setValue('');
      await rules
        .findAll('.si-chip-btn')
        .find((b) => b.text() === '已暂停')!
        .trigger('click');
      expect(rules.findAll('.si-rule-row')).toHaveLength(1);
      expect(rules.get('.si-rule-name').text()).toBe('熊猫高清');
      await rules
        .findAll('.si-chip-btn')
        .find((b) => b.text() === '全部')!
        .trigger('click');
      await rules.findAll('.si-rule-head')[0].trigger('click');
      expect(rules.find('input[name=rule_enabled]').exists()).toBe(true);
      await rules.get('input[name=exempt]').setValue('Power User');
      await w.get('form').trigger('submit');
      await flushPromises();
      expect(w.emitted('save')?.[0][0]).toMatchObject({
        retention_notify_items: ['overdue', 'zero'],
      });
      expect(w.emitted('save')?.[0][0].retention_rules['1']).toMatchObject({
        enabled: false,
        exempt: ['Power User'],
      });
    } finally {
      w.unmount();
    }
  });
});
