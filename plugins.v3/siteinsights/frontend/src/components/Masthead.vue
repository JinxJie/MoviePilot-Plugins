<script setup lang="ts">
import SiteIcon from './SiteIcon.vue';
import SiteRow from './SiteRow.vue';
import { computed, onActivated, onBeforeUnmount, onDeactivated, onMounted, ref } from 'vue';
import {
  fmt,
  homepage,
  monitorAge,
  monitorAnniversary,
  monitorClosedDays,
  pageAge,
  type MonitorMeta,
  type Profile,
  type Site,
} from '../model';
import { featureFor } from './siteFeatures';
const props = defineProps<{
  sites: Site[];
  site?: Site;
  today?: string;
  profile?: Profile | null;
  active: string;
  busy: boolean;
  refreshing?: boolean;
  ready: boolean;
  canClose: boolean;
  monitor?: MonitorMeta | null;
  monitorEnabled?: boolean;
  favorite?: boolean;
  saving?: boolean;
  groups?: Record<string, string>;
}>();
const siteAge = computed(() => (props.site ? pageAge(props.site.joined, props.today || '') : ''));
const siteFeature = computed(() => (props.site ? featureFor(props.site) : ''));
const monitorOn = computed(() => props.monitorEnabled !== false);
const siteMonitor = computed(() => props.site?.monitor ?? null);
const home = computed(() =>
  props.site && siteMonitor.value?.status !== 'closed' ? homepage(props.site.url) : undefined,
);
const monitorAgeText = computed(() =>
  siteMonitor.value ? monitorAge(siteMonitor.value, props.today || '') : '',
);
const monitorAnniv = computed(() => monitorAnniversary(siteMonitor.value, props.today || ''));
const monitorClosed = computed(() => monitorClosedDays(siteMonitor.value, props.today || ''));
const monitorTone = computed(() => {
  const status = siteMonitor.value?.status;
  return status === 'healthy' ? 'ok' : status === 'critical' ? 'bad' : 'muted';
});
const monitorStatusText = computed(() => {
  const monitor = siteMonitor.value;
  if (monitor) {
    if (monitor.status_text) return monitor.status_text;
    return (
      { healthy: '运行中', critical: '故障中', closed: '已关站', unknown: '状态未知' }[
        monitor.status
      ] || '状态未知'
    );
  }
  return props.monitor && !props.monitor.fetched_at ? '监护数据获取中' : '监护未收录';
});
const monitorMetaParts = computed<string[]>(() => {
  const monitor = siteMonitor.value;
  if (!monitor) {
    return [
      props.monitor && !props.monitor.fetched_at ? '正在获取站点监护数据…' : '未收录站点监护数据',
    ];
  }
  const parts: string[] = [];
  if (monitor.open_time) parts.push(`开站 ${monitor.open_time}`);
  if (monitor.status === 'closed' && monitor.close_time) parts.push(`关站 ${monitor.close_time}`);
  if (monitorAgeText.value) parts.push(monitorAgeText.value);
  if (monitor.status !== 'closed' && monitorAnniv.value) {
    parts.push(
      monitorAnniv.value.today
        ? '今天站庆'
        : `下次站庆 ${monitorAnniv.value.date}（${monitorAnniv.value.long}）`,
    );
  }
  return parts;
});
const monitorSourceParts = computed<string[]>(() => {
  const meta = props.monitor;
  if (!meta || !meta.fetched_at) return [];
  let source = meta.source_url || 'savept.icu';
  try {
    source = new URL(source).host;
  } catch {
    /* 保留原始数据源文本 */
  }
  const parts = [`监护数据来自 ${source}`, `更新于 ${meta.fetched_at}`];
  if (meta.warning) parts.push(meta.warning);
  return parts;
});
type LifeNode = { title: string; sub: string; kind: 'open' | 'now' | 'next' | 'closed' | 'last' };
const lifeNodes = computed<LifeNode[] | null>(() => {
  const monitor = siteMonitor.value;
  if (!monitor || !monitor.open_time) return null;
  const open: LifeNode = {
    title: `开站 ${monitor.open_time}`,
    sub: monitorAgeText.value,
    kind: 'open',
  };
  if (monitor.status === 'closed') {
    const closed: LifeNode = {
      title: monitor.close_time ? `关站 ${monitor.close_time}` : '已关站',
      sub: monitorClosed.value != null ? `已关站 ${monitorClosed.value} 天` : '',
      kind: 'closed',
    };
    const last: LifeNode = {
      title: monitor.close_time ? `最后数据 ${monitor.close_time}` : '不再更新',
      sub: '不再更新',
      kind: 'last',
    };
    return [open, closed, last];
  }
  const now: LifeNode = {
    title: `今天 ${props.today || ''}`.trim(),
    sub: `站点${monitorStatusText.value}`,
    kind: 'now',
  };
  if (!monitorAnniv.value) return [open, now];
  const next: LifeNode = {
    title: `下次站庆 ${monitorAnniv.value.date}`,
    sub: monitorAnniv.value.today ? '今天' : `还有 ${monitorAnniv.value.days} 天`,
    kind: 'next',
  };
  return [open, now, next];
});
function retentionText(site: Site) {
  const retention = site.retention;
  if (!retention) return '';
  if (retention.state === 'exempt') return '已保号';
  if (retention.state === 'pending') return '待确认';
  if (retention.state === 'disabled' || retention.state === 'unconfigured')
    return retention.label || '';
  return (retention.label || '').replace('距上次动向', '').trim();
}
function retentionTone(site: Site) {
  const state = site.retention?.state;
  if (state === 'exempt') return 'ok';
  if (state === 'overdue') return 'bad';
  if (state === 'pending' || state === 'ok') return 'ret';
  return 'muted';
}
const siteBonus = computed(() => {
  const point = props.site?.history.at(-1);
  return point?.bonus != null ? fmt(point.bonus, 'bonus') : '';
});
const signedText = computed(() => {
  if (props.site?.signed_today === true) return '今日已签到';
  if (props.site?.signed_today === false) return '今日未签到';
  return '';
});
const emit = defineEmits<{
  navigate: [tab: string];
  open: [id: string];
  level: [id: string];
  refresh: [];
  settings: [tab?: string];
  close: [];
  favorite: [id: string];
}>();
const now = ref(new Date());
const date = new Intl.DateTimeFormat('zh-CN', {
  year: 'numeric',
  month: 'long',
  day: 'numeric',
  weekday: 'long',
});
const greeting = computed(() => {
  const h = now.value.getHours();
  return h < 6 ? '夜深了' : h < 12 ? '早上好' : h < 14 ? '中午好' : h < 18 ? '下午好' : '晚上好';
});
let timer: ReturnType<typeof setInterval> | undefined;
function stop() {
  clearInterval(timer);
  timer = undefined;
}
function start() {
  if (timer !== undefined) return;
  now.value = new Date();
  timer = setInterval(() => (now.value = new Date()), 30000);
}
onMounted(start);
onActivated(start);
onDeactivated(stop);
onBeforeUnmount(stop);
const query = ref('');
type QuickLink = {
  key: string;
  label: string;
  kind: 'page' | 'settings';
  target: string;
  keywords: string;
};
const QUICK_LINKS: QuickLink[] = [
  {
    key: 'page-overview',
    label: '总览',
    kind: 'page',
    target: '总览',
    keywords: '总览 数据 趋势 排行 指标 曲线 流量 分享率',
  },
  {
    key: 'page-sites',
    label: '站点',
    kind: 'page',
    target: '站点',
    keywords: '站点 卡片 列表 目录 筛选 收藏',
  },
  {
    key: 'page-signin',
    label: '签到',
    kind: 'page',
    target: '签到',
    keywords: '签到 打卡 矩阵 记录 登录',
  },
  {
    key: 'set-appearance',
    label: '外观与显示',
    kind: 'settings',
    target: '外观与显示',
    keywords: '外观 主题 浅色 深色 系统 周期 指标 站点视图 隐私 用户名',
  },
  {
    key: 'set-scope',
    label: '统计范围',
    kind: 'settings',
    target: '统计范围',
    keywords: '统计范围 刷新 间隔 代理 排除 分组 分享率',
  },
  {
    key: 'set-monitor',
    label: '站点监护',
    kind: 'settings',
    target: '站点监护',
    keywords: '站点监护 监护 savept 存活 开站 关站 站庆 内站 外站',
  },
  {
    key: 'set-retention',
    label: '站点保号',
    kind: 'settings',
    target: '站点保号',
    keywords: '站点保号 保号 站规 保留等级 动向 提醒 阈值',
  },
  {
    key: 'set-signin',
    label: '自动签到',
    kind: 'settings',
    target: '自动签到',
    keywords: '自动签到 签到 模拟登录 队列 重试 cron 优选',
  },
  {
    key: 'set-reports',
    label: '统计报告',
    kind: 'settings',
    target: '统计报告',
    keywords: '统计报告 日报 周报 月报 通知 定时表达式 站庆倒计时 健康检查 排行',
  },
  {
    key: 'set-thresholds',
    label: '异常阈值',
    kind: 'settings',
    target: '异常阈值',
    keywords: '异常阈值 阈值 最低分享率 过期 做种骤降 上传无增长',
  },
];
function hostOf(url?: string) {
  if (!url) return '';
  try {
    return new URL(url).hostname.replace(/^www\./, '');
  } catch {
    return '';
  }
}
function siteSearchFields(s: Site): [string | undefined, string][] {
  const monitor = s.monitor;
  return [
    [s.name, '名称'],
    [s.username, '账号'],
    [s.level, '等级'],
    [props.groups?.[s.id], '分组'],
    [featureFor(s), '特色'],
    [hostOf(s.url), '域名'],
    [s.url, '网址'],
    [s.joined, '注册'],
    [s.alerts.join(' '), '告警'],
    [s.retention?.label, '保号'],
    [monitor?.name, '监护'],
    [monitor?.domain, '域名'],
    [(monitor?.aliases || []).join(' '), '域名'],
    [monitor?.site_type, '类型'],
    [monitor?.status_text, '状态'],
    [monitor?.open_time, '开站'],
    [monitor?.close_time, '关站'],
    [monitor?.anniversary_text, '站庆'],
  ];
}
function siteMatches(s: Site, q: string) {
  return siteSearchFields(s).some(([value]) => value?.toLocaleLowerCase().includes(q));
}
const results = computed(() => {
  const q = query.value.trim().toLocaleLowerCase();
  if (!q) return [];
  return props.sites
    .filter((s) => siteMatches(s, q))
    .sort((a, b) => {
      const an = a.name.toLocaleLowerCase().includes(q) ? 0 : 1;
      const bn = b.name.toLocaleLowerCase().includes(q) ? 0 : 1;
      return an - bn || a.name.localeCompare(b.name);
    });
});
function matchHint(s: Site) {
  const q = query.value.trim().toLocaleLowerCase();
  if (!q || s.name.toLocaleLowerCase().includes(q)) return '';
  for (const [value, label] of siteSearchFields(s)) {
    if (!value || label === '名称') continue;
    if (value.toLocaleLowerCase().includes(q)) {
      const text = value.replace(/\s+/g, ' ').trim();
      return `${label}：${text.length > 14 ? `${text.slice(0, 14)}…` : text}`;
    }
  }
  return '';
}
const quickResults = computed(() => {
  const q = query.value.trim().toLocaleLowerCase();
  if (!q) return [];
  return QUICK_LINKS.filter(
    (item) =>
      item.label.toLocaleLowerCase().includes(q) || item.keywords.toLocaleLowerCase().includes(q),
  ).slice(0, 5);
});
function closeSearch() {
  query.value = '';
}
function choose(s?: Site) {
  if (!s) return;
  closeSearch();
  emit('open', s.id);
}
function runQuick(item: QuickLink) {
  closeSearch();
  if (item.kind === 'page') emit('navigate', item.target);
  else emit('settings', item.target);
}
function enterSearch() {
  if (results.value.length) choose(results.value[0]);
  else if (quickResults.value.length) runQuick(quickResults.value[0]);
}
function blur(event: FocusEvent) {
  if (!(event.currentTarget as HTMLElement).contains(event.relatedTarget as Node | null))
    closeSearch();
}
</script>
<template>
  <header class="si-mast">
    <div class="si-brand">
      <img src="../siteinsights.svg" alt="" />
      SiteInsights
    </div>
    <nav class="si-segment" aria-label="工作台">
      <button
        v-for="tab in ['总览', '站点', '签到']"
        :key="tab"
        :aria-pressed="active === tab && !site"
        @click="emit('navigate', tab)"
      >
        {{ tab }}
      </button>
    </nav>
    <div class="si-actions">
      <div v-if="!site" class="si-search" @focusout="blur" @keydown.esc.stop="query = ''">
        <svg aria-hidden="true" viewBox="0 0 24 24">
          <circle cx="10" cy="10" r="7" />
          <path d="m15 15 6 6" />
        </svg>
        <input
          v-model="query"
          aria-label="全局搜索"
          type="search"
          placeholder="搜索站点、账号或功能"
          autocomplete="off"
          @keydown.enter.prevent="!$event.isComposing && enterSearch()"
        />
        <div v-if="query.trim()" class="si-results">
          <template v-if="quickResults.length">
            <div class="si-results-group">页面与设置</div>
            <button
              v-for="item in quickResults"
              :key="item.key"
              type="button"
              class="si-quick-row"
              @mousedown.prevent
              @click="runQuick(item)"
            >
              <span class="si-quick-mark" :class="item.kind">
                <svg v-if="item.kind === 'page'" viewBox="0 0 24 24">
                  <rect x="4" y="4" width="16" height="16" rx="4" />
                  <path d="M8 10h8M8 14h5" />
                </svg>
                <svg v-else viewBox="0 0 24 24">
                  <path d="M4 7h10M18 7h2M4 17h2M10 17h10" />
                  <circle cx="16" cy="7" r="2" />
                  <circle cx="8" cy="17" r="2" />
                </svg>
              </span>
              <span class="si-quick-text"
                ><b>{{ item.label }}</b
                ><small>{{ item.kind === 'page' ? '页面' : '设置' }}</small></span
              >
            </button>
          </template>
          <template v-if="results.length">
            <div class="si-results-group">站点 · {{ results.length }}</div>
            <SiteRow
              v-for="s in results"
              :key="s.id"
              :name="s.name"
              @mousedown.prevent
              @open="choose(s)"
            >
              <span class="si-site-label"><SiteIcon :site="s" small />{{ s.name }}</span>
              <small>{{ matchHint(s) || s.level }}</small></SiteRow
            >
          </template>
          <span v-if="!results.length && !quickResults.length" role="status"
            >没有匹配的站点或功能</span
          >
        </div>
      </div>
      <div class="si-tools">
        <button
          :aria-label="refreshing ? '正在刷新站点数据' : '刷新全部站点数据'"
          :title="refreshing ? '正在刷新站点数据' : '刷新全部站点数据'"
          :aria-busy="refreshing"
          :disabled="busy || refreshing"
          @click="emit('refresh')"
        >
          <svg viewBox="0 0 24 24"><path d="M20 11a8 8 0 1 0-2 6M20 4v7h-7" /></svg>
        </button>
        <button aria-label="设置" :disabled="!ready || busy" @click="emit('settings')">
          <svg viewBox="0 0 24 24">
            <path d="M3 6h6m4 0h8M3 12h11m4 0h3M3 18h3m4 0h11" />
            <circle cx="11" cy="6" r="2" />
            <circle cx="16" cy="12" r="2" />
            <circle cx="8" cy="18" r="2" />
          </svg>
        </button>
        <button v-if="canClose" type="button" aria-label="关闭" title="关闭" @click="emit('close')">
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6 6 18" /></svg>
        </button>
      </div>
    </div>
  </header>
  <div class="si-context">
    <div class="si-hello" :class="{ 'si-hello--monitor': site && monitorOn }">
      <button v-if="site" class="si-back" @click="emit('navigate', active)">
        ‹ 返回{{ active }}
      </button>
      <section
        v-if="site && monitorOn"
        class="si-mhero"
        :class="siteMonitor?.status === 'closed' ? 'si-mhero--closed' : `si-mhero--${monitorTone}`"
        :data-monitor-status="siteMonitor?.status || 'unknown'"
      >
        <div class="si-mhero-top">
          <h1 class="si-site-label si-mhero-title"><SiteIcon :site="site" />{{ site.name }}</h1>
          <span class="si-mpill si-mpill--status" :class="`si-mpill--${monitorTone}`"
            ><i class="si-mdot"></i>{{ monitorStatusText }}</span
          >
          <span v-if="siteMonitor?.site_type" class="si-mpill si-mpill--type">{{
            siteMonitor.site_type
          }}</span>
          <button
            v-if="site.level"
            type="button"
            class="si-level-link"
            :aria-label="`查看 ${site.name} 等级信息`"
            @click="emit('level', site.id)"
          >
            {{ site.level }}
          </button>
          <div class="si-mhero-actions">
            <button
              v-if="!saving"
              :aria-pressed="!!favorite"
              :aria-label="`${favorite ? '取消收藏' : '收藏'} ${site.name}`"
              class="si-star"
              @click="emit('favorite', site.id)"
            >
              {{ favorite ? '★' : '☆' }}
            </button>
            <a
              v-if="home"
              class="si-mhero-btn"
              :href="home"
              target="_blank"
              rel="noopener noreferrer"
              >访问站点 ↗</a
            >
          </div>
        </div>
        <div v-if="!lifeNodes" class="si-mhero-sub">
          <template v-for="(part, i) in monitorMetaParts" :key="part"
            ><span v-if="i" class="si-msep"> · </span
            ><span class="si-mseg">{{ part }}</span></template
          >
        </div>
        <p v-if="siteFeature" class="si-site-feature si-site-feature-detail">
          <span class="tag">站点特色</span><span class="txt">{{ siteFeature }}</span>
        </p>
        <div class="si-mhero-badges">
          <span v-if="siteAge" class="si-mpill si-mpill--age">P龄 {{ siteAge }}</span>
          <span
            v-if="retentionText(site)"
            class="si-mpill"
            :class="`si-mpill--${retentionTone(site)}`"
            >{{ retentionText(site) }}</span
          >
          <span
            v-if="signedText"
            class="si-mpill"
            :class="`si-mpill--${signedText.includes('未') ? 'muted' : 'ok'}`"
            >{{ signedText }}</span
          >
          <span v-if="siteBonus" class="si-mpill si-mpill--muted">积分 {{ siteBonus }}</span>
        </div>
        <div
          v-if="lifeNodes"
          class="si-mlife"
          :class="{ 'si-mlife--closed': siteMonitor?.status === 'closed' }"
        >
          <template v-for="(node, i) in lifeNodes" :key="node.title">
            <div v-if="i" class="si-mlife-track"></div>
            <div class="si-mlife-node" :class="`si-mlife-node--${node.kind}`">
              <b>{{ node.title }}</b
              ><span v-if="node.sub">{{ node.sub }}</span>
            </div>
          </template>
        </div>
        <div v-if="monitorSourceParts.length" class="si-msrc">
          <template v-for="(part, i) in monitorSourceParts" :key="part"
            ><span v-if="i" class="si-msep"> · </span
            ><span class="si-mseg">{{ part }}</span></template
          >
        </div>
      </section>
      <template v-else>
        <h1 class="si-site-label">
          <SiteIcon v-if="site" :site="site" />{{
            site?.name ?? (profile?.name ? `${greeting}，${profile.name}` : '欢迎回来')
          }}
        </h1>
        <div class="si-muted">
          <template v-if="site"
            ><template v-if="site.username">{{ site.username }}</template
            ><template v-if="site.username && site.level"> · </template
            ><button
              v-if="site.level"
              type="button"
              class="si-level-link"
              :aria-label="`查看 ${site.name} 等级信息`"
              @click="emit('level', site.id)"
            >
              {{ site.level }}</button
            ><template v-if="site.level"> · </template
            ><template v-if="site.joined"
              >加入于 {{ site.joined.slice(0, 10)
              }}<template v-if="siteAge">
                · <span class="si-pageage-inline">P龄 {{ siteAge }}</span></template
              ></template
            ><span v-else class="si-muted">P龄 —</span></template
          ><template v-else>{{ date.format(now) }} · {{ sites.length }} 个站点</template>
        </div>
        <p v-if="site && siteFeature" class="si-site-feature si-site-feature-detail">
          <span class="tag">站点特色</span><span class="txt">{{ siteFeature }}</span>
        </p>
      </template>
    </div>
  </div>
</template>
<style scoped>
.si-mast {
  position: sticky;
  top: var(--si-top);
  z-index: 5;
  background: var(--card);
}
.si-context {
  position: relative;
  z-index: 3;
  padding-inline: 12px;
}
.si-mast {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(255px, 30%) minmax(0, 1fr);
  align-items: center;
  gap: 22px 12px;
}
.si-context {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  align-items: center;
  gap: 22px 12px;
}
.si-brand,
.si-search,
.si-results .si-site-row {
  display: flex;
  align-items: center;
  gap: 9px;
}
.si-brand {
  font-size: 19px;
  font-weight: 740;
  letter-spacing: -0.04em;
}
.si-brand img {
  width: 30px;
  height: auto;
  flex: none;
}
.si-mast .si-segment {
  border-radius: 30px;
}
.si-mast .si-segment button {
  border-radius: 24px;
}
.si-mast .si-segment button[aria-pressed='true'] {
  background: var(--text);
  color: var(--bg);
}
.si-actions {
  grid-column: 3;
  grid-row: 1;
  justify-self: end;
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 10px;
  min-width: 0;
  max-width: 100%;
}
.si-tools {
  justify-self: end;
  flex: none;
}
.si-hello {
  grid-column: 1/-1;
  min-width: 0;
}
.si-search {
  position: relative;
  flex: 0 1 232px;
  width: 232px;
  min-width: 110px;
}
.si-search svg {
  position: absolute;
  left: 13px;
  top: 50%;
  width: 16px;
  height: 16px;
  margin-top: -8px;
  fill: none;
  stroke: var(--muted);
  stroke-width: 2;
  pointer-events: none;
}
.si-search input[type='search'] {
  width: 100%;
  height: 40px;
  padding: 0 14px 0 35px;
  border-radius: 20px;
  background: var(--card);
  border: 1px solid var(--sep);
  font-size: 13px;
  line-height: 1.2;
}
.si-search input::placeholder {
  color: var(--muted);
}
.si-results {
  position: absolute;
  z-index: 4;
  top: calc(100% + 6px);
  right: 0;
  width: 100%;
  min-width: 232px;
  max-height: 245px;
  overflow: auto;
  background: var(--card);
  border: 1px solid var(--sep);
  border-radius: 18px;
  padding: 8px;
  box-shadow: 0 18px 35px #0003;
}
.si-results .si-site-row,
.si-results > span {
  width: 100%;
  color: var(--text);
  justify-content: space-between;
  padding: 11px;
  text-align: left;
  border-radius: 12px;
}
.si-results small {
  color: var(--muted);
  flex: none;
  max-width: 58%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.si-results-group {
  padding: 6px 10px 3px;
  font-size: 10px;
  font-weight: 700;
  letter-spacing: 0.12em;
  color: var(--muted);
  text-transform: uppercase;
}
.si-quick-row {
  display: flex;
  align-items: center;
  gap: 9px;
  width: 100%;
  padding: 8px 10px;
  border-radius: 12px;
  text-align: left;
  color: var(--text);
}
.si-quick-row:hover,
.si-quick-row:focus-visible {
  background: var(--track);
}
.si-quick-mark {
  display: grid;
  place-items: center;
  width: 26px;
  height: 26px;
  border-radius: 8px;
  background: var(--tint);
  color: var(--blue);
  flex: none;
}
.si-quick-mark.settings {
  background: color-mix(in srgb, var(--purple) 14%, transparent);
  color: var(--purple);
}
.si-quick-mark svg {
  width: 14px;
  height: 14px;
  fill: none;
  stroke: currentColor;
  stroke-width: 1.8;
  stroke-linecap: round;
  stroke-linejoin: round;
}
.si-quick-text {
  display: grid;
  gap: 0;
  min-width: 0;
}
.si-quick-text b {
  font-size: 12.5px;
  font-weight: 650;
}
.si-quick-text small {
  font-size: 10.5px;
  color: var(--muted);
}
.si-results .si-site-row:hover,
.si-results .si-site-row:focus-within {
  background: var(--track);
}
@container insights (max-width:960px) {
  /* 移动端固定两行：第一行 品牌图标 + 搜索框 + 工具，第二行 分段导航（不再随滚动收起） */
  .si-mast.si-mast {
    grid-template-columns: auto minmax(0, 1fr) auto;
    grid-template-rows: 34px 36px;
    align-items: center;
    align-content: start;
    gap: 8px 6px;
    padding: 9px 10px;
  }
  .si-mast .si-brand {
    grid-column: 1;
    grid-row: 1;
    font-size: 0;
    gap: 0;
  }
  .si-mast .si-brand img {
    width: 24px;
    height: 24px;
  }
  .si-mast .si-actions {
    display: contents;
  }
  .si-mast nav {
    grid-column: 1/-1;
    grid-row: 2;
    width: 100%;
    max-width: none;
    min-width: 0;
  }
  .si-mast .si-segment {
    padding: 3px;
    max-width: none;
  }
  .si-mast .si-segment button {
    padding: 5px 0;
    font-size: 13px;
    min-height: 30px;
  }
  .si-mast .si-search {
    grid-column: 2;
    grid-row: 1;
    flex: none;
    width: 100%;
    min-width: 0;
  }
  .si-mast .si-search svg {
    left: 11px;
    width: 14px;
    height: 14px;
    margin-top: -7px;
  }
  .si-mast .si-search input[type='search'] {
    height: 34px;
    padding: 0 10px 0 30px;
    border-radius: 17px;
    font-size: 13px;
  }
  .si-mast .si-tools {
    grid-column: 3;
    grid-row: 1;
    justify-self: end;
    gap: 4px;
  }
  .si-mast .si-tools button {
    width: 34px;
    height: 34px;
  }
  .si-mast .si-tools svg {
    width: 18px;
    height: 18px;
  }
}
@container insights (max-width:770px) {
  .si-context {
    padding-inline: 0;
    gap: 12px 5px;
  }
}
@container insights (max-width:300px) {
  .si-mast .si-brand {
    display: none;
  }
  .si-mast .si-tools button {
    width: 30px;
    height: 30px;
  }
  .si-mast .si-tools svg {
    width: 16px;
    height: 16px;
  }
  .si-mast .si-segment button {
    font-size: 12px;
    padding: 4px 0;
  }
}
.si-tools button[aria-busy='true'] svg {
  animation: si-tool-spin 0.9s linear infinite;
}
@keyframes si-tool-spin {
  to {
    transform: rotate(360deg);
  }
}
@media (prefers-reduced-motion: reduce) {
  .si-tools button[aria-busy='true'] svg {
    animation: none;
  }
}
.si-context:has(.si-hello--monitor) {
  grid-template-columns: minmax(0, 1fr);
  grid-template-areas:
    'back'
    'hero';
  gap: 8px;
}
</style>
