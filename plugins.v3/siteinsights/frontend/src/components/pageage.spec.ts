import { flushPromises, mount } from '@vue/test-utils';
import { describe, expect, it, vi } from 'vitest';
import AppPage from './AppPage.vue';
import Directory from './Directory.vue';
import Masthead from './Masthead.vue';
import { pageAge, settings, totalPageAge, type Site } from '../model';

const today = '2026-12-23';
function site(id: string, joined: string): Site {
  return {
    id,
    name: `站点${id}`,
    icon: '',
    url: `https://site${id}.invalid/`,
    username: 'alice',
    level: 'User',
    joined,
    updated: `${today} 12:00:00`,
    alerts: [],
    scarcity: [],
    history: [
      {
        day: today,
        issue: '',
        up: 10,
        down: 2,
        upload: 100,
        download: 20,
        ratio: 5,
        seeding: 0,
        size: 0,
        bonus: 0,
        leeching: 0,
        unread: 0,
        seed_delta: 0,
        size_delta: 0,
        bonus_delta: 0,
      },
    ],
  };
}

describe('P 龄', () => {
  it('按年/月/天格式化，缺失或未来日期返回空', () => {
    expect(pageAge('2025-03-17 15:45:37', today)).toBe('1 年 9 个月');
    expect(pageAge('2025-06-23', today)).toBe('1 年 6 个月');
    expect(pageAge('2025-11-20', today)).toBe('1 年 1 个月');
    expect(pageAge('2025-11-24', today)).toBe('1 年');
    expect(pageAge('2025-12-23', today)).toBe('1 年');
    expect(pageAge('2026-01-01', today)).toBe('11 个月');
    expect(pageAge('2026-11-28', today)).toBe('25 天');
    expect(pageAge(today, today)).toBe('今天');
    expect(pageAge('', today)).toBe('');
    expect(pageAge('2026-12-24', today)).toBe('');
    expect(pageAge('not-a-date', today)).toBe('');
  });

  it('总 P 龄取最早注册站点，忽略缺失记录', () => {
    const sites = [site('1', ''), site('2', '2025-06-23'), site('3', '2025-03-17 15:45:37')];
    const info = totalPageAge(sites, today);
    expect(info?.label).toBe('1 年 9 个月');
    expect(info?.site.id).toBe('3');
    expect(info?.day).toBe('2025-03-17');
    expect(totalPageAge([site('1', '')], today)).toBeNull();
  });

  it('总览标题旁显示总 P 龄，站点卡片与详情显示各站 P 龄', async () => {
    const rows = [site('1', '2025-06-23 23:22:04'), site('2', ''), site('3', '2025-03-17')];
    const api = {
      get: vi.fn(async (path: string) => {
        if (path.endsWith('/preferences')) return settings({});
        return { today, sites: rows, profile: { name: 'Alex', avatar: '' } };
      }),
      put: vi.fn(),
    };
    const page = mount(AppPage, {
      props: { pluginId: 'Demo', api },
      global: { stubs: { teleport: true } },
    });
    try {
      await flushPromises();
      const chip = page.get('.si-pageage');
      expect(chip.text()).toContain('总P龄');
      expect(chip.text()).toContain('1 年 9 个月');
      expect(chip.attributes('title')).toContain('2025-03-17');
    } finally {
      page.unmount();
    }
    const directory = mount(Directory, {
      props: { sites: rows, config: settings(), today, saving: false },
    });
    try {
      const subs = directory.findAll('.si-msub--dim');
      expect(subs).toHaveLength(3);
      expect(subs[0].text()).toContain('P龄 1 年 6 个月');
      expect(subs[1].text()).not.toContain('P龄');
      expect(subs[2].text()).toContain('P龄 1 年 9 个月');
      expect(directory.text()).not.toContain('入站时间未知');
    } finally {
      directory.unmount();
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
      const cells = legacy.findAll('.si-pageage-cell');
      expect(cells).toHaveLength(3);
      expect(cells[0].text()).toContain('P龄');
      expect(cells[0].text()).toContain('1 年 6 个月');
      expect(cells[1].text()).toContain('—');
      expect(cells[2].text()).toContain('1 年 9 个月');
    } finally {
      legacy.unmount();
    }
    const detail = mount(Masthead, {
      props: {
        sites: rows,
        site: rows[0],
        today,
        active: '总览',
        busy: false,
        ready: true,
        canClose: false,
      },
    });
    try {
      expect(detail.text()).toContain('P龄 1 年 6 个月');
    } finally {
      detail.unmount();
    }
    const legacyDetail = mount(Masthead, {
      props: {
        sites: rows,
        site: rows[0],
        today,
        active: '总览',
        busy: false,
        ready: true,
        canClose: false,
        monitorEnabled: false,
      },
    });
    try {
      expect(legacyDetail.text()).toContain('加入于 2025-06-23');
      expect(legacyDetail.text()).toContain('P龄 1 年 6 个月');
    } finally {
      legacyDetail.unmount();
    }
    const missing = mount(Masthead, {
      props: {
        sites: [rows[1]],
        site: rows[1],
        today,
        active: '总览',
        busy: false,
        ready: true,
        canClose: false,
        monitorEnabled: false,
      },
    });
    try {
      expect(missing.text()).toContain('P龄 —');
    } finally {
      missing.unmount();
    }
  });

  it('隐私模式隐藏 P 龄', async () => {
    const rows = [site('1', '2025-06-23')];
    const api = {
      get: vi.fn(async (path: string) => {
        if (path.endsWith('/preferences')) return settings({ privacy: true });
        return { today, sites: rows, profile: null };
      }),
      put: vi.fn(),
    };
    const page = mount(AppPage, {
      props: { pluginId: 'Demo', api },
      global: { stubs: { teleport: true } },
    });
    try {
      await flushPromises();
      expect(page.find('.si-pageage').exists()).toBe(false);
    } finally {
      page.unmount();
    }
  });
});
