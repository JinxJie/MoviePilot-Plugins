import { mount, flushPromises } from '@vue/test-utils';
import { describe, expect, it, vi } from 'vitest';
import AppPage from './AppPage.vue';
import { settings } from '../model';

const today = '2026-12-14';
const sites = ['海湾站', '松林站', '晴空站'].map((name, i) => ({
  id: String(i + 1),
  name,
  username: `test${i}`,
  level: 'Power User',
  alerts: [] as string[],
  scarcity: [],
  history: [
    {
      day: today,
      upload: 120 - i,
      download: 30,
      ratio: i + 1,
      seeding: 45 - i,
      size: 300,
      bonus: 10 - i,
      up: 10 - i,
      down: 4 + i,
      leeching: 0,
      unread: 0,
    },
  ],
}));

async function render() {
  const api = {
    get: vi.fn(async (path: string) => {
      if (path.endsWith('/preferences')) return settings();
      return { today, sites, profile: null };
    }),
    put: vi.fn(),
    post: vi.fn(async () => ({})),
  };
  const w = mount(AppPage, {
    props: { pluginId: 'Demo', api },
    global: { stubs: { teleport: true } },
  });
  await flushPromises();
  return w;
}

describe('站点目录返回', () => {
  it('从站点目录进入详情后返回，恢复当前站点滚动位置并保留搜索、筛选与排序', async () => {
    const w = await render();
    try {
      const nav = w.findAll('.si-mast > nav button').find((b) => b.text() === '站点')!;
      await nav.trigger('click');
      await flushPromises();
      const root = w.get('.si-root').element as HTMLElement;
      const search = w.get<HTMLInputElement>('input[aria-label="搜索站点"]');
      await search.setValue('站');
      const sort = w.get<HTMLSelectElement>('select[aria-label="排序"]');
      await sort.setValue('分享率');
      const filter = w.get<HTMLSelectElement>('select[aria-label="筛选"]');
      await filter.setValue('正常');
      const cards = () => w.findAll('article[data-directory-site]');
      expect(cards()).toHaveLength(3);
      root.scrollTop = 360;

      await cards()[1].get('.si-name-open').trigger('click');
      await flushPromises();
      expect(w.find('.si-back').text()).toContain('返回站点');
      // 模拟详情页把根容器滚回顶部。
      root.scrollTop = 0;

      await w.get('.si-back').trigger('click');
      await flushPromises();
      expect(root.scrollTop).toBe(360);
      expect(w.get<HTMLInputElement>('input[aria-label="搜索站点"]').element.value).toBe('站');
      expect(w.get<HTMLSelectElement>('select[aria-label="排序"]').element.value).toBe('分享率');
      expect(w.get<HTMLSelectElement>('select[aria-label="筛选"]').element.value).toBe('正常');
      expect(cards()).toHaveLength(3);
    } finally {
      w.unmount();
    }
  });

  it('从总览进入站点目录时仍回到顶部并按默认顺序展示', async () => {
    const w = await render();
    try {
      const nav = w.findAll('.si-mast > nav button').find((b) => b.text() === '站点')!;
      await nav.trigger('click');
      await flushPromises();
      expect(w.findAll('article[data-directory-site]')).toHaveLength(3);
      expect(w.get<HTMLSelectElement>('select[aria-label="排序"]').element.value).toBe('默认');
    } finally {
      w.unmount();
    }
  });
});
