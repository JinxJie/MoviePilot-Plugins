import { flushPromises, mount } from '@vue/test-utils';
import { describe, expect, it } from 'vitest';
import {
  anniversaryRows,
  anniversarySummary,
  anniversaryYears,
  type MonitorSite,
  type Site,
} from '../model';
import AnniversaryDialog from './AnniversaryDialog.vue';
import AnniversaryStrip from './AnniversaryStrip.vue';

const today = '2026-12-31';

function monitor(name: string, open: string, extra: Partial<MonitorSite> = {}): MonitorSite {
  return {
    name,
    domain: `${name}.example`,
    aliases: [],
    status: 'healthy',
    status_text: '运行中',
    site_type: '内站',
    year: open.slice(0, 4),
    open_time: open,
    close_time: '',
    duration_text: '',
    anniversary_text: '',
    ...extra,
  };
}

function site(id: string, name: string, info?: MonitorSite | null): Site {
  return {
    id,
    name,
    icon: '',
    username: '',
    level: '',
    joined: '',
    updated: '',
    alerts: [],
    history: [],
    scarcity: [],
    monitor: info ?? null,
  };
}

const cat = site('cat', '猫站', monitor('PterClub - 猫站', '2019-01-01'));
const hd = site('hd', '高清视界', monitor('HDsky - 高清视界', '2015-01-27'));
const queen = site('queen', '皇后', monitor('TCCF - 皇后', '2010-01-28'));
const frog = site(
  'frog',
  '青蛙',
  monitor('QingWa - 青蛙', '2024-02-27', { status: 'critical', status_text: '故障中' }),
);
const butterfly = site(
  'butterfly',
  '蝴蝶',
  monitor('HUDBT - 蝴蝶', '2009-03-13', { status: 'closed', status_text: '已关站' }),
);
const empty = site('empty', 'AGSVPT');

const sites = [empty, butterfly, queen, cat, frog, hd];

describe('站庆与站点状态数据', () => {
  it('按距下次站庆由近至远排序，已关站与未收录排在末尾', () => {
    const rows = anniversaryRows(sites, today);
    expect(rows.map((row) => row.site.name)).toEqual([
      '猫站',
      '高清视界',
      '皇后',
      '青蛙',
      '蝴蝶',
      'AGSVPT',
    ]);
    expect(rows[0]).toMatchObject({
      status: 'healthy',
      statusText: '运行中',
      siteType: '内站',
      days: 1,
      date: '2027-01-01',
      years: 8,
    });
    expect(rows[3]).toMatchObject({ status: 'critical', statusText: '故障中', days: 58, years: 3 });
    expect(rows[4]).toMatchObject({ status: 'closed', statusText: '已关站', days: null });
    expect(rows[5]).toMatchObject({ status: 'unmatched', statusText: '监护未收录', days: null });
  });

  it('汇总站点状态与有站庆站点数', () => {
    const summary = anniversarySummary(anniversaryRows(sites, today));
    expect(summary).toEqual({
      total: 6,
      monitored: 5,
      healthy: 3,
      critical: 1,
      unknown: 0,
      closed: 1,
      unmatched: 1,
      withAnniversary: 4,
    });
  });

  it('当天站庆与闰日开站周年计算正确', () => {
    const onDay = monitor('OnDay', '2018-12-31');
    expect(anniversaryYears(onDay, today)).toBe(8);
    expect(anniversaryRows([site('on', '当天站庆', onDay)], today)[0]).toMatchObject({
      days: 0,
      date: '2026-12-31',
      years: 8,
    });
    const leap = monitor('Leap', '2020-02-29');
    const row = anniversaryRows([site('leap', '闰日站', leap)], '2027-02-01')[0];
    expect(row).toMatchObject({ days: 27, date: '2027-02-28', years: 7 });
  });
});

describe('总览站庆横条', () => {
  it('展示由近至远的站庆卡、状态汇总，并可进入详情或全部列表', async () => {
    const w = mount(AnniversaryStrip, { props: { sites, today } });
    try {
      expect(w.get('.si-anniv-heading').text()).toContain('站庆时间');
      expect(w.find('.si-anniv-sub').exists()).toBe(false);
      expect(w.findAll('.si-anniv-side .si-anniv-st').map((n) => n.text())).toEqual([
        '运行中 3',
        '故障中 1',
        '已关站 1',
        '未收录 1',
      ]);
      const chips = w.findAll('.si-anniv-chip:not(.si-anniv-end)');
      expect(chips).toHaveLength(4);
      expect(chips[0].classes()).toContain('is-next');
      expect(chips[0].text()).toContain('猫站');
      expect(chips[0].text()).toContain('运行中');
      expect(chips[0].text()).toContain('1');
      expect(chips[0].text()).toContain('天 · 明天');
      expect(chips[0].text()).toContain('2027-01-01');
      expect(chips[0].text()).toContain('第 8 周年');
      expect(chips[1].text()).toContain('27');
      expect(chips[3].text()).toContain('故障中');
      await chips[0].trigger('click');
      expect(w.emitted('open')?.[0]).toEqual(['cat']);
      expect(w.get('.si-anniv-more').text()).toContain('全部 6 站');
      await w.get('.si-anniv-end').trigger('click');
      expect(w.emitted('more')).toHaveLength(1);
    } finally {
      w.unmount();
    }
  });

  it('未开启或没有监护数据时不渲染', () => {
    const w = mount(AnniversaryStrip, {
      props: { sites: [site('a', '甲'), site('b', '乙')], today },
    });
    try {
      expect(w.find('.si-anniv').exists()).toBe(false);
    } finally {
      w.unmount();
    }
  });
});

describe('站庆与站点状态弹窗', () => {
  it('列出全部站点、支持搜索并点击进入站点详情', async () => {
    const w = mount(AnniversaryDialog, {
      props: { sites, today },
      global: { stubs: { teleport: true } },
    });
    try {
      expect(w.text()).toContain('4 站有站庆 · 共 6 站');
      const rows = w.findAll('.si-anniv-row:not(.si-anniv-row--head)');
      expect(rows).toHaveLength(6);
      expect(rows[0].classes()).toContain('is-next');
      expect(rows[0].text()).toContain('猫站');
      expect(rows[0].text()).toContain('2027-01-01');
      expect(rows[4].classes()).toContain('is-muted');
      expect(rows[4].text()).toContain('已关站');
      expect(rows[5].text()).toContain('监护未收录');
      await w.get('input[type="search"]').setValue('故障');
      const filtered = w.findAll('.si-anniv-row:not(.si-anniv-row--head)');
      expect(filtered).toHaveLength(1);
      expect(filtered[0].text()).toContain('青蛙');
      await filtered[0].trigger('click');
      expect(w.emitted('open')?.[0]).toEqual(['frog']);
      expect(w.emitted('close')).toHaveLength(1);
      await flushPromises();
    } finally {
      w.unmount();
    }
  });
});
