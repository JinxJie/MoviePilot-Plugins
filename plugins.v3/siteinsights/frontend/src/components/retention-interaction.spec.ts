import { flushPromises, mount } from '@vue/test-utils';
import { describe, expect, it, vi } from 'vitest';
import { settings, type Retention, type Site } from '../model';
import RetentionDetail from './RetentionDetail.vue';
import RetentionSettings from './RetentionSettings.vue';
import SiteStatus from './SiteStatus.vue';
import Directory from './Directory.vue';

const today = '2026-12-14';
const config = settings({ retention: true });
function site(id: string, state: Retention['state'], remaining: number | null = null): Site {
  return {
    id,
    name: `测试站${id}`,
    history: [],
    alerts: [],
    scarcity: [],
    username: '',
    level: '',
    joined: '',
    updated: '',
    icon: '',
    url: 'https://example.invalid/',
    retention: {
      state,
      remaining,
      revision: 'initial',
      days: 30,
      last: '',
      due: '',
      label: '',
      reason: '等级信息',
      source: '手动确认（私密来源）',
    },
  };
}
function detail() {
  const post = vi.fn(async (path: string) =>
    path.endsWith('/refresh-login')
      ? { saved: false, message: '未读取到个人中心日期，请手动补录。' }
      : { saved: true, message: '已记录' },
  );
  const wrapper = mount(RetentionDetail, {
    props: {
      config,
      api: { post, get: vi.fn(), put: vi.fn() },
      pluginId: 'SiteInsightsClone',
      site: site('1', 'pending'),
      today,
      busy: false,
    },
  });
  return { wrapper, post };
}

describe('逐站保号', () => {
  it('补录日期须二次确认，修改日期或账号后重新确认，成功才刷新', async () => {
    const { wrapper: w, post } = detail();
    await flushPromises();
    const manual = () => w.findAll('button').find((button) => button.text().includes('确认这一'))!;
    const date = w.get('input[type=date]');
    await date.setValue('2026-12-15');
    expect(manual().attributes('disabled')).toBeDefined();
    await date.setValue('2026-12-12');
    await manual().trigger('click');
    expect(w.text()).toContain('确认并刷新');
    await date.setValue('2026-12-13');
    expect(w.text()).not.toContain('确认并刷新');
    await manual().trigger('click');
    const updated = site('1', 'pending');
    updated.retention!.revision = 'updated';
    await w.setProps({ site: updated });
    expect(w.text()).not.toContain('确认并刷新');
    await manual().trigger('click');
    expect(
      post.mock.calls.filter(([path]) => String(path).endsWith('/confirm-login')),
    ).toHaveLength(0);
    await w
      .findAll('button')
      .find((button) => button.text().includes('确认并刷新'))!
      .trigger('click');
    await flushPromises();
    expect(post).toHaveBeenCalledWith('plugin/SiteInsightsClone/confirm-login', {
      site_id: '1',
      day: '2026-12-13',
      revision: 'updated',
    });
    expect(w.emitted('refresh')).toHaveLength(1);
    w.unmount();
  });
  it('打开详情自动读取个人中心，成功后刷新并提示', async () => {
    const post = vi.fn(async (path: string) =>
      path.endsWith('/refresh-login')
        ? { saved: true, last_login: '2026-12-10', message: '已读取站点个人中心的最近登录日期。' }
        : { saved: false, message: '未读取' },
    );
    const w = mount(RetentionDetail, {
      props: {
        config,
        api: { post, get: vi.fn(), put: vi.fn() },
        pluginId: 'SiteInsights',
        site: site('1', 'pending'),
        today,
        busy: false,
      },
    });
    await flushPromises();
    expect(post).toHaveBeenCalledWith('plugin/SiteInsights/refresh-login', { site_id: '1' });
    expect(w.text()).toContain('已读取站点个人中心的最近登录日期');
    expect(w.emitted('refresh')).toHaveLength(1);
    w.unmount();
  });
  it('隐私模式隐藏依据与链接，提交失败可重试', async () => {
    const { wrapper: w, post } = detail();
    await flushPromises();
    await w.setProps({ config: settings({ retention: true, privacy: true }) });
    expect(w.find('a').exists()).toBe(false);
    expect(w.text()).not.toMatch(/等级信息|手动确认（私密来源）/);
    post.mockImplementation(async (path: string) =>
      path.endsWith('/refresh-login')
        ? { saved: false, message: '未读取' }
        : { saved: false, message: '请刷新后重试' },
    );
    const manual = () => w.findAll('button').find((button) => button.text().includes('确认这一'))!;
    await manual().trigger('click');
    await w
      .findAll('button')
      .find((button) => button.text().includes('确认并刷新'))!
      .trigger('click');
    await flushPromises();
    expect(w.findAll('[role=status]').some((node) => node.text().includes('请刷新后重试'))).toBe(
      true,
    );
    expect(w.emitted('refresh')).toBeUndefined();
    const retry = w.findAll('button').find((button) => button.text().includes('确认并刷新'))!;
    expect(retry.attributes('disabled')).toBeUndefined();
    await w
      .findAll('button')
      .find((button) => button.text() === '取消')!
      .trigger('click');
    expect(manual().attributes('disabled')).toBeUndefined();
    w.unmount();
  });
  it('开启即跟随全局，保留旧站点停用设置，清除旧签到选项', async () => {
    const legacy = { enabled: false, days: 60, exempt: [], periods: {}, allow_signin: true };
    const w = mount(RetentionSettings, {
      attachTo: document.body,
      props: {
        config: settings({ retention_rules: { '1': legacy } }),
        failed: false,
        sites: [
          { id: '1', name: '甲' },
          { id: '2', name: '乙' },
        ],
      },
    });
    expect(w.get('fieldset').isVisible()).toBe(false);
    expect(w.find('[name=allow_signin]').exists()).toBe(false);
    await w.get('[name=retention]').setValue(true);
    expect(w.get('fieldset').isVisible()).toBe(true);
    expect(w.vm.collect()).toMatchObject({
      retention: true,
      retention_notify: false,
      retention_period: 30,
      retention_community: false,
    });
    expect(w.text()).toContain('跟随全局');
    expect(w.text()).toContain('签到成功不算登录');
    await w.get('[name=retention_period]').setValue(0);
    expect(w.vm.collect()).toBeUndefined();
    await w.get('[name=retention_period]').setValue(45);
    await w.get('[name=retention_community]').setValue(true);
    const result = w.vm.collect();
    expect(result).toMatchObject({
      retention_period: 45,
      retention_community: true,
      retention_rules: { '1': { enabled: false, days: 60 } },
    });
    expect(result?.retention_rules['2']).toBeUndefined();
    expect(result?.retention_rules['1']).not.toHaveProperty('allow_signin');
    await w.get('[name=retention]').setValue(false);
    expect(w.vm.collect()?.retention).toBe(false);
    w.unmount();
  });
  it('建议经确认才合并，保留未返回站点，拒绝同名等级的冲突周期', async () => {
    const original = {
      enabled: true,
      days: 30,
      periods: { 'Power User': 60 },
      exempt: ['VIP'],
    };
    const w = mount(RetentionSettings, {
      props: {
        config: settings({ retention: true, retention_rules: { '1': original, '2': original } }),
        failed: false,
        sites: [
          {
            id: '1',
            name: '测试站',
            suggestion: { definition: 'demo.ts', levels: ['VIP', 'Master'] },
          },
        ],
      },
    });
    await w.get('input[name=retention_days]').setValue('1,7，3 7');
    await w.get('.suggestion button').trigger('click');
    expect(w.vm.collect()?.retention_rules['1'].exempt).toEqual(['VIP']);
    await w.get('.suggestion button').trigger('click');
    expect(w.vm.collect()).toMatchObject({
      retention_days: [7, 3, 1],
      retention_rules: { '1': { exempt: ['VIP', 'Master'] }, '2': original },
    });
    await w
      .findAll('button')
      .find((b) => b.text() === '添加等级')!
      .trigger('click');
    const inputs = w.findAll('.period-inputs');
    await inputs[1].get('input[type=text]').setValue('power   USER');
    await inputs[1].get('input[type=number]').setValue(12);
    expect(w.vm.collect()).toBeUndefined();
    w.unmount();
  });
  it('总览与站点列表临期优先，待确认单列，关闭监控后没有空筛选', async () => {
    const sites = [
      site('1', 'pending'),
      site('2', 'soon', 5),
      site('3', 'overdue', -2),
      site('4', 'soon', 1),
    ];
    const w = mount(SiteStatus, {
      props: { sites, today, api: { get: vi.fn(), put: vi.fn() }, pluginId: 'SiteInsights' },
    });
    await w.get('select').setValue('urgent');
    expect(w.text()).not.toContain('测试站1');
    expect(w.text()).toMatch(/测试站3.*测试站4.*测试站2/);
    w.unmount();
    const list = mount(Directory, { props: { sites, config, today, saving: false } });
    await list.get('select[aria-label=筛选]').setValue('保号待确认');
    expect(list.findAll('article')).toHaveLength(1);
    expect(list.get('article').text()).toContain('测试站1');
    await list.setProps({ config: settings() });
    expect(list.get('.si-filters').text()).not.toContain('保号');
    list.unmount();
  });
});
