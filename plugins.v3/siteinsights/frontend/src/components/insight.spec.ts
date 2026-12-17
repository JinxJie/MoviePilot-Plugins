import { flushPromises, mount } from '@vue/test-utils';
import { describe, expect, it, vi } from 'vitest';
import type { Site } from '../model';
import InsightCard from './InsightCard.vue';
import InsightDialog from './InsightDialog.vue';
import LimitRules from './LimitRules.vue';
import LimitRulesDialog from './LimitRulesDialog.vue';
import SiteRuleExcerpts from './SiteRuleExcerpts.vue';
import { limitRules } from './limitRules';

function site(id: string, name: string, alerts: string[]): Site {
  return {
    id,
    name,
    icon: '',
    url: `https://${id}.invalid/`,
    username: 'alice',
    level: 'User',
    joined: '',
    updated: '',
    alerts,
    scarcity: [],
    history: [],
  };
}

const issues = [
  site('1', '财神', ['做种体积下降 78%']),
  site('2', '我堡', ['暂无有效快照']),
  site('3', 'HD-Torrents', ['暂无有效快照', '数据过期']),
];

describe('数据洞察与站点限速规则卡片', () => {
  it('洞察卡片展示摘要、可滚动列表与全部按钮', async () => {
    const w = mount(InsightCard, {
      props: { insight: '8 站连续有记录，上传量比前 7 天增加 12.5%。', issues },
    });
    try {
      expect(w.text()).toContain('数据洞察');
      expect(w.text()).toContain('上传量比前 7 天增加 12.5%');
      expect(w.findAll('.insight-row')).toHaveLength(3);
      expect(w.findAll('.insight-chip').map((el) => el.text())).toEqual([
        '做种体积下降 78%',
        '暂无有效快照',
        '暂无有效快照',
        '数据过期',
      ]);
      expect(w.get('.insight-list').classes()).toContain('insight-list-scroll');
      expect(w.findAll('.insight-chip-neg')).toHaveLength(3);
      expect(w.findAll('.insight-chip-warn')).toHaveLength(1);
      await w.get('.insight-head button').trigger('click');
      expect(w.emitted('more')).toHaveLength(1);
      await w.get('.insight-row .si-detail-action').trigger('click');
      expect(w.emitted('open')?.[0]).toEqual(['1']);
    } finally {
      w.unmount();
    }
  });

  it('洞察弹窗支持搜索并点击站点打开详情', async () => {
    const w = mount(InsightDialog, {
      props: { insight: '测试摘要', issues },
      global: { stubs: { teleport: true } },
    });
    try {
      expect(w.text()).toContain('数据洞察');
      expect(w.text()).toContain('显示 3 / 3 站');
      await w.get('input[aria-label="搜索洞察站点"]').setValue('我堡');
      expect(w.findAll('.insight-row')).toHaveLength(1);
      expect(w.text()).toContain('显示 1 / 3 站');
      await w.get('.insight-row .si-detail-action').trigger('click');
      expect(w.emitted('open')?.[0]).toEqual(['2']);
      expect(w.emitted('close')).toHaveLength(1);
    } finally {
      w.unmount();
    }
  });

  it('限速规则卡片包含全部站点、免责声明与关键字段', async () => {
    const w = mount(LimitRules);
    try {
      expect(limitRules).toHaveLength(26);
      expect(w.findAll('.limit-table tbody tr')).toHaveLength(26);
      expect(w.text()).toContain(
        '根据站点自动补充，站点排名不分先后，数据仅供参考，具体以站点规则为准。',
      );
      expect(w.text()).toContain('借鉴 guyuan 大佬博客');
      expect(w.text()).toContain('感谢大佬提供的数据');
      expect(w.get('a[href="https://guyuan.de"]').attributes('rel')).toContain('noopener');
      const rows = w.findAll('.limit-table tbody tr');
      expect(rows[0].text()).toContain('观众');
      expect(rows[0].text()).toContain('125 MiB/s');
      expect(rows[0].find('.box-black').exists()).toBe(true);
      expect(rows[1].find('.box-black').exists()).toBe(true);
      expect(rows[2].text()).toContain('OurBits');
      expect(rows[4].text()).toContain('种子发布1小时内');
      expect(rows[8].text()).toContain('12.5 MiB/s (EU及以下)');
      expect(rows[8].text()).toContain('25 MiB/s (UU)');
      expect(rows[11].text()).toContain('50(未报备)');
      expect(rows[11].text()).toContain('95(报备) MiB/s');
      expect(rows[13].text()).toContain('50(家)');
      expect(rows[13].text()).toContain('128(盒) MiB/s');
      expect(rows[8].findAll('.limit-line')).toHaveLength(2);
      expect(rows[22].text()).toContain('蟹黄堡');
      expect(rows[25].text()).toContain('HDKylin');
      expect(w.findAll('.limit-table tbody td[data-label="备注"]').length).toBe(26);
      expect(w.find('.limit-free').exists()).toBe(true);
      expect(w.find('.limit-none').exists()).toBe(true);
      expect(w.get('.limit-head button').text()).toBe('全部 26 站');
      await w.get('.limit-head button').trigger('click');
      expect(w.emitted('more')).toHaveLength(1);
    } finally {
      w.unmount();
    }
  });

  it('限速规则卡片自动合并解析字段并补充新站点，拿不准留空', async () => {
    const get = vi.fn(async () => ({
      entries: [
        {
          site_id: '1',
          site_name: '观众',
          domain: 'audiences.me',
          verified_at: '2026-12-16',
          parsed: {
            box: '黑盒',
            user: '125 MiB/s',
            vip: '125 MiB/s',
            limit72h: '3倍种子体积限制',
            upload: '125 MiB/s',
            home: '2倍上传',
            box_upload: '单倍上传',
            note: '',
          },
        },
        {
          site_id: '2',
          site_name: '财神',
          domain: 'cspt.top',
          verified_at: '2026-12-16',
          parsed: {
            box: '黑盒',
            user: '100 MiB/s',
            limit72h: '3倍种子体积限制',
            vip: '',
            upload: '',
            home: '',
            box_upload: '',
            note: '',
          },
        },
        {
          site_id: '3',
          site_name: '未知站',
          domain: 'unknown.invalid',
          parsed: {},
        },
      ],
    }));
    const w = mount(LimitRules, {
      props: { api: { get }, pluginId: 'SiteInsights', version: '2026-12-16' },
    });
    try {
      await flushPromises();
      expect(get).toHaveBeenCalledWith('plugin/SiteInsights/limit-rules');
      expect(w.find('.limit-extra').exists()).toBe(false);
      expect(w.findAll('.limit-table tbody tr')).toHaveLength(27);
      expect(w.get('.limit-head button').text()).toBe('全部 27 站');
      const audience = w.findAll('.limit-table tbody tr')[0];
      expect(audience.text()).toContain('观众');
      expect(audience.text()).toContain('单倍上传');
      expect(audience.find('.auto-tag').exists()).toBe(true);
      const extra = w.findAll('.limit-table tbody tr')[26];
      expect(extra.text()).toContain('财神');
      expect(extra.text()).toContain('100 MiB/s');
      expect(extra.text()).toContain('3倍种子体积限制');
      expect(extra.findAll('.limit-none').length).toBeGreaterThanOrEqual(4);
      expect(extra.find('.auto-tag').exists()).toBe(true);
    } finally {
      w.unmount();
    }
  });

  it('站点详情页展示规则原文摘录', async () => {
    const get = vi.fn(async () => ({
      entries: [
        {
          site_id: '1',
          site_name: '观众',
          verified_at: '2026-12-16',
          sources: [
            {
              title: '站规',
              url: 'https://audiences.me/rules.php',
              quotes: ['任意用户等级，单种上传速度超过125MB/S，系统自动封禁帐户。'],
            },
          ],
          safety_sources: [
            {
              title: '站规',
              url: 'https://audiences.me/rules.php',
              quotes: ['本站全站开启 H&R，下载完成后需做种满足指定小时数。'],
            },
          ],
        },
      ],
    }));
    const w = mount(SiteRuleExcerpts, {
      props: { api: { get }, pluginId: 'SiteInsights', siteId: '1', version: '2026-12-16' },
    });
    try {
      await flushPromises();
      expect(w.text()).toContain('站点规则摘录');
      expect(w.text()).toContain('125MB/S');
      expect(w.text()).toContain('盒子与限速条款');
      expect(w.text()).toContain('账号安全与考核条款');
      expect(w.text()).toContain('H&R');
      expect(w.get('.rule-source a').attributes('href')).toBe('https://audiences.me/rules.php');
    } finally {
      w.unmount();
    }
    const empty = mount(SiteRuleExcerpts, {
      props: {
        api: { get: vi.fn(async () => ({ entries: [] })) },
        pluginId: 'SiteInsights',
        siteId: '9',
      },
    });
    try {
      await flushPromises();
      expect(empty.text()).toContain('暂未从站点规则中识别到盒子 / 限速 / 账号安全条款');
    } finally {
      empty.unmount();
    }
  });

  it('限速规则弹窗展示全部站点与免责声明', () => {
    const w = mount(LimitRulesDialog, {
      global: { stubs: { teleport: true } },
    });
    try {
      expect(w.text()).toContain('站点限速规则');
      expect(w.text()).toContain('数据仅供参考，具体以站点规则为准');
      expect(w.text()).toContain('自动识别字段以站点原文为准');
      expect(w.findAll('.limit-table tbody tr')).toHaveLength(26);
      expect(w.get('a[href="https://guyuan.de"]').attributes('href')).toBe('https://guyuan.de');
      expect(w.find('.limit-head').exists()).toBe(false);
    } finally {
      w.unmount();
    }
  });
});
