import { mount, flushPromises } from '@vue/test-utils';
import { describe, expect, it, vi } from 'vitest';
import AppPage from './AppPage.vue';
import Page from './Page.vue';
import SiteStatus from './SiteStatus.vue';
import SiteIcon from './SiteIcon.vue';
import { settings } from '../model';

const today = '2026-12-14';
const sites = ['海湾', '松林', '晴空'].map((name, i) => ({
  id: String(i + 1),
  name,
  username: `test${i}`,
  level: 'Power User',
  alerts: [],
  scarcity: [],
  signed_today: [false, true, null][i],
  url: `https://site${i}.invalid/`,
  reachable: [true, false, null][i],
  checked_at: i === 2 ? '' : today + ' 17:05:00',
  history: [
    { day: '2026-12-13', up: 20, down: 10, bonus: 10 - i, ratio: i + 1 },
    {
      day: today,
      up: 10 - i,
      down: 4 + i,
      upload: 120,
      download: 30,
      bonus: i === 2 ? null : i * 20,
      ratio: i + 3,
      seeding: 45,
      size: 300,
    },
  ],
}));
async function render(privacy = false) {
  const api = {
    get: vi.fn(async (path: string) =>
      path.endsWith('/preferences')
        ? settings({ privacy })
        : { today, sites, profile: { name: 'Alex', avatar: '' } },
    ),
    put: vi.fn(),
  };
  const wrapper = mount(AppPage, { props: { pluginId: 'Demo', api } });
  await flushPromises();
  return wrapper;
}

describe('站点总览', () => {
  it('站点的明确状态优先，跨日、站点错配及访问失败时保留补充记录', async () => {
    const rows = Array.from({ length: 6 }, (_, i) => ({
      ...sites[i % 3],
      id: String(i + 1),
      icon: '',
      joined: '',
      updated: '',
      history: [],
    }));
    const get = vi.fn(async (path: string) => {
      const id = new URLSearchParams(path.split('?')[1]).get('site_id');
      if (id === '6') throw new Error('offline');
      return {
        site_id: id === '5' ? '1' : id,
        today: id === '4' ? '2026-12-13' : today,
        signed_today: id === '3' ? null : id === '1' || id === '4',
      };
    });
    const w = mount(SiteStatus, {
      props: { sites: rows, today, api: { get, put: vi.fn() }, pluginId: 'Demo' },
    });
    try {
      await flushPromises();
      const labels = w.findAll('.status-sign');
      expect(labels.map((el) => el.text())).toEqual([
        '已签到',
        '未签到',
        '未确认',
        '未签到',
        '已签到',
        '未确认',
      ]);
      expect(labels[1].attributes('title')).toBe('站点首页');
      expect(labels[4].attributes('title')).toContain('AutoSignIn');
      await w.get('.status-actions button').trigger('click');
      await flushPromises();
      expect(get).toHaveBeenCalledWith('plugin/Demo/attendance?site_id=1&refresh=true');
    } finally {
      w.unmount();
    }
  });
  it('仅核验当前页，忽略旧页面返回', async () => {
    const rows = Array.from({ length: 7 }, (_, i) => ({
      ...sites[0],
      id: String(i + 1),
      icon: '',
      joined: '',
      updated: '',
      history: [],
    }));
    let resolve!: (result: unknown) => void;
    const slow = new Promise<unknown>((done) => {
      resolve = done;
    });
    const get = vi.fn(async (path: string) =>
      path.endsWith('=7') ? { site_id: '7', today, signed_today: true } : slow,
    );
    const w = mount(SiteStatus, {
      props: { sites: rows, today, api: { get, put: vi.fn() }, pluginId: 'Demo' },
    });
    try {
      expect(get).toHaveBeenCalledTimes(3);
      expect(w.get('.status-sign').text()).toBe('核验中');
      await w.findAll('.status-actions button')[2].trigger('click');
      await flushPromises();
      resolve({ site_id: '1', today, signed_today: false });
      await flushPromises();
      expect(get).toHaveBeenCalledTimes(4);
      expect(w.get('.status-sign').text()).toBe('已签到');
    } finally {
      w.unmount();
    }
  });
  it('今日签到独立于最近访问，站标跳转与详情分开', async () => {
    const w = await render();
    try {
      const labels = w.findAll('.si-status .status-sign');
      expect(labels.map((el) => el.text())).toEqual(['未签到', '已签到', '未确认']);
      expect(labels[0].classes()).toContain('si-neg');
      expect(labels[1].classes()).toContain('si-pos');
      expect(labels[2].classes()).toContain('si-muted');
      expect(w.find('button a.si-icon').exists()).toBe(false);
      const link = w.get('.si-status a.si-icon');
      expect(link.attributes()).toMatchObject({
        href: 'https://site0.invalid/',
        target: '_blank',
        rel: 'noopener noreferrer',
      });
      expect(w.get('.si-legend a').attributes('href')).toBe('https://site0.invalid/');
      link.element.addEventListener('click', (e) => e.preventDefault(), { once: true });
      await link.trigger('click');
      expect(w.get('h1').text()).toContain('Alex');
      await w.get('.si-status .si-detail-action').trigger('click');
      expect(w.get('h1').text()).toBe('海湾');
      expect(w.get('h1 a').attributes('href')).toBe('https://site0.invalid/');
    } finally {
      w.unmount();
    }
  });
  it('仅为有效站点首页提供链接，保留无图标占位', async () => {
    const w = mount(SiteIcon, {
      props: { site: { name: '海湾', url: 'https://site.invalid:8443/path?private=x' } },
    });
    try {
      expect(w.attributes('href')).toBe('https://site.invalid:8443/');
      for (const url of ['', 'javascript:alert(1)', 'https://user:pass@site.invalid/', 'broken']) {
        await w.setProps({ site: { name: '海湾', url } });
        expect(w.attributes('href')).toBeUndefined();
        expect(w.attributes('data-initial')).toBe('海');
      }
    } finally {
      w.unmount();
    }
  });
  it('切换各页时复用顶部导航，问候与搜索随正文滚动', async () => {
    const w = await render();
    try {
      const mast = w.get('.si-mast');
      const nav = mast.get('nav');
      expect(nav.findAll('button').map((button) => button.text())).toEqual([
        '总览',
        '站点',
        '分析',
      ]);
      for (const button of nav.findAll('button')) {
        await button.trigger('click');
        expect(button.attributes('aria-pressed')).toBe('true');
        expect(w.get('nav').element).toBe(nav.element);
        expect(mast.element.parentElement).toBe(w.get('.si-main').element);
        expect(mast.find('input, h1').exists()).toBe(false);
        expect(w.find('.si-context [aria-label="全局搜索"]').exists()).toBe(true);
      }
    } finally {
      w.unmount();
    }
  });
  it('弹窗转发一次关闭事件，不显示用户头像，无回调时隐藏关闭键', async () => {
    const close = vi.fn();
    const api = {
      get: vi.fn(async (path: string) =>
        path.endsWith('/preferences')
          ? settings()
          : {
              today,
              sites,
              profile: { name: 'Alex', avatar: 'data:image/png;base64,YWJj' },
            },
      ),
      put: vi.fn(),
    };
    for (const onClose of [close, undefined]) {
      const w = mount(Page, { props: { pluginId: 'Demo', api, onClose } });
      try {
        await flushPromises();
        expect(w.get('h1').text()).toContain('Alex');
        expect(w.find('.si-tools img').exists()).toBe(false);
        const button = w.find('button[aria-label="关闭"]');
        expect(button.exists()).toBe(!!onClose);
        if (onClose) await button.trigger('click');
      } finally {
        w.unmount();
      }
    }
    expect(close).toHaveBeenCalledTimes(1);
  });
  it('站标失效时以首字装饰占位，切换站点后加载新图标', async () => {
    const icon = 'data:image/png;base64,YWJj';
    const w = mount(SiteIcon, { props: { site: { name: '松林', icon } } });
    try {
      expect(w.get('img').attributes('src')).toBe(icon);
      await w.get('img').trigger('error');
      expect(w.find('img').exists()).toBe(false);
      expect(w.attributes('data-initial')).toBe('松');
      expect(w.text()).toBe('');
      const next = 'data:image/x-icon;base64,ZGVm';
      await w.setProps({ site: { name: '海湾', icon: next } });
      expect(w.get('img').attributes('src')).toBe(next);
      expect(w.attributes('data-initial')).toBeUndefined();
    } finally {
      w.unmount();
    }
  });
  it('以双曲线展示，切换排行并跟随选中日期，不把缺失积分排为零', async () => {
    const w = await render();
    try {
      expect(w.get('h1').text()).toContain('Alex');
      expect(w.findAll('.si-tile')).toHaveLength(4);
      expect(w.get('.si-tiles').text()).toContain('综合分享率');
      expect(w.findAll('.si-plot path')).toHaveLength(2);
      expect(w.get('.si-status').text()).toContain('访问成功');
      expect(w.get('.si-status').text()).toContain('访问失败');
      expect(w.get('.si-status').text()).toContain('未知');
      const metric = w.get('[aria-label="排行指标"]');
      await metric.setValue('bonus');
      expect(w.findAll('.si-rank')).toHaveLength(2);
      expect(w.get('.si-rank').text()).toContain('松林');
      await w.get('[role="slider"]').trigger('keydown', { key: 'End' });
      expect(w.get('.si-center strong').text()).toBe('27 B');
      await w.get('[role="slider"]').trigger('keydown', { key: 'ArrowLeft' });
      expect(w.get('.si-center strong').text()).toBe('60 B');
      expect(w.get('.si-rank').text()).toContain('海湾');
      await metric.setValue('ratio');
      expect(w.get('.si-rank').text()).toContain('晴空');
    } finally {
      w.unmount();
    }
  });
  it('隐私模式隐藏个人资料，搜索可跨页进入单站并返回', async () => {
    const w = await render(true);
    try {
      expect(w.text()).not.toContain('Alex');
      await w.findAll('nav button')[2].trigger('click');
      const input = w.get('[aria-label="全局搜索"]');
      await input.setValue('未知站');
      expect(w.text()).toContain('没有匹配');
      await input.setValue('松林');
      await input.trigger('keydown', { key: 'Enter' });
      expect(w.get('h1').text()).toBe('松林');
      expect(w.find('.si-results').exists()).toBe(false);
      await w.get('.si-back').trigger('click');
      expect(w.find('[aria-label="上传日历站点"]').exists()).toBe(true);
      expect(w.findAll('.si-cell')).toHaveLength(365);
    } finally {
      w.unmount();
    }
  });
});
