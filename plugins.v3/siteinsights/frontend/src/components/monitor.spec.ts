import { flushPromises, mount } from '@vue/test-utils';
import { describe, expect, it, vi } from 'vitest';
import Config from './Config.vue';
import Directory from './Directory.vue';
import Masthead from './Masthead.vue';
import {
  monitorAge,
  monitorAnniversary,
  monitorClosedDays,
  settings,
  type MonitorMeta,
  type MonitorSite,
  type Site,
} from '../model';

const today = '2026-12-30';

const pter: MonitorSite = {
  name: 'PterClub - 猫站',
  domain: 'pterclub.net',
  aliases: ['pterclub.net'],
  status: 'healthy',
  status_text: '运行中',
  site_type: '内站',
  year: '2019',
  open_time: '2019-01-01',
  close_time: '',
  duration_text: '存活 7 年 363 天',
  anniversary_text: '站庆 2 天',
};

const closed: MonitorSite = {
  name: 'CDY - 传道院',
  domain: 'pt.cdy.pics',
  aliases: ['pt.cdy.pics'],
  status: 'closed',
  status_text: '已关站',
  site_type: '内站',
  year: '2026',
  open_time: '2026-03-30',
  close_time: '2026-08-17',
  duration_text: '存活 140 天',
  anniversary_text: '已死亡 135 天',
};

const critical: MonitorSite = {
  name: 'ZRPT - 自然',
  domain: 'naturept.top',
  aliases: ['naturept.top'],
  status: 'critical',
  status_text: '故障中',
  site_type: '内站',
  year: '2025',
  open_time: '2025-09-03',
  close_time: '',
  duration_text: '存活 1 年 118 天',
  anniversary_text: '站庆 247 天',
};

function site(name: string, monitor?: MonitorSite | null, extra: Partial<Site> = {}): Site {
  return {
    id: name,
    name,
    icon: '',
    url: `https://${monitor?.domain || 'example.invalid'}/`,
    username: 'alice',
    level: 'User',
    joined: '2026-01-01 20:53:35',
    updated: `${today} 17:24:53`,
    alerts: [],
    scarcity: [],
    monitor: monitor ?? null,
    history: [
      {
        day: today,
        issue: '',
        up: 0,
        down: 0,
        upload: 23052360787952,
        download: 924244749844,
        ratio: 24.94,
        seeding: 1229,
        size: 9596537487229,
        bonus: 1347221.8,
        leeching: 0,
        unread: 0,
        seed_delta: 0,
        size_delta: 0,
        bonus_delta: 0,
      },
    ],
    ...extra,
  };
}

const meta: MonitorMeta = {
  enabled: true,
  source_url: 'https://savept.icu/',
  fetched_at: '2026-12-30 17:05:00',
  total: 173,
  matched: 62,
  warning: '',
};

describe('站点监护日期计算', () => {
  it('按开站日期计算存活与站庆，关站后按关站日期截止', () => {
    expect(monitorAge(pter, today)).toBe('存活 7 年 363 天');
    expect(monitorAnniversary(pter, today)).toEqual({
      days: 2,
      today: false,
      date: '2027-01-01',
      text: '站庆 2 天',
      long: '2 天后',
    });
    expect(monitorAge(closed, today)).toBe('存活 140 天');
    expect(monitorClosedDays(closed, today)).toBe(135);
    expect(monitorAnniversary(closed, today)).toBeNull();
    expect(monitorAge(critical, today)).toBe('存活 1 年 118 天');
  });

  it('当天站庆标记 today，缺失或非法日期回退源文本', () => {
    const onDay: MonitorSite = { ...pter, open_time: '2018-12-30' };
    expect(monitorAnniversary(onDay, today)?.today).toBe(true);
    expect(monitorAnniversary(onDay, today)?.text).toBe('今天站庆');
    const bad: MonitorSite = { ...pter, open_time: 'bad', duration_text: '存活 80 天' };
    expect(monitorAge(bad, today)).toBe('存活 80 天');
    expect(monitorAnniversary(bad, today)).toBeNull();
  });
});

describe('方案 A 站点卡片', () => {
  it('显示监护徽章、站点特色与八项指标，不显示站点域名，交互事件不变', async () => {
    const rows = [site('猫站', pter), site('传道院', closed), site('蝴蝶', null)];
    const w = mount(Directory, {
      props: { sites: rows, config: settings(), today, saving: false, monitor: meta },
    });
    try {
      const cards = w.findAll('.si-mcard');
      expect(cards).toHaveLength(3);
      const first = cards[0];
      expect(first.text()).toContain('存活 7 年 363 天');
      expect(first.text()).toContain('站庆 2 天');
      expect(first.text()).toContain('内站');
      expect(first.text()).toContain('运行中');
      expect(first.text()).not.toContain('开站');
      expect(first.text()).toContain('P龄 11 个月');
      expect(first.get('.si-name-feat').text()).toBe(
        '高级综合站，顶级压制，MV，音乐，艺术写真，PT2P视频',
      );
      expect(first.findAll('.si-mgrid > span')).toHaveLength(8);
      expect(first.find('.si-pageage-cell').exists()).toBe(false);
      expect(first.text()).not.toContain('pterclub.net');
      // 图标外链站点、站名进详情、等级弹窗、收藏
      const icon = first.get('a.si-icon');
      expect(icon.attributes('href')).toBe('https://pterclub.net/');
      expect(icon.attributes('target')).toBe('_blank');
      await first.get('.si-mname').trigger('click');
      await first.get('.si-level-link').trigger('click');
      await first.get('.si-star').trigger('click');
      expect(w.emitted('open')?.[0]).toEqual(['猫站']);
      expect(w.emitted('level')?.[0]).toEqual(['猫站']);
      expect(w.emitted('favorite')?.[0]).toEqual(['猫站']);

      const closedCard = cards[1];
      expect(closedCard.classes()).toContain('si-mcard--closed');
      expect(closedCard.text()).not.toContain('开站');
      expect(closedCard.text()).not.toContain('关站 2026-08-17');
      expect(closedCard.text()).toContain('已关站 135 天');

      const unmatched = cards[2];
      expect(unmatched.classes()).toContain('si-mcard--empty');
      expect(unmatched.text()).toContain('监护未收录');
      expect(unmatched.text()).toContain('华中科技大学');
    } finally {
      w.unmount();
    }
  });

  it('故障中卡片使用红色态，关闭监护后回退旧版 9 宫格', () => {
    const rows = [site('自然', critical)];
    const w = mount(Directory, {
      props: { sites: rows, config: settings(), today, saving: false, monitor: meta },
    });
    try {
      expect(w.get('.si-mcard').classes()).toContain('si-mcard--bad');
      expect(w.text()).toContain('故障中');
    } finally {
      w.unmount();
    }
    const legacy = mount(Directory, {
      props: {
        sites: rows,
        config: settings({ monitor_enabled: false }),
        today,
        saving: false,
      },
    });
    try {
      expect(legacy.find('.si-mcard').exists()).toBe(false);
      expect(legacy.findAll('.si-pageage-cell')).toHaveLength(1);
    } finally {
      legacy.unmount();
    }
  });
});

describe('方案 A 站点详情头部', () => {
  it('显示状态、开站、存活、站庆、站点特色、徽章、生命线与来源行', async () => {
    const row = site('猫站', pter);
    const w = mount(Masthead, {
      props: {
        sites: [row],
        site: row,
        today,
        active: '站点',
        busy: false,
        ready: true,
        canClose: false,
        monitor: meta,
        monitorEnabled: true,
        favorite: false,
      },
    });
    try {
      const hero = w.get('.si-mhero');
      expect(hero.text()).toContain('猫站');
      expect(hero.text()).toContain('运行中');
      // 生命线已承载开站/存活/站庆，不再重复显示元信息行
      expect(hero.text()).not.toContain('下次站庆 2027-01-01（2 天后）');
      expect(hero.text()).toContain('站点特色');
      expect(hero.text()).toContain('高级综合站');
      expect(hero.text()).toContain('P龄 11 个月');
      expect(hero.text()).toContain('积分 1,347,221.8');
      expect(hero.text()).toContain('开站 2019-01-01');
      expect(hero.text()).toContain('今天 2026-12-30');
      expect(hero.text()).toContain('站点运行中');
      expect(hero.text()).toContain('存活 7 年 363 天');
      expect(hero.text()).not.toContain('站点运行中 · 存活');
      expect(hero.text()).toContain('下次站庆 2027-01-01');
      expect(hero.text()).toContain('还有 2 天');
      expect(hero.text()).toContain('监护数据来自 savept.icu · 更新于 2026-12-30 17:05:00');
      expect(hero.get('a.si-mhero-btn').attributes('href')).toBe('https://pterclub.net/');
      await w.get('.si-mhero .si-star').trigger('click');
      await w.get('.si-mhero .si-level-link').trigger('click');
      expect(w.emitted('favorite')?.[0]).toEqual(['猫站']);
      expect(w.emitted('level')?.[0]).toEqual(['猫站']);
    } finally {
      w.unmount();
    }
  });

  it('已关站详情展示关站节点与已关站天数', () => {
    const row = site('传道院', closed, { joined: '2026-04-02 10:00:00', level: 'Power User' });
    const w = mount(Masthead, {
      props: {
        sites: [row],
        site: row,
        today,
        active: '站点',
        busy: false,
        ready: true,
        canClose: false,
        monitor: meta,
        monitorEnabled: true,
      },
    });
    try {
      const hero = w.get('.si-mhero');
      expect(hero.classes()).toContain('si-mhero--closed');
      expect(hero.text()).not.toContain('开站 2026-03-30 · 关站 2026-08-17 · 存活 140 天');
      expect(hero.text()).toContain('开站 2026-03-30');
      expect(hero.text()).toContain('存活 140 天');
      expect(hero.text()).toContain('关站 2026-08-17');
      expect(hero.text()).toContain('已关站 135 天');
      expect(hero.text()).toContain('最后数据 2026-08-17');
      expect(hero.find('a.si-mhero-btn').exists()).toBe(false);
    } finally {
      w.unmount();
    }
  });

  it('关闭监护时回退旧版详情头部', () => {
    const row = site('猫站', pter);
    const w = mount(Masthead, {
      props: {
        sites: [row],
        site: row,
        today,
        active: '站点',
        busy: false,
        ready: true,
        canClose: false,
        monitorEnabled: false,
      },
    });
    try {
      expect(w.find('.si-mhero').exists()).toBe(false);
      expect(w.text()).toContain('加入于 2026-01-01');
    } finally {
      w.unmount();
    }
  });
});

describe('站点监护设置', () => {
  function renderConfig() {
    const post = vi.fn(async () => ({
      saved: true,
      message: '已更新站点监护数据：解析 173 站',
      meta,
    }));
    const get = vi.fn(async (path: string) => {
      if (path.endsWith('/directory')) return { sites: [] };
      if (path.endsWith('/monitor')) return meta;
      return { valid: true };
    });
    const w = mount(Config, {
      props: {
        pluginId: 'SiteInsights',
        api: { get, put: vi.fn(), post },
        initialConfig: { enabled: true, daily: true, cron: '5 8 * * *', top_n: 7 },
      },
    });
    return { w, get, post };
  }

  it('默认开启监护并展示上次更新状态', async () => {
    const { w } = renderConfig();
    try {
      await flushPromises();
      expect((w.get('input[name=monitor_enabled]').element as HTMLInputElement).checked).toBe(true);
      expect((w.get('input[name=monitor_url]').element as HTMLInputElement).value).toBe(
        'https://savept.icu/',
      );
      expect((w.get('input[name=monitor_interval_hours]').element as HTMLInputElement).value).toBe(
        '12',
      );
      expect(w.text()).toContain('上次更新');
      expect(w.text()).toContain('2026-12-30 17:05:00');
      expect(w.text()).toContain('62 / 173 站');
    } finally {
      w.unmount();
    }
  });

  it('校验数据源与间隔，合法时随设置保存', async () => {
    const { w } = renderConfig();
    try {
      await flushPromises();
      const tab = w
        .findAll('nav[aria-label="设置分页"] button')
        .find((b) => b.text() === '站点监护');
      await tab!.trigger('click');
      await w.get('input[name=monitor_interval_hours]').setValue('0');
      await w.get('form').trigger('submit');
      await flushPromises();
      expect(w.text()).toContain('监护刷新间隔请填写 1 至 168 的整数。');
      expect(w.emitted('save')).toBeUndefined();
      await w.get('input[name=monitor_interval_hours]').setValue('6');
      await w.get('form').trigger('submit');
      await flushPromises();
      expect(w.emitted('save')?.[0][0]).toMatchObject({
        monitor_enabled: true,
        monitor_url: 'https://savept.icu/',
        monitor_interval_hours: 6,
      });
    } finally {
      w.unmount();
    }
  });

  it('手动刷新调用监护刷新接口并回显结果', async () => {
    const { w, post } = renderConfig();
    try {
      await flushPromises();
      const tab = w
        .findAll('nav[aria-label="设置分页"] button')
        .find((b) => b.text() === '站点监护');
      await tab!.trigger('click');
      const button = w.findAll('button').find((b) => b.text().includes('立即刷新监护数据'));
      await button!.trigger('click');
      await flushPromises();
      expect(post).toHaveBeenCalledWith('plugin/SiteInsights/monitor/refresh', {});
      expect(w.text()).toContain('已更新站点监护数据：解析 173 站');
    } finally {
      w.unmount();
    }
  });
});

describe('站点目录时间排序', () => {
  it('支持按站庆时间与站点存活时间排序并切换正序倒序', async () => {
    const rows = [
      site('猫站', pter),
      site('自然', critical),
      site('传道院', closed),
      site('未知', null),
    ];
    const w = mount(Directory, {
      props: { sites: rows, config: settings(), today, saving: false, monitor: meta },
    });
    try {
      const sort = w.get<HTMLSelectElement>('select[aria-label="排序"]');
      const order = w.get<HTMLSelectElement>('select[aria-label="排序方向"]');
      const options = sort.findAll('option').map((o) => o.text());
      expect(options).toContain('站庆时间');
      expect(options).toContain('站点存活时间');
      expect(order.element.value).toBe('desc');
      expect(order.element.disabled).toBe(true);
      const ids = () =>
        w.findAll('article[data-directory-site]').map((c) => c.attributes('data-directory-site'));

      await sort.setValue('站庆时间');
      expect(order.element.disabled).toBe(false);
      expect(ids()).toEqual(['自然', '猫站', '传道院', '未知']);
      await order.setValue('asc');
      expect(ids()).toEqual(['猫站', '自然', '传道院', '未知']);

      await sort.setValue('站点存活时间');
      await order.setValue('desc');
      expect(ids()).toEqual(['猫站', '自然', '传道院', '未知']);
      await order.setValue('asc');
      expect(ids()).toEqual(['传道院', '自然', '猫站', '未知']);
    } finally {
      w.unmount();
    }
  });
});
