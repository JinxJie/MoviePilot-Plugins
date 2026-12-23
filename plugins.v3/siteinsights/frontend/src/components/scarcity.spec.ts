import { mount } from '@vue/test-utils';
import { describe, expect, it } from 'vitest';
import SiteScarcity from './SiteScarcity.vue';

describe('站点详情做种稀缺度', () => {
  it('展示分布条与分组占比，无数据时给出提示', async () => {
    const wrapper = mount(SiteScarcity, {
      props: {
        rows: [
          { label: '独种', count: 1, size: 100 },
          { label: '普通', count: 3, size: 300 },
        ],
      },
    });
    expect(wrapper.text()).toContain('做种稀缺度');
    expect(wrapper.text()).toContain('4 个');
    expect(wrapper.findAll('.si-scarcity-stack i')).toHaveLength(2);
    expect(wrapper.text()).toContain('独种 · 1 个（25.0%）');
    expect(wrapper.text()).toContain('普通 · 3 个（75.0%）');
    await wrapper.setProps({ rows: [] });
    expect(wrapper.text()).toContain('没有可用的做种人数明细');
  });
});
