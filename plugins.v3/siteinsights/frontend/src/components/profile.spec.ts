import { flushPromises, mount } from '@vue/test-utils';
import { describe, expect, it, vi } from 'vitest';
import AppPage from './AppPage.vue';
import ProfileDialog from './ProfileDialog.vue';
import { profileSummary, settings, type Point, type Site } from '../model';

const today = '2026-12-31';
const TiB = 1024 ** 4;
function point(overrides: Partial<Point> = {}): Point {
  return {
    day: today,
    issue: '',
    upload: 0,
    download: 0,
    ratio: null,
    seeding: 0,
    size: 0,
    bonus: 0,
    leeching: 0,
    unread: 0,
    up: null,
    down: null,
    seed_delta: null,
    size_delta: null,
    bonus_delta: null,
    ...overrides,
  };
}
function site(id: string, overrides: Partial<Site> = {}, latest?: Partial<Point> | null): Site {
  return {
    id,
    name: `站点${id}`,
    icon: `icon-${id}`,
    username: 'alice',
    level: 'User',
    joined: '',
    updated: `${today} 12:00:00`,
    alerts: [],
    scarcity: [],
    history: latest === null ? [] : [point(latest)],
    ...overrides,
  };
}

describe('PT 档案汇总', () => {
  it('按指标汇总全部站点并列出贡献前三', () => {
    const sites = [
      site(
        '1',
        { joined: '2025-03-17', level: 'Veteran', hourly_bonus: 300 },
        {
          upload: 3.5 * TiB,
          download: TiB,
          seeding: 100,
          size: 5 * TiB,
          bonus: 2_500_000,
          bonus_delta: 2400,
        },
      ),
      site(
        '2',
        { joined: '2025-06-23', level: 'User' },
        {
          upload: 2 * TiB,
          download: TiB,
          seeding: 50,
          size: 3 * TiB,
          bonus: 500_000,
          bonus_delta: 1200,
        },
      ),
      site(
        '3',
        { joined: '2026-01-01', level: 'User' },
        {
          upload: TiB,
          download: 0,
          seeding: 20,
          size: TiB,
          bonus: 0,
        },
      ),
      site('4', { level: '' }, null),
    ];
    const rows = profileSummary(sites, today);
    expect(rows.map((r) => r.key)).toEqual([
      'sites',
      'releases',
      'upload',
      'download',
      'seeding',
      'size',
      'bonus',
      'hourly',
      'ratio',
      'pageage',
    ]);
    const by = Object.fromEntries(rows.map((r) => [r.key, r]));
    expect(by.sites.value).toBe('4');
    expect(by.sites.unit).toBe('站');
    expect(by.sites.top).toEqual([]);
    expect(by.sites.note).toBe('已采集快照 3 站 · 覆盖等级 2 种');
    expect(by.releases.value).toBe('—');
    expect(by.releases.top).toEqual([]);
    expect(by.releases.note).toBe('个人中心未显示发布数');
    expect(by.upload.value).toBe('6.5');
    expect(by.upload.unit).toBe('TiB');
    expect(by.upload.top.map((t) => [t.name, t.value])).toEqual([
      ['站点1', '3.5 TiB'],
      ['站点2', '2 TiB'],
      ['站点3', '1 TiB'],
    ]);
    expect(by.upload.top[0].icon).toBe('icon-1');
    expect(by.download.value).toBe('2');
    expect(by.download.top.map((t) => t.value)).toEqual(['1 TiB', '1 TiB']);
    expect(by.seeding.value).toBe('170');
    expect(by.seeding.unit).toBe('个');
    expect(by.seeding.top.map((t) => t.value)).toEqual(['100', '50', '20']);
    expect(by.size.value).toBe('9');
    expect(by.size.top.map((t) => t.value)).toEqual(['5 TiB', '3 TiB', '1 TiB']);
    expect(by.bonus.value).toBe('3.00');
    expect(by.bonus.unit).toBe('M');
    expect(by.bonus.top.map((t) => t.value)).toEqual(['2.50 M', '500.00 K']);
    expect(by.hourly.value).toBe('350');
    expect(by.hourly.unit).toBe('');
    expect(by.hourly.top.map((t) => t.value)).toEqual(['300', '50']);
    expect(by.ratio.value).toBe('3.25');
    expect(by.ratio.top.map((t) => t.value)).toEqual(['3.50', '2.00']);
    expect(by.pageage.value).toBe('1 年 9 个月');
    expect(by.pageage.top.map((t) => t.value)).toEqual(['1 年 9 个月', '1 年 6 个月', '11 个月']);
  });

  it('发布数接入后自动参与汇总，缺数据时给出说明', () => {
    const rows = profileSummary(
      [
        site('1', { releases: 12 }, { upload: TiB, download: TiB }),
        site('2', { releases: 5 }, { upload: 0, download: 0 }),
      ],
      today,
    );
    const by = Object.fromEntries(rows.map((r) => [r.key, r]));
    expect(by.releases.value).toBe('17');
    expect(by.releases.unit).toBe('个');
    expect(by.releases.top.map((t) => [t.name, t.value])).toEqual([
      ['站点1', '12'],
      ['站点2', '5'],
    ]);
    // 站点明确报告 0 时仍展示 0，并注明已采集站点数
    const zeros = Object.fromEntries(
      profileSummary(
        [
          site('1', { releases: 0 }, { upload: TiB, download: TiB }),
          site('2', { releases: 0 }, { upload: TiB, download: TiB }),
        ],
        today,
      ).map((r) => [r.key, r]),
    );
    expect(zeros.releases.value).toBe('0');
    expect(zeros.releases.unit).toBe('个');
    expect(zeros.releases.top).toEqual([]);
    expect(zeros.releases.note).toBe('已采集 2 站发布数');
    const empty = Object.fromEntries(
      profileSummary([site('1', {}, null)], today).map((r) => [r.key, r]),
    );
    expect(empty.upload.value).toBe('—');
    expect(empty.upload.note).toBe('暂无快照数据');
    expect(empty.hourly.value).toBe('—');
    expect(empty.hourly.note).toBe('暂无魔力增量数据');
    expect(empty.ratio.value).toBe('—');
    expect(empty.ratio.note).toBe('暂无下载记录');
    expect(empty.pageage.value).toBe('—');
    expect(empty.pageage.note).toBe('缺少注册时间');
  });

  it('点击总P龄胶囊打开 PT 档案弹窗并可关闭', async () => {
    const rows = [
      site(
        '1',
        { joined: '2025-03-17' },
        {
          upload: 2 * TiB,
          download: TiB,
          seeding: 100,
          size: 3 * TiB,
          bonus: 2_000_000,
          bonus_delta: 2400,
        },
      ),
      site(
        '2',
        { joined: '2025-06-23' },
        {
          upload: TiB,
          download: TiB,
          seeding: 50,
          size: 2 * TiB,
          bonus: 500_000,
          bonus_delta: 1200,
        },
      ),
    ];
    const api = {
      get: vi.fn(async (path: string) => {
        if (path.endsWith('/preferences')) return settings({});
        return {
          today,
          sites: rows,
          profile: null,
          owner: { name: 'Alex', avatar: '', email: 'alex@example.org' },
          identities: {
            usernames: [
              { value: 'jiediao', count: 48 },
              { value: 'diaojie', count: 3 },
            ],
            emails: [
              { value: 'jiediao1995@gmail.com', count: 40 },
              { value: '244017248@qq.com', count: 2 },
            ],
          },
        };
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
      expect(chip.element.tagName).toBe('BUTTON');
      expect(chip.attributes('aria-haspopup')).toBe('dialog');
      await chip.trigger('click');
      await vi.waitFor(() => expect(page.find('[role="dialog"]').exists()).toBe(true));
      const dialog = page.get('[role="dialog"]');
      expect(dialog.classes()).toContain('sp-poster');
      // 标题展示各站最常用的用户名与邮箱，其余身份默认折叠。
      expect(dialog.text()).toContain('jiediao');
      expect(dialog.text()).toContain('jiediao1995@gmail.com');
      // 主用户名与邮箱后不再显示站点计数徽标。
      expect(dialog.find('.sp-count').exists()).toBe(false);
      expect(dialog.text()).not.toContain('48 站');
      expect(dialog.text()).not.toContain('40 站');
      expect(dialog.text()).not.toContain('Alex');
      expect(dialog.findAll('.sp-alias')).toHaveLength(0);
      expect(dialog.text()).not.toContain('244017248@qq.com');
      const more = dialog.get('.sp-more');
      expect(more.text()).toContain('1 个其他用户名');
      expect(more.text()).toContain('1 个其他邮箱');
      await more.trigger('click');
      await flushPromises();
      const expanded = page.get('[role="dialog"]');
      expect(expanded.findAll('.sp-alias')).toHaveLength(2);
      expect(expanded.text()).toContain('diaojie');
      expect(expanded.text()).toContain('244017248@qq.com');
      expect(dialog.text()).toContain('总P龄');
      expect(dialog.text()).toContain('1 年 9 个月');
      expect(dialog.findAll('.sp-row')).toHaveLength(11);
      const thead = dialog.get('.sp-thead');
      expect(thead.text()).toContain('指标 / 汇总值');
      expect(thead.findAll('.sp-rank').map((el) => el.text().trim())).toEqual([
        'TOP 1',
        'TOP 2',
        'TOP 3',
      ]);
      // TOP 1/2/3 前使用金银铜奖杯图标。
      expect(thead.findAll('.sp-trophy').map((el) => el.classes())).toEqual([
        ['sp-trophy', 'm1'],
        ['sp-trophy', 'm2'],
        ['sp-trophy', 'm3'],
      ]);
      expect(dialog.get('.sp-foot').text()).not.toContain('仅作邀请申请展示');
      expect(dialog.get('.sp-foot').text()).not.toContain('折算');
      // 标题头像使用插件图标，右上角提供一键截图按钮
      expect(dialog.get('.sp-avatar img').attributes('src')).toBeTruthy();
      expect(dialog.find('.sp-shot').exists()).toBe(true);
      expect(dialog.get('.sp-shot').attributes('aria-label')).toContain('一键截图');
      const icons = dialog.findAll('.sp-icon img');
      expect(icons.length).toBeGreaterThan(0);
      expect(icons[0].attributes('src')).toBe('icon-1');
      expect(dialog.text()).toContain('2 TiB');
      expect(page.get('.si-root').classes()).toContain('si-dialog-open');
      await page.get('button[aria-label="关闭 PT 档案"]').trigger('click');
      await flushPromises();
      expect(page.find('[role="dialog"]').exists()).toBe(false);
      expect(page.get('.si-root').classes()).not.toContain('si-dialog-open');
      // Esc 同样可以关闭
      await chip.trigger('click');
      await vi.waitFor(() => expect(page.find('[role="dialog"]').exists()).toBe(true));
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
      await flushPromises();
      expect(page.find('[role="dialog"]').exists()).toBe(false);
    } finally {
      page.unmount();
    }
  });

  it('没有站点身份汇总时回退到宿主账号且不显示折叠入口', () => {
    const dialog = mount(ProfileDialog, {
      props: {
        sites: [site('1', { joined: '2025-03-17' }, { upload: TiB, download: TiB })],
        today,
        profile: { name: 'Alex', avatar: '', email: 'alex@example.org' },
        generated: `${today} 12:00:00`,
        closeLabel: '关闭 PT 档案',
      },
      global: { stubs: { teleport: true } },
    });
    try {
      expect(dialog.text()).toContain('Alex');
      expect(dialog.text()).toContain('alex@example.org');
      expect(dialog.find('.sp-more').exists()).toBe(false);
      expect(dialog.find('.sp-count').exists()).toBe(false);
    } finally {
      dialog.unmount();
    }
  });
});

describe('低隐私站点', () => {
  it('配置清洗：最多 3 个、去重、只接受 https 链接', () => {
    const cfg = settings({
      low_privacy_sites: [
        {
          id: '10',
          name: '观众',
          uid: '29756',
          link: 'https://audiences.me/userdetails.php?id=29756',
        },
        {
          id: '10',
          name: '观众',
          uid: '29756',
          link: 'https://audiences.me/userdetails.php?id=29756',
        },
        { id: '11', name: '坏链接', uid: '1', link: 'javascript:alert(1)' },
        { id: '12', name: '无 UID', uid: '', link: 'https://a.invalid/' },
        {
          id: '13',
          name: '家园',
          uid: '132629',
          link: 'https://hdhome.org/userdetails.php?id=132629',
        },
        { id: '14', name: '朱雀', uid: '2046', link: 'https://zhuque.in/user/info/2046' },
        { id: '15', name: '莫妮卡', uid: '5962', link: 'https://monikadesign.uk/users/jiediao' },
      ],
    });
    expect(cfg.low_privacy_sites.map((item) => item.id)).toEqual(['10', '13', '14']);
  });

  it('筛选、加入、复制、移除与上限，并保存到插件配置', async () => {
    const clipboard = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, 'clipboard', {
      value: { writeText: clipboard },
      configurable: true,
    });
    const rows = [
      site(
        '1',
        {
          name: '观众',
          uid: '29756',
          low_privacy: 'https://audiences.me/userdetails.php?id=29756',
          joined: '2025-03-17',
        },
        { upload: TiB, download: TiB },
      ),
      site(
        '2',
        {
          name: '家园',
          uid: '132629',
          low_privacy: 'https://hdhome.org/userdetails.php?id=132629',
        },
        { upload: TiB, download: TiB },
      ),
      site(
        '3',
        {
          name: '莫妮卡',
          uid: '5962',
          low_privacy: 'https://monikadesign.uk/users/jiediao',
        },
        { upload: TiB, download: TiB },
      ),
      site('4', { name: '皇后', uid: '', low_privacy: '' }, { upload: TiB, download: TiB }),
    ];
    const put = vi.fn(async () => ({ success: true }));
    const api = {
      get: vi.fn(async (path: string) => {
        if (path.endsWith('/preferences')) return settings({});
        return {
          today,
          sites: rows,
          profile: null,
          owner: { name: 'Alex', avatar: '', email: 'alex@example.org' },
          identities: { usernames: [], emails: [] },
        };
      }),
      put,
    };
    const page = mount(AppPage, {
      props: { pluginId: 'Demo', api },
      global: { stubs: { teleport: true } },
    });
    try {
      await flushPromises();
      await page.get('.si-pageage').trigger('click');
      await vi.waitFor(() => expect(page.find('[role="dialog"]').exists()).toBe(true));
      const lp = () => page.get('[role="dialog"] .sp-row--lp');
      expect(lp().text()).toContain('低隐私站点');
      expect(lp().text()).toContain('0/3');
      await lp().get('.sp-slot-add').trigger('click');
      await flushPromises();
      expect(lp().find('.sp-picker').exists()).toBe(true);
      const options = lp().findAll('.sp-option');
      expect(options).toHaveLength(4);
      expect(options[3].attributes('disabled')).toBeDefined();
      expect(options[3].text()).toContain('未读到 UID');
      const input = lp().get('input[aria-label="筛选低隐私站点"]');
      await input.setValue('5962');
      await flushPromises();
      expect(lp().findAll('.sp-option')).toHaveLength(1);
      await lp().get('input[aria-label="筛选低隐私站点"]').trigger('keydown', { key: 'Enter' });
      await flushPromises();
      expect(lp().findAll('.sp-chip')).toHaveLength(1);
      expect(lp().text()).toContain('莫妮卡');
      expect(lp().text()).toContain('5962');
      expect(put).toHaveBeenCalledTimes(1);
      const saved = (put.mock.calls[0] as unknown[])[1] as {
        low_privacy_sites: { id: string; uid: string; link: string }[];
      };
      expect(saved.low_privacy_sites).toEqual([
        {
          id: '3',
          name: '莫妮卡',
          uid: '5962',
          link: 'https://monikadesign.uk/users/jiediao',
        },
      ]);
      // 点击标签复制低隐私链接并提示
      await lp().get('.sp-chip').trigger('click');
      await flushPromises();
      expect(clipboard).toHaveBeenCalledWith('https://monikadesign.uk/users/jiediao');
      expect(page.get('[role="dialog"] .sp-toast').text()).toContain(
        '已复制低隐私链接 · 莫妮卡 5962',
      );
      // 筛选框保持展开，直接继续加满 3 个：+ 位消失且计数 3/3
      await lp().findAll('.sp-option:not([disabled])')[0].trigger('click');
      await flushPromises();
      await lp().findAll('.sp-option:not([disabled])')[0].trigger('click');
      await flushPromises();
      expect(lp().findAll('.sp-chip')).toHaveLength(3);
      expect(lp().text()).toContain('3/3');
      expect(lp().find('.sp-slot-add').exists()).toBe(false);
      expect(put).toHaveBeenCalledTimes(3);
      // 移除一个后空位 + 重新出现
      await lp().get('.sp-chip-x').trigger('click');
      await flushPromises();
      expect(lp().findAll('.sp-chip')).toHaveLength(2);
      expect(lp().find('.sp-slot-add').exists()).toBe(true);
      expect(put).toHaveBeenCalledTimes(4);
    } finally {
      page.unmount();
    }
  });
});

describe('一键截图与原生桥保存', () => {
  function stubCanvas() {
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({
      scale: vi.fn(),
      drawImage: vi.fn(),
    } as unknown as CanvasRenderingContext2D);
    vi.spyOn(HTMLCanvasElement.prototype, 'toBlob').mockImplementation((callback) => {
      callback(new Blob(['png'], { type: 'image/png' }));
    });
    vi.stubGlobal(
      'Image',
      class {
        onload: (() => void) | null = null;
        onerror: (() => void) | null = null;
        set src(_value: string) {
          window.setTimeout(() => this.onload?.(), 0);
        }
      },
    );
  }
  async function mountDialog(device: Record<string, unknown>) {
    const dialog = mount(ProfileDialog, {
      props: {
        sites: [site('1', { joined: '2025-03-17' }, { upload: TiB, download: TiB })],
        today,
        profile: { name: 'Alex', avatar: '', email: 'alex@example.org' },
        native: { device },
        generated: `${today} 12:00:00`,
        closeLabel: '关闭 PT 档案',
      },
      global: { stubs: { teleport: true } },
    });
    await flushPromises();
    return dialog;
  }

  it('App 原生桥优先保存到相册并提示结果', async () => {
    stubCanvas();
    const checkPermission = vi.fn().mockResolvedValue({ permission: 'photos', status: 'granted' });
    const saveMedia = vi
      .fn()
      .mockResolvedValue({ saved: true, mimeType: 'image/png', destination: 'photos' });
    const dialog = await mountDialog({ checkPermission, saveMedia });
    try {
      await dialog.get('.sp-shot').trigger('click');
      await flushPromises();
      await new Promise((resolve) => window.setTimeout(resolve, 30));
      await flushPromises();
      expect(checkPermission).toHaveBeenCalledWith('photos', { request: true });
      expect(saveMedia).toHaveBeenCalledTimes(1);
      const payload = (saveMedia.mock.calls[0] as unknown[])[0] as {
        base64: string;
        mimeType: string;
        fileName: string;
      };
      expect(payload.mimeType).toBe('image/png');
      expect(payload.fileName).toMatch(/^siteinsights-profile-\d+\.png$/);
      expect(typeof payload.base64).toBe('string');
      expect(dialog.get('.sp-toast').text()).toContain('已保存到相册');
    } finally {
      dialog.unmount();
      vi.unstubAllGlobals();
    }
  });

  it('相册权限被拒绝时不保存并提示', async () => {
    stubCanvas();
    const checkPermission = vi.fn().mockResolvedValue({ permission: 'photos', status: 'denied' });
    const saveMedia = vi.fn();
    const dialog = await mountDialog({ checkPermission, saveMedia });
    try {
      await dialog.get('.sp-shot').trigger('click');
      await flushPromises();
      await new Promise((resolve) => window.setTimeout(resolve, 30));
      await flushPromises();
      expect(saveMedia).not.toHaveBeenCalled();
      expect(dialog.get('.sp-toast').text()).toContain('未获得相册权限');
    } finally {
      dialog.unmount();
      vi.unstubAllGlobals();
    }
  });

  it('导出按 3 倍分辨率栅格化，用 CSS transform 放大而不依赖 viewBox 缩放', async () => {
    let svgSrc = '';
    const captured: { canvas: HTMLCanvasElement | null } = { canvas: null };
    const drawImage = vi.fn();
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockImplementation(function (
      this: HTMLCanvasElement,
    ) {
      captured.canvas = this;
      return { drawImage } as unknown as CanvasRenderingContext2D;
    } as unknown as HTMLCanvasElement['getContext']);
    vi.spyOn(HTMLCanvasElement.prototype, 'toBlob').mockImplementation((callback) => {
      callback(new Blob(['png'], { type: 'image/png' }));
    });
    vi.stubGlobal(
      'Image',
      class {
        onload: (() => void) | null = null;
        onerror: (() => void) | null = null;
        set src(value: string) {
          svgSrc = decodeURIComponent(value.slice(value.indexOf(',') + 1));
          window.setTimeout(() => this.onload?.(), 0);
        }
      },
    );
    const widthSpy = vi.spyOn(HTMLElement.prototype, 'offsetWidth', 'get').mockReturnValue(800);
    const heightSpy = vi.spyOn(HTMLElement.prototype, 'scrollHeight', 'get').mockReturnValue(600);
    const saveMedia = vi
      .fn()
      .mockResolvedValue({ saved: true, mimeType: 'image/png', destination: 'photos' });
    const dialog = await mountDialog({ saveMedia });
    try {
      await dialog.get('.sp-shot').trigger('click');
      await flushPromises();
      await new Promise((resolve) => window.setTimeout(resolve, 30));
      await flushPromises();
      expect(
        svgSrc.startsWith('<svg xmlns="http://www.w3.org/2000/svg" width="2400" height="1800">'),
      ).toBe(true);
      expect(svgSrc).toContain('<foreignObject x="0" y="0" width="2400" height="1800">');
      expect(svgSrc).toContain('transform:scale(3);transform-origin:0 0');
      expect(captured.canvas?.width).toBe(2400);
      expect(captured.canvas?.height).toBe(1800);
      expect(drawImage).toHaveBeenCalledTimes(1);
      expect(drawImage.mock.calls[0].slice(1)).toEqual([0, 0, 2400, 1800]);
      expect(saveMedia).toHaveBeenCalledTimes(1);
    } finally {
      dialog.unmount();
      widthSpy.mockRestore();
      heightSpy.mockRestore();
      vi.restoreAllMocks();
      vi.unstubAllGlobals();
    }
  });

  it('无 saveMedia 时回退系统分享，取消时提示已取消', async () => {
    stubCanvas();
    const share = vi.fn().mockResolvedValue({ outcome: 'cancelled' });
    const dialog = await mountDialog({ share });
    try {
      await dialog.get('.sp-shot').trigger('click');
      await flushPromises();
      await new Promise((resolve) => window.setTimeout(resolve, 30));
      await flushPromises();
      expect(share).toHaveBeenCalledTimes(1);
      const payload = (share.mock.calls[0] as unknown[])[0] as {
        base64: string;
        mimeType: string;
        fileName: string;
      };
      expect(payload.mimeType).toBe('image/png');
      expect(dialog.get('.sp-toast').text()).toContain('已取消保存');
    } finally {
      dialog.unmount();
      vi.unstubAllGlobals();
    }
  });
});

describe('用户名旁一键复制', () => {
  it('复制主用户名与主邮箱，折叠的其他身份不复制', async () => {
    const clipboard = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, 'clipboard', {
      value: { writeText: clipboard },
      configurable: true,
    });
    const dialog = mount(ProfileDialog, {
      props: {
        sites: [site('1', { joined: '2025-03-17' }, { upload: TiB, download: TiB })],
        today,
        profile: null,
        identities: {
          usernames: [
            { value: 'jiediao', count: 41 },
            { value: 'diaojie', count: 4 },
          ],
          emails: [
            { value: 'jiediao1995@gmail.com', count: 27 },
            { value: '244017248@qq.com', count: 3 },
          ],
        },
        generated: `${today} 12:00:00`,
        closeLabel: '关闭 PT 档案',
      },
      global: { stubs: { teleport: true } },
    });
    try {
      const button = dialog.get('.sp-copy-id');
      expect(button.attributes('aria-label')).toContain('复制用户名与邮箱');
      await button.trigger('click');
      await flushPromises();
      expect(clipboard).toHaveBeenCalledTimes(1);
      expect(clipboard).toHaveBeenCalledWith('用户名：jiediao\n邮箱：jiediao1995@gmail.com');
      const copied = clipboard.mock.calls[0][0] as string;
      expect(copied).not.toContain('diaojie');
      expect(copied).not.toContain('244017248@qq.com');
      expect(dialog.get('.sp-copy-id').classes()).toContain('is-copied');
      expect(dialog.get('.sp-toast').text()).toBe('已复制用户名与邮箱');
    } finally {
      dialog.unmount();
    }
  });

  it('只有用户名时仅复制用户名并给出对应提示', async () => {
    const clipboard = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, 'clipboard', {
      value: { writeText: clipboard },
      configurable: true,
    });
    const dialog = mount(ProfileDialog, {
      props: {
        sites: [site('1', { joined: '2025-03-17' }, { upload: TiB, download: TiB })],
        today,
        profile: null,
        identities: {
          usernames: [{ value: 'jiediao', count: 2 }],
          emails: [],
        },
        generated: `${today} 12:00:00`,
        closeLabel: '关闭 PT 档案',
      },
      global: { stubs: { teleport: true } },
    });
    try {
      await dialog.get('.sp-copy-id').trigger('click');
      await flushPromises();
      expect(clipboard).toHaveBeenCalledWith('用户名：jiediao');
      expect(dialog.get('.sp-toast').text()).toBe('已复制用户名');
    } finally {
      dialog.unmount();
    }
  });

  it('没有任何身份信息时不显示复制按钮', () => {
    const dialog = mount(ProfileDialog, {
      props: {
        sites: [site('1', { joined: '2025-03-17' }, { upload: TiB, download: TiB })],
        today,
        profile: null,
        identities: { usernames: [], emails: [] },
        generated: `${today} 12:00:00`,
        closeLabel: '关闭 PT 档案',
      },
      global: { stubs: { teleport: true } },
    });
    try {
      expect(dialog.find('.sp-copy-id').exists()).toBe(false);
    } finally {
      dialog.unmount();
    }
  });
});
