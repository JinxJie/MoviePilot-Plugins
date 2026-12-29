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
  it('洞察卡片按告警类型分组展示站点胶囊并支持打开详情与全部', async () => {
    const w = mount(InsightCard, {
      props: { insight: '8 站连续有记录，上传量比前 7 天增加 12.5%。', issues },
    });
    try {
      expect(w.text()).toContain('数据洞察');
      expect(w.text()).toContain('上传量比前 7 天增加 12.5%');
      const columns = w.findAll('.board .col');
      expect(columns).toHaveLength(3);
      expect(columns.map((el) => el.get('.hero-top').text())).toEqual([
        '做种体积下降 78%',
        '暂无有效快照',
        '数据过期',
      ]);
      expect(columns.map((el) => el.get('.hero-num').text())).toEqual([
        '1站待关注',
        '2站待关注',
        '1站待关注',
      ]);
      expect(columns[0].classes()).toContain('tone-neg');
      expect(columns[1].classes()).toContain('tone-neg');
      expect(columns[2].classes()).toContain('tone-warn');
      expect(columns[0].findAll('.chip').map((el) => el.text())).toEqual(['财神']);
      expect(columns[1].findAll('.chip').map((el) => el.text())).toEqual(['我堡', 'HD-Torrents']);
      expect(columns[2].findAll('.chip').map((el) => el.text())).toEqual(['HD-Torrents']);
      await w.get('.insight-head button').trigger('click');
      expect(w.emitted('more')).toHaveLength(1);
      await columns[0].get('.chip-open').trigger('click');
      expect(w.emitted('open')?.[0]).toEqual(['1']);
      await columns[1].findAll('.chip-open')[1].trigger('click');
      expect(w.emitted('open')?.[1]).toEqual(['3']);
    } finally {
      w.unmount();
    }
  });

  it('洞察卡片把带动态数字的同类告警合并成一组并保留原始告警提示', () => {
    const rows = [
      site('1', '春天', ['做种体积下降 31%']),
      site('2', '财神', ['做种体积下降 80%', '3 条未读消息']),
      site('3', '红豆饭', ['连续 7 天上传无增长']),
      site('4', '麒麟', ['连续 14 天上传无增长']),
    ];
    const w = mount(InsightCard, { props: { insight: '', issues: rows } });
    try {
      const columns = w.findAll('.board .col');
      expect(columns.map((el) => el.get('.hero-top').text())).toEqual([
        '做种体积下降',
        '连续上传无增长',
        '3 条未读消息',
      ]);
      expect(columns.map((el) => el.get('.hero-num').text())).toEqual([
        '2站待关注',
        '2站待关注',
        '1站待关注',
      ]);
      expect(columns[0].findAll('.chip').map((el) => el.text())).toEqual(['春天', '财神']);
      expect(columns[0].findAll('.chip')[1].attributes('title')).toBe('财神 · 做种体积下降 80%');
      expect(columns[2].find('.hero-top svg').exists()).toBe(true);
    } finally {
      w.unmount();
    }
  });

  it('洞察卡片超过 4 类告警时只展示前两类，其余汇总为入口', async () => {
    const rows = [
      ...Array.from({ length: 10 }, (_, i) =>
        site(String(i + 1), `站点${i + 1}`, ['连续 7 天上传无增长']),
      ),
      ...Array.from({ length: 3 }, (_, i) =>
        site(String(i + 11), `快照${i + 1}`, ['暂无有效快照']),
      ),
      site('21', '分享站', ['分享率偏低']),
      site('22', '过期站', ['数据过期']),
      site('23', '未读站', ['1 条未读消息']),
    ];
    const w = mount(InsightCard, { props: { insight: '', issues: rows } });
    try {
      const columns = w.findAll('.board .col');
      expect(columns).toHaveLength(2);
      expect(columns.map((el) => el.get('.hero-top').text())).toEqual([
        '连续 7 天上传无增长',
        '暂无有效快照',
      ]);
      const rest = w.get('.rest');
      expect(rest.text()).toContain('另有 3 类告警、3 站');
      expect(rest.text()).toContain('分享率偏低');
      expect(rest.text()).toContain('未读消息');
      await rest.trigger('click');
      expect(w.emitted('more')).toHaveLength(1);
    } finally {
      w.unmount();
    }
  });

  it('洞察卡片站点超过 9 个时提供移动端展开按钮，无告警时保留空提示', async () => {
    const many = Array.from({ length: 12 }, (_, i) =>
      site(String(i + 1), `站点${i + 1}`, ['暂无有效快照']),
    );
    const w = mount(InsightCard, { props: { insight: '', issues: many } });
    try {
      const group = w.get('.board .col');
      expect(group.get('.hero-num').text()).toBe('12站待关注');
      expect(group.findAll('.chip')).toHaveLength(12);
      expect(group.find('.expand-btn').text()).toBe('展开其余 3 站');
      await group.get('.expand-btn').trigger('click');
      expect(group.find('.expand-btn').exists()).toBe(false);
      expect(group.get('.sites').classes()).toContain('is-open');
    } finally {
      w.unmount();
    }
    const empty = mount(InsightCard, { props: { insight: '', issues: [] } });
    expect(empty.find('.insight-card').exists()).toBe(false);
    empty.unmount();
    const onlyInsight = mount(InsightCard, { props: { insight: '只有摘要', issues: [] } });
    try {
      expect(onlyInsight.text()).toContain('只有摘要');
      expect(onlyInsight.text()).toContain('当前没有站点异常或提示。');
    } finally {
      onlyInsight.unmount();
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

  it('限速规则卡片左侧索引与右侧详情展示全部站点、免责声明与关键字段', async () => {
    const w = mount(LimitRules);
    try {
      expect(limitRules).toHaveLength(26);
      const railRows = w.findAll('.rule-desktop .rail-row');
      expect(railRows).toHaveLength(26);
      expect(w.text()).not.toContain('根据站点自动补充');
      expect(w.text()).toContain('借鉴 guyuan 大佬博客');
      expect(w.text()).toContain('感谢大佬提供的数据');
      expect(w.get('a[href="https://guyuan.de"]').attributes('rel')).toContain('noopener');
      expect(w.get('.limit-head button').text()).toBe('全部 26 站');
      expect(railRows[0].text()).toContain('观众');
      expect(railRows[0].text()).toContain('125 MiB/s');
      expect(railRows[0].classes()).toContain('active');

      const detail = w.get('.rule-desktop .rule-detail');
      expect(detail.text()).toContain('观众');
      expect(detail.find('.box-pill.black').exists()).toBe(true);
      const metrics = detail.findAll('.rule-metric');
      expect(metrics).toHaveLength(2);
      expect(metrics[0].text()).toContain('普通用户刷流限速');
      expect(metrics[0].text()).toContain('125MiB/s');
      expect(metrics[0].find('strong.is-long').exists()).toBe(false);
      expect(metrics[1].text()).toContain('VIP刷流限速');
      expect(metrics[1].text()).toContain('125MiB/s');
      expect(metrics[1].find('strong.is-long').exists()).toBe(false);
      const tiles = detail.findAll('.rule-tile');
      expect(tiles).toHaveLength(4);
      expect(tiles[0].text()).toContain('72h 上传量限制');
      expect(tiles[0].text()).toContain('3倍种子体积限制');
      expect(tiles[1].text()).toContain('发种限速');
      expect(tiles[1].text()).toContain('125 MiB/s');
      expect(tiles[2].text()).toContain('家宽发种计算上传');
      expect(tiles[2].text()).toContain('2倍上传');
      expect(tiles[3].text()).toContain('盒子发种计算上传');
      expect(tiles[3].find('.is-none').exists()).toBe(true);
      expect(detail.text()).toContain('限速值为单种上传速度上限');
      expect(detail.get('.rule-note').text()).toContain('单倍上传，3倍种子体积限制');

      // 切换到彩虹岛：VIP 为无限制，备注同步更新
      await railRows[1].trigger('click');
      expect(railRows[1].classes()).toContain('active');
      const rainbow = w.get('.rule-desktop .rule-detail');
      expect(rainbow.text()).toContain('彩虹岛');
      expect(rainbow.find('.rule-metric strong.is-free').text()).toBe('无限制');
      expect(rainbow.get('.rule-note').text()).toContain('复活区白盒');

      // 白盒站点皇后：盒型胶囊与备注跟随切换
      const queen = railRows.find((row) => row.text().includes('皇后'));
      await queen!.trigger('click');
      const queenDetail = w.get('.rule-desktop .rule-detail');
      expect(queenDetail.text()).toContain('皇后');
      expect(queenDetail.find('.box-pill.white').exists()).toBe(true);
      expect(queenDetail.get('.rule-note').text()).toContain('注意 H&R');

      // 长限速值在详情中完整展示并使用小字号换行样式
      const frds = railRows.find((row) => row.text().includes('朋友'));
      await frds!.trigger('click');
      const frdsDetail = w.get('.rule-desktop .rule-detail');
      expect(frdsDetail.text()).toContain('12.5 MiB/s (EU及以下) / 25 MiB/s (UU)');
      expect(frdsDetail.text()).toContain('NM及以上无限制');
      expect(frdsDetail.findAll('.rule-metric strong.is-long')).toHaveLength(2);
      const frdsVip = frdsDetail.findAll('.rule-metric')[1];
      expect(frdsVip.find('strong.is-long.is-free').exists()).toBe(true);

      await w.get('.limit-head button').trigger('click');
      expect(w.emitted('more')).toHaveLength(1);
    } finally {
      w.unmount();
    }
  });

  it('限速规则卡片支持搜索、类型筛选与空结果提示', async () => {
    const w = mount(LimitRules);
    try {
      const desktop = () => w.get('.rule-desktop');
      const search = desktop().get('input[type="search"]');
      await search.setValue('复活');
      expect(desktop().findAll('.rail-row')).toHaveLength(1);
      expect(desktop().get('.rail-row').text()).toContain('彩虹岛');
      expect(desktop().get('.rule-detail').text()).toContain('彩虹岛');

      await search.setValue('');
      const white = desktop()
        .findAll('.rule-filters .filter')
        .find((button) => button.text() === '白盒');
      await white!.trigger('click');
      const whites = limitRules.filter((row) => row.box === '白盒');
      expect(desktop().findAll('.rail-row')).toHaveLength(whites.length);
      expect(desktop().get('.rule-detail').text()).toContain('朋友');

      const auto = desktop()
        .findAll('.rule-filters .filter')
        .find((button) => button.text() === '自动识别');
      await auto!.trigger('click');
      expect(desktop().findAll('.rail-row')).toHaveLength(0);
      expect(desktop().text()).toContain('没有符合条件的站点');
      expect(desktop().find('.rule-detail').exists()).toBe(false);
    } finally {
      w.unmount();
    }
  });

  it('限速规则卡片移动端手风琴可切换展开站点，标题与刷新按钮分行展示', async () => {
    const w = mount(LimitRules, {
      props: {
        api: { get: vi.fn(async () => ({ entries: [] })), post: vi.fn() },
        pluginId: 'SiteInsights',
      },
    });
    try {
      const mobile = () => w.get('.rule-mobile');
      expect(mobile().findAll('.m-row')).toHaveLength(25);
      const open = mobile().get('.m-card.open');
      expect(open.text()).toContain('观众');
      expect(open.get('.m-head b').text()).toBe('观众');
      expect(open.get('.m-head').text()).not.toContain('刷新规则');
      expect(open.get('.m-tools .rule-refresh').text()).toBe('刷新规则');
      expect(open.find('.m-head .m-chev.open').exists()).toBe(true);
      const rainbow = mobile()
        .findAll('.m-row')
        .find((row) => row.text().includes('彩虹岛'));
      const frds = mobile()
        .findAll('.m-row')
        .find((row) => row.text().includes('朋友'));
      expect(frds?.find('.m-meta').exists()).toBe(true);
      expect(frds?.find('.m-meta small').text()).toBe('12.5 MiB/s (EU及以下) / 25 MiB/s (UU)');
      await rainbow!.trigger('click');
      const selected = mobile().get('.m-card.open');
      expect(selected.text()).toContain('彩虹岛');
      expect(selected.text()).toContain('无限制');
      expect(selected.find('.m-head .m-chev.open').exists()).toBe(true);
      expect(selected.find('.m-tools .rule-refresh').exists()).toBe(true);
      expect(mobile().findAll('.m-row')).toHaveLength(25);
    } finally {
      w.unmount();
    }
  });

  it('限速规则优先使用快照站标，缺失或加载失败回退首字母', async () => {
    const icon = 'data:image/webp;base64,AAAA';
    const w = mount(LimitRules, {
      props: {
        api: { get: vi.fn(async () => ({ entries: [] })), post: vi.fn() },
        pluginId: 'SiteInsights',
        sites: [
          { id: '1', name: '观众', icon, url: 'https://audiences.me/' },
          { id: '2', name: '我堡', icon, url: 'https://ourbits.club/' },
          { id: '3', name: '彩虹岛', icon: '', url: 'https://ptchdbits.co/' },
          { id: '4', name: '朋友', icon, url: 'https://pt.keepfrds.com/' },
          { id: '5', name: '听听歌', icon, url: 'https://totheglory.im/' },
          { id: '6', name: 'AGSVPT', icon, url: 'https://www.agsvpt.com/' },
          { id: '7', name: '猪猪', icon, url: 'https://piggo.me/' },
          { id: '8', name: '青蛙', icon, url: 'https://qingwapt.com/' },
          { id: '9', name: '春天', icon, url: 'https://springsunday.net/' },
          { id: '10', name: '织梦', icon, url: 'https://zmpt.cc/' },
          { id: '11', name: '高清杜比', icon, url: 'https://www.uhddolby.com/' },
        ],
      },
    });
    try {
      await flushPromises();
      const rail = () => w.findAll('.rule-desktop .rail-row');
      const viewer = rail().find((row) => row.text().includes('观众'))!;
      expect(viewer.get('.rule-fav img').attributes('src')).toBe(icon);
      const ourbits = rail().find((row) => row.text().includes('OurBits'))!;
      expect(ourbits.get('.rule-fav img').attributes('src')).toBe(icon);
      for (const name of ['朋友', '听听歌', 'AGSVPT', '猪猪', '青蛙', '春天', '织梦', '高清杜比']) {
        const renamed = rail().find((row) => row.text().includes(name))!;
        expect(renamed.get('.rule-fav img').attributes('src')).toBe(icon);
      }
      const queen = rail().find((row) => row.text().includes('皇后'))!;
      expect(queen.find('.rule-fav img').exists()).toBe(false);
      expect(queen.get('.rule-fav').text()).toBe('皇');
      const rainbow = rail().find((row) => row.text().includes('彩虹岛'))!;
      expect(rainbow.find('.rule-fav img').exists()).toBe(false);
      expect(rainbow.get('.rule-fav').text()).toBe('彩');
      expect(w.get('.rule-mobile .m-card.open .rule-fav img').attributes('src')).toBe(icon);
      await viewer.get('.rule-fav img').trigger('error');
      expect(viewer.find('.rule-fav img').exists()).toBe(false);
      expect(viewer.get('.rule-fav').text()).toBe('观');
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
      const rail = w.findAll('.rule-desktop .rail-row');
      expect(rail).toHaveLength(27);
      expect(w.get('.limit-head button').text()).toBe('全部 27 站');
      expect(rail[0].text()).toContain('观众');
      expect(rail[0].find('.tag-auto').exists()).toBe(true);
      const detail = w.get('.rule-desktop .rule-detail');
      expect(detail.text()).toContain('单倍上传');
      expect(detail.find('.tag-auto').exists()).toBe(true);

      const caishan = rail.find((row) => row.text().includes('财神'));
      await caishan!.trigger('click');
      const extra = w.get('.rule-desktop .rule-detail');
      expect(extra.text()).toContain('财神');
      expect(extra.text()).toContain('100MiB/s');
      expect(extra.text()).toContain('3倍种子体积限制');
      expect(extra.findAll('.is-none').length).toBeGreaterThanOrEqual(4);
      expect(extra.find('.tag-auto').exists()).toBe(true);
    } finally {
      w.unmount();
    }
  });

  it('限速规则卡片按站名合并重复的自动识别条目并取较新字段', async () => {
    const get = vi.fn(async () => ({
      entries: [
        {
          site_id: '41',
          site_name: '柠檬不甜',
          domain: 'lemonhd.net',
          verified_at: '2026-12-20',
          parsed: { user: '90 MiB/s', limit72h: '' },
        },
        {
          site_id: '47',
          site_name: '柠檬不甜',
          domain: 'lemonhd.org',
          verified_at: '2026-12-28',
          parsed: { user: '100 MiB/s', limit72h: '' },
        },
        {
          site_id: '52',
          site_name: '柠檬不甜',
          domain: 'lemonhd.cc',
          verified_at: '2026-12-25',
          parsed: { user: '', vip: '100 MiB/s', limit72h: '' },
        },
      ],
    }));
    const w = mount(LimitRules, {
      props: { api: { get }, pluginId: 'SiteInsights', version: '2026-12-28' },
    });
    try {
      await flushPromises();
      const rail = w.findAll('.rule-desktop .rail-row');
      expect(rail).toHaveLength(27);
      expect(w.get('.limit-head button').text()).toBe('全部 27 站');
      expect(rail.filter((row) => row.text().includes('柠檬不甜'))).toHaveLength(1);
      const lemon = rail.find((row) => row.text().includes('柠檬不甜'));
      await lemon!.trigger('click');
      const detail = w.get('.rule-desktop .rule-detail');
      expect(detail.text()).toContain('柠檬不甜');
      expect(detail.text()).toContain('100MiB/s');
      expect(detail.find('.tag-auto').exists()).toBe(true);
    } finally {
      w.unmount();
    }
  });

  it('限速规则卡片可单独刷新当前站点并重新载入摘录', async () => {
    const get = vi
      .fn()
      .mockResolvedValueOnce({
        entries: [
          {
            site_id: '2',
            site_name: '财神',
            verified_at: '2026-12-16',
            parsed: { user: '100 MiB/s' },
          },
        ],
      })
      .mockResolvedValue({
        entries: [
          {
            site_id: '2',
            site_name: '财神',
            verified_at: '2026-12-28',
            parsed: { user: '120 MiB/s', limit72h: '3倍种子体积限制' },
          },
        ],
      });
    const post = vi.fn(async () => ({ saved: true, message: '已更新站点规则摘录。' }));
    const w = mount(LimitRules, {
      props: { api: { get, post }, pluginId: 'SiteInsights', version: '2026-12-28' },
    });
    try {
      await flushPromises();
      expect(w.find('.rule-desktop .rule-refresh').exists()).toBe(true);
      const caishan = w
        .findAll('.rule-desktop .rail-row')
        .find((row) => row.text().includes('财神'))!;
      await caishan.trigger('click');
      const button = w.get('.rule-desktop .rule-detail .rule-refresh');
      expect(button.text()).toBe('刷新规则');
      await button.trigger('click');
      await flushPromises();
      expect(post).toHaveBeenCalledWith('plugin/SiteInsights/limit-rules/refresh', {
        site_id: '2',
      });
      expect(get).toHaveBeenCalledTimes(2);
      expect(w.get('.rule-desktop .rule-refresh-note').text()).toBe('已更新站点规则摘录。');
      expect(w.get('.rule-desktop .rule-detail').text()).toContain('120MiB/s');
    } finally {
      w.unmount();
    }
    const baseGet = vi.fn(async () => ({ entries: [] }));
    const basePost = vi.fn(async () => ({
      saved: true,
      message: '未发现新的限速或安全条款，已保留原有记录。',
    }));
    const base = mount(LimitRules, {
      props: {
        api: { get: baseGet, post: basePost },
        pluginId: 'SiteInsights',
        version: '2026-12-28',
      },
    });
    try {
      await flushPromises();
      await base.get('.rule-desktop .rule-detail .rule-refresh').trigger('click');
      await flushPromises();
      expect(basePost).toHaveBeenCalledWith('plugin/SiteInsights/limit-rules/refresh', {
        site: '观众',
      });
      expect(base.get('.rule-desktop .rule-refresh-note').text()).toContain('已保留原有记录');
    } finally {
      base.unmount();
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
      expect(w.findAll('.rule-desktop .rail-row')).toHaveLength(26);
      expect(w.get('a[href="https://guyuan.de"]').attributes('href')).toBe('https://guyuan.de');
      expect(w.find('.limit-head').exists()).toBe(false);
    } finally {
      w.unmount();
    }
  });
});
