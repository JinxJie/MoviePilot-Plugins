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
  it('默认周期提供当天、7 天、30 天、一年', () => {
    const { w } = render();
    try {
      const label = w.findAll('label').find((l) => l.text().startsWith('默认周期'))!;
      const options = label.findAll('option');
      expect(options.map((o) => o.text())).toEqual(['当天', '7 天', '30 天', '一年']);
      expect(options.map((o) => (o.element as HTMLOptionElement).value)).toEqual([
        '1',
        '7',
        '30',
        '365',
      ]);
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
      await nav.findAll('button')[4].trigger('click');
      expect(style('reports')).toBe('');
    } finally {
      w.unmount();
    }
  });
  it('系统健康检查开关与通知开关可保存', async () => {
    const { w } = render();
    try {
      await w.get('nav[aria-label="设置分页"]').findAll('button')[4].trigger('click');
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
      await w.get('nav[aria-label="设置分页"]').findAll('button')[2].trigger('click');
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
      await invalid.w.get('nav[aria-label="设置分页"]').findAll('button')[2].trigger('click');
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
      await w.get('nav[aria-label="设置分页"]').findAll('button')[2].trigger('click');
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
