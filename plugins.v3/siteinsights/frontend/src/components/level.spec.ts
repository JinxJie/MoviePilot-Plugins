import { flushPromises, mount } from '@vue/test-utils';
import { describe, expect, it, vi } from 'vitest';
import LevelDialog from './LevelDialog.vue';
import Directory from './Directory.vue';
import Masthead from './Masthead.vue';
import SiteStatus from './SiteStatus.vue';
import AppPage from './AppPage.vue';
import { type LevelInfo, type Point, type Site, settings } from '../model';

const today = '2026-12-16';
const point: Point = {
  day: today,
  issue: '',
  upload: 26.63 * 1024 ** 4,
  download: 2.226 * 1024 ** 4,
  ratio: 11.965,
  seeding: 500,
  size: 100 * 1024 ** 4,
  bonus: 834658,
  leeching: 1,
  unread: 0,
  up: 0,
  down: 0,
  seed_delta: 0,
  size_delta: 0,
  bonus_delta: 0,
};
const site: Site = {
  id: '1',
  name: '熊猫高清',
  icon: '',
  url: 'https://pandapt.net/',
  username: 'alice',
  level: 'Veteran User',
  joined: '2025-06-23 23:22:04',
  updated: '2026-12-16 13:40:00',
  alerts: [],
  scarcity: [],
  history: [point],
};
const info: LevelInfo = {
  site_id: '1',
  site_name: '熊猫高清',
  current_level: 'Veteran User',
  current_index: 1,
  levels: [
    {
      name: 'Power User',
      weeks: 4,
      upload: null,
      download: 250 * 1024 ** 3,
      ratio: 2,
      seed_points: 33600,
      downgrade_ratio: 1.9,
      privileges: ['得到一个邀请名额'],
      requirement: '',
    },
    {
      name: 'Veteran User',
      weeks: 60,
      upload: null,
      download: 2 * 1024 ** 4,
      ratio: 4,
      seed_points: 504000,
      downgrade_ratio: 3.9,
      privileges: ['得到两个邀请名额', '可以查看其它用户的评论、帖子历史'],
      requirement: '',
    },
    {
      name: 'Ultimate User',
      weeks: 100,
      upload: null,
      download: 4 * 1024 ** 4,
      ratio: 5,
      seed_points: 840000,
      downgrade_ratio: 4.9,
      privileges: ['得到三个邀请名额'],
      requirement: '',
    },
    {
      name: 'Nexus Master',
      weeks: 120,
      upload: null,
      download: 8 * 1024 ** 4,
      ratio: 6,
      seed_points: 1008000,
      downgrade_ratio: 5.9,
      privileges: ['得到五个邀请名额'],
      requirement: '',
    },
  ],
  parsed: true,
  source_title: 'FAQ',
  source_url: 'https://pandapt.net/faq.php',
  fetched_at: '2026-12-16T13:50:00+08:00',
  seed_points: 834673.6,
  seed_points_at: '2026-12-16',
  message: '',
  join_time: '2025-06-23',
  bonus_per_hour: 48,
  seeding_bonus_per_hour: 2,
  progress: null,
};

function mountDialog(data: Partial<LevelInfo> = {}) {
  const get = vi.fn(async () => ({ ...info, ...data }));
  const wrapper = mount(LevelDialog, {
    props: { api: { get }, pluginId: 'SiteInsights', site, today },
    global: { stubs: { teleport: true } },
  });
  return { wrapper, get };
}

describe('等级信息弹窗', () => {
  it('展示当前与下一等级进度、权益、降级条件与数据来源', async () => {
    const { wrapper, get } = mountDialog();
    await flushPromises();
    try {
      expect(get).toHaveBeenCalledWith('plugin/SiteInsights/level?site_id=1');
      const dialog = wrapper.get('[role="dialog"]');
      expect(dialog.text()).toContain('等级信息 · 熊猫高清');
      expect(dialog.get('.si-level-badge').text()).toBe('Veteran User');
      const cards = dialog.findAll('.si-level-card');
      expect(cards).toHaveLength(3);
      expect(cards[0].text()).toContain('Nexus Master');
      expect(cards[0].text()).toContain('未解锁');
      expect(cards[1].text()).toContain('Ultimate User');
      expect(cards[1].text()).toContain('下一个');
      expect(cards[1].text()).toContain('即将获得新权限');
      expect(cards[1].text()).toContain('未达标');
      expect(cards[2].text()).toContain('Veteran User');
      expect(cards[2].text()).toContain('当前');
      expect(cards[2].text()).toContain('已享权利');
      expect(cards[2].text()).toContain('可以查看其它用户的评论、帖子历史');
      expect(cards[2].text()).toContain('77周2天 / 60周');
      expect(cards[2].text()).toContain('834,673.6 / 504,000');
      expect(cards[2].text()).toContain('分享率低于 3.9 将自动降级');
      expect(dialog.get('.si-level-foot a').attributes('href')).toBe('https://pandapt.net/faq.php');
      await dialog.get('.si-level-refresh').trigger('click');
      await flushPromises();
      expect(get).toHaveBeenLastCalledWith('plugin/SiteInsights/level?site_id=1&refresh=true');
    } finally {
      wrapper.unmount();
    }
  });

  it('后端进度存在时展示下一等级缺口、预计时间与备选条件', async () => {
    const { wrapper } = mountDialog({
      progress: {
        next_level: 'Elite User',
        met: false,
        unmet: { seed_points: 400, weeks: 'unknown' },
        alternative_unmet: [{ download: 1000 }],
        estimated_days: 1.7,
        message: '部分条件缺少数据，暂无法完整计算。',
      },
    });
    await flushPromises();
    try {
      const dialog = wrapper.get('[role="dialog"]');
      expect(dialog.text()).toContain('下一等级 · Elite User');
      expect(dialog.text()).toContain('做种积分 400');
      expect(dialog.text()).toContain('注册时长 未知');
      expect(dialog.text()).toContain('方案 1');
      expect(dialog.text()).toContain('预计还需约 1.7 天');
    } finally {
      wrapper.unmount();
    }
    const withoutProgress = mountDialog();
    await flushPromises();
    try {
      expect(withoutProgress.wrapper.find('.si-level-progress').exists()).toBe(false);
    } finally {
      withoutProgress.wrapper.unmount();
    }
  });

  it('规则未解析时只显示当前等级与原文链接', async () => {
    const { wrapper } = mountDialog({
      parsed: false,
      levels: [],
      current_index: null,
      message: '未解析到本站等级规则，请查看站点原文。',
      seed_points: null,
    });
    await flushPromises();
    try {
      const dialog = wrapper.get('[role="dialog"]');
      expect(dialog.text()).toContain('未解析到本站等级规则');
      expect(dialog.text()).toContain('当前等级 Veteran User');
      expect(dialog.find('.si-level-card').exists()).toBe(false);
      expect(dialog.get('a').attributes('href')).toBe('https://pandapt.net/faq.php');
    } finally {
      wrapper.unmount();
    }
  });

  it('做种积分缺失时进度显示横线并提示原因', async () => {
    const { wrapper } = mountDialog({
      seed_points: null,
      message: '个人中心未显示做种积分',
    });
    await flushPromises();
    try {
      const dialog = wrapper.get('[role="dialog"]');
      expect(dialog.text()).toContain('— / 504,000');
      expect(dialog.text()).toContain('个人中心未显示做种积分');
    } finally {
      wrapper.unmount();
    }
  });
});

describe('等级入口', () => {
  it('站点卡片点击等级只触发等级事件，不打开站点详情', async () => {
    const wrapper = mount(Directory, {
      props: { sites: [site], config: settings(), today, saving: false },
    });
    try {
      const button = wrapper.get('button.si-level-link');
      expect(button.text()).toBe('Veteran User');
      await button.trigger('click');
      expect(wrapper.emitted('level')).toEqual([['1']]);
      expect(wrapper.emitted('open')).toBeUndefined();
    } finally {
      wrapper.unmount();
    }
  });

  it('单站详情头部与站点状态弹窗均可点击等级', async () => {
    const masthead = mount(Masthead, {
      props: {
        sites: [site],
        site,
        today: '2026-12-23',
        active: '总览',
        busy: false,
        ready: true,
        canClose: false,
      },
    });
    try {
      expect(masthead.text()).toContain('alice');
      expect(masthead.text()).toContain('加入于 2025-06-23');
      expect(masthead.text()).toContain('P龄 1 年 6 个月');
      await masthead.get('button.si-level-link').trigger('click');
      expect(masthead.emitted('level')).toEqual([['1']]);
    } finally {
      masthead.unmount();
    }
    const get = vi.fn(async (path: string) => ({
      site_id: new URLSearchParams(path.split('?')[1]).get('site_id'),
      today,
      signed_today: true,
    }));
    const status = mount(SiteStatus, {
      props: {
        sites: [site],
        today,
        api: { get, put: vi.fn() },
        pluginId: 'SiteInsights',
      },
    });
    await flushPromises();
    try {
      const button = status.get('.status-level button.si-level-link');
      expect(button.text()).toBe('Veteran User');
      await button.trigger('click');
      expect(status.emitted('level')).toEqual([['1']]);
    } finally {
      status.unmount();
    }
  });

  it('总览页点击等级打开弹窗并加载等级信息', async () => {
    const api = {
      get: vi.fn(async (path: string) => {
        if (path.endsWith('/preferences')) return settings();
        if (path.includes('/level?')) return info;
        if (path.includes('/attendance?')) return { today, signed_today: true };
        if (path.includes('/profile?')) {
          return {
            today,
            ok: false,
            message: '未读取',
            checked_at: '',
            last_login: '',
            last_at: '',
          };
        }
        return { today, sites: [site], profile: null };
      }),
      put: vi.fn(),
    };
    const wrapper = mount(AppPage, {
      props: { pluginId: 'SiteInsights', api },
      global: { stubs: { teleport: true } },
    });
    try {
      await flushPromises();
      await wrapper.get('.si-status button.si-level-link').trigger('click');
      await vi.waitFor(() => expect(wrapper.find('[role="dialog"]').exists()).toBe(true));
      expect(wrapper.get('[role="dialog"]').text()).toContain('等级信息 · 熊猫高清');
      expect(api.get).toHaveBeenCalledWith('plugin/SiteInsights/level?site_id=1');
      await wrapper.get('button[aria-label="关闭等级信息"]').trigger('click');
      expect(wrapper.find('[role="dialog"]').exists()).toBe(false);
    } finally {
      wrapper.unmount();
    }
  });
});
