import { mount } from '@vue/test-utils';
import { describe, expect, it } from 'vitest';
import { settings, type Site } from '../model';
import Directory from './Directory.vue';
import Masthead from './Masthead.vue';
import { featureFor } from './siteFeatures';

function site(name: string, url = ''): Site {
  return {
    id: name,
    name,
    icon: '',
    url,
    username: 'alice',
    level: '',
    joined: '',
    updated: '',
    alerts: [],
    scarcity: [],
    history: [],
  };
}

describe('站点特色说明', () => {
  it('按站名、别名与域名匹配特色，未收录站点返回空', () => {
    expect(featureFor({ name: '熊猫高清' })).toContain('有声书');
    expect(featureFor({ name: '我堡' })).toContain('分享率要求');
    expect(featureFor({ name: 'Unknown', url: 'https://pt.keepfrds.com/' })).toContain('x265');
    expect(featureFor({ name: 'Unknown' })).toBe('');
    expect(featureFor({ name: 'HD-Torrents' })).toContain('老牌高清站');
    expect(featureFor({ name: '红豆饭' })).toBe('综合转载站');
    expect(featureFor({ name: '蝴蝶' })).toBe('华中科技大学');
    expect(featureFor({ name: 'Depth Studio' })).toBe('官组');
  });

  it('站点卡片在站名后内联显示特色，隐私模式隐藏', () => {
    const sites = [site('熊猫高清', 'https://pandapt.net/'), site('不存在站')];
    const w = mount(Directory, {
      props: { sites, config: settings(), today: '2026-12-29', saving: false },
    });
    try {
      expect(w.get('.si-name-feat').text()).toBe('官组，压制，有声书，音乐');
      expect(w.findAll('.si-name-feat')).toHaveLength(1);
      expect(w.get('.si-name-feat').attributes('title')).toBe('官组，压制，有声书，音乐');
    } finally {
      w.unmount();
    }
    const masked = mount(Directory, {
      props: {
        sites,
        config: settings({ privacy: true }),
        today: '2026-12-29',
        saving: false,
      },
    });
    try {
      expect(masked.find('.si-name-feat').exists()).toBe(false);
    } finally {
      masked.unmount();
    }
  });

  it('站点详情显示完整站点特色条', () => {
    const s = site('熊猫高清', 'https://pandapt.net/');
    const w = mount(Masthead, {
      props: { sites: [s], site: s, active: '站点', busy: false, ready: true, canClose: false },
    });
    try {
      const feature = w.get('.si-site-feature-detail');
      expect(feature.text()).toContain('站点特色');
      expect(feature.text()).toContain('官组，压制，有声书，音乐');
    } finally {
      w.unmount();
    }
  });
});
