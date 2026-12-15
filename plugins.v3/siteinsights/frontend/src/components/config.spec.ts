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
