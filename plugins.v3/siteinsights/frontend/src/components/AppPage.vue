<script setup lang="ts">
import SiteIcon from './SiteIcon.vue';
import SiteRow from './SiteRow.vue';
import SiteScarcity from './SiteScarcity.vue';
import {
  computed,
  defineAsyncComponent,
  getCurrentInstance,
  provide,
  ref,
  nextTick,
  watch,
  onActivated,
  onBeforeUnmount,
  onDeactivated,
} from 'vue';
import { useDayRefresh } from '../dayRefresh';
import { resolveTheme, useHostEnvironment } from '../hostEnv';
import {
  type Host,
  type Config,
  type LowPrivacySite,
  type NativeBridge,
  type Snapshot,
  type Metric,
  type RefreshStatus,
  type Site,
  payload,
  settings,
  load,
  range,
  approx,
  fmt,
  tone,
  score,
  sum,
  periodLabel,
  totalPageAge,
} from '../model';
import Trend from './Trend.vue';
import SharePanel from './SharePanel.vue';
import SiteStatus from './SiteStatus.vue';
import InsightCard from './InsightCard.vue';
import AnniversaryStrip from './AnniversaryStrip.vue';
import LimitRules from './LimitRules.vue';
import SiteRuleExcerpts from './SiteRuleExcerpts.vue';
import RetentionDetail from './RetentionDetail.vue';
import Masthead from './Masthead.vue';
import Summary from './Summary.vue';
import Directory from './Directory.vue';
import '../styles.css';
const SigninPanel = defineAsyncComponent(() => import('./SigninPanel.vue'));
const ConfigPage = defineAsyncComponent(() => import('./Config.vue'));
const LevelDialog = defineAsyncComponent(() => import('./LevelDialog.vue'));
const LimitRulesDialog = defineAsyncComponent(() => import('./LimitRulesDialog.vue'));
const InsightDialog = defineAsyncComponent(() => import('./InsightDialog.vue'));
const AnniversaryDialog = defineAsyncComponent(() => import('./AnniversaryDialog.vue'));
const StatusDialog = defineAsyncComponent(() => import('./StatusDialog.vue'));
const ShareDialog = defineAsyncComponent(() => import('./ShareDialog.vue'));
const RankingDialog = defineAsyncComponent(() => import('./RankingDialog.vue'));
const ProfileDialog = defineAsyncComponent(() => import('./ProfileDialog.vue'));
const props = defineProps<Host>();
const emit = defineEmits<{ close: [] }>();
const canClose = typeof getCurrentInstance()?.vnode.props?.onClose === 'function';
const { host } = useHostEnvironment(() => props.hostSdk);
// App 原生桥：优先宿主显式传入的 nativeHost，其次 hostSdk.native（浏览器宿主两者皆无）。
const nativeBridge = computed<NativeBridge | null>(() => {
  const legacy = (props as unknown as { nativeHost?: NativeBridge | null }).nativeHost;
  return legacy ?? props.hostSdk?.native ?? null;
});
const root = ref<HTMLElement>();
const config = ref(settings());
const theme = computed(() => resolveTheme(config.value.theme, host.value.theme));
// 弹窗通过 Teleport 挂到 body，注入同一份响应式主题，避免切屏后弹窗与页面深浅不一致。
provide('si-theme', theme);
const data = ref<Snapshot>({ today: '', sites: [] });
const loading = ref(false),
  saving = ref(false),
  error = ref(''),
  editing = ref(false);
const refreshing = ref(false),
  refreshNote = ref(''),
  refreshProgress = ref<{ done: number; total: number; current?: string } | null>(null);
let alive = true,
  firstActivation = true,
  refreshToken = 0;
const refreshStatusText = computed(() => {
  if (refreshing.value && refreshProgress.value) {
    const { done, total, current } = refreshProgress.value;
    if (!total) return '正在刷新站点数据…';
    return `正在刷新站点数据… ${done}/${total}${current ? ` · ${current}` : ''}`;
  }
  if (refreshing.value) return '正在刷新站点数据…';
  return refreshNote.value;
});
const active = ref('总览'),
  detailId = ref(''),
  selected = ref(''),
  metric = ref<Metric>('both');
// 从站点目录进入详情时记住当前站点与滚动位置，返回站点页时恢复而不是跳回顶部第一站。
const directoryReturn = ref<{ id: string; scrollTop: number } | null>(null);
const settingsTab = ref('外观与显示');
const rankBy = ref<Metric>('up'),
  rankDialog = ref(false),
  shareDialog = ref(false),
  statusDialog = ref(false),
  insightDialog = ref(false),
  anniversaryDialog = ref(false),
  limitDialog = ref(false),
  profileDialog = ref(false),
  levelId = ref(''),
  period = ref(7),
  start = ref(''),
  end = ref('');
const site = computed(() => data.value.sites.find((s) => s.id === detailId.value));
const levelSite = computed(() => data.value.sites.find((s) => s.id === levelId.value));
const sites = computed(() => (site.value ? [site.value] : data.value.sites));
const today = computed(() => data.value.today);
const pageAgeInfo = computed(() => totalPageAge(data.value.sites, today.value));
const earliest = computed(() => range(today.value, 365)[0]);
const days = computed(() =>
  period.value
    ? range(today.value, period.value)
    : range(today.value, 365).filter((d) => d >= start.value && d <= end.value),
);
const scope = computed(() => (selected.value ? [selected.value] : days.value));
const last = computed(() =>
  sites.value
    .map((s) => s.updated)
    .filter(Boolean)
    .sort()
    .at(-1),
);
const issues = computed(() => sites.value.filter((s) => s.alerts.length));
const ranking = computed(() => {
  const rows = sites.value
    .map((s) => ({ site: s, n: score(s, scope.value, rankBy.value) }))
    .filter((r): r is { site: Site; n: number } => r.n !== null)
    .sort((a, b) => b.n - a.n);
  const total = sum(rows.map((r) => Math.abs(r.n)));
  return rows.map((r) => ({ ...r, part: total ? (Math.abs(r.n) * 100) / total : 0 }));
});
const rankLabels = {
  up: '上传量',
  bonus: '魔力值',
  ratio: '分享率',
  down: '下载占比',
  net: '净上传',
  size: '做种体积',
  seeding: '做种数量',
} as const;
const rankLabel = computed(() => rankLabels[rankBy.value as keyof typeof rankLabels] ?? '上传量');
const rankRange = computed(() => {
  const base = selected.value || `${days.value[0]} 至 ${days.value.at(-1)}`;
  return !selected.value && ['size', 'seeding', 'ratio', 'bonus'].includes(rankBy.value)
    ? `${base} · 期末快照`
    : base;
});
const insight = computed(() => {
  const span = days.value.length;
  if (!span || span > 182 || selected.value) return '';
  const window = range(days.value.at(-1)!, span * 2);
  const valid = sites.value.filter(
    (s) =>
      s.history.filter((p) => p.day >= window[0] && p.day <= window.at(-1)! && p.up != null)
        .length ===
      span * 2,
  );
  const before = sum(valid.map((s) => score(s, window.slice(0, span), 'up')));
  const current = sum(valid.map((s) => score(s, days.value, 'up')));
  if (!before || current == null) return '';
  const change = current / before - 1;
  return `${valid.length} 站连续有记录，上传量比前 ${span} 天${change === 0 ? '持平' : `${change > 0 ? '增加' : '减少'} ${(Math.abs(change) * 100).toFixed(1)}%`}。`;
});
let generation = 0;
let historyToken = 0;
let historyPending = 0;
const historyDays = ref(7);
const configLoaded = ref(false);
function invalidateHistory() {
  // 让在途历史请求失效；整体刷新或切换实例时同时回到默认周期。
  historyToken++;
  historyPending = 0;
  historyDays.value = 7;
}
async function refresh(reset = false, days = historyDays.value) {
  const epoch = ++generation;
  invalidateHistory();
  loading.value = true;
  error.value = '';
  try {
    for (let attempt = 0; attempt < 2; attempt++) {
      try {
        const result = await load(props, days, configLoaded.value ? config.value : undefined);
        if (epoch !== generation) return;
        data.value = result.data;
        config.value = result.config;
        configLoaded.value = true;
        // 数据整体替换后，在途历史结果不再合并，按当前周期重新补全。
        historyToken++;
        historyPending = 0;
        historyDays.value = days;
        if (reset) {
          period.value = config.value.days;
          start.value = range(today.value, 30)[0];
          end.value = today.value;
        }
        void ensureHistory(period.value || 365);
        return;
      } catch {
        if (epoch !== generation) return;
        if (attempt === 0) {
          await new Promise((resolve) => window.setTimeout(resolve, 350));
          if (epoch !== generation) return;
        }
      }
    }
    error.value = '读取失败，请检查管理员权限或稍后重试。';
  } finally {
    if (epoch === generation) loading.value = false;
  }
}
async function ensureHistory(days: number) {
  const target = Math.max(7, Math.min(365, days || 365));
  if (!today.value || target <= historyDays.value) return;
  if (historyPending >= target) return;
  const token = ++historyToken;
  const epoch = generation;
  const pluginId = props.pluginId;
  historyPending = target;
  try {
    const result = await load(props, target, configLoaded.value ? config.value : undefined);
    if (!alive || token !== historyToken || epoch !== generation || props.pluginId !== pluginId)
      return;
    const fresh = new Map(result.data.sites.map((site) => [site.id, site]));
    data.value = {
      ...data.value,
      sites: data.value.sites.map((site) => {
        const updated = fresh.get(site.id);
        return updated ? { ...site, history: updated.history } : site;
      }),
      revision: result.data.revision || data.value.revision,
    };
    historyDays.value = target;
  } catch {
    // 历史补全失败时保留当前周期的数据，用户切换周期可再次触发。
  } finally {
    if (token === historyToken) historyPending = 0;
  }
}

async function runRefresh(force: boolean) {
  if (!props.api.post) {
    requestRefresh();
    return;
  }
  if (refreshing.value) return;
  const token = ++refreshToken;
  refreshing.value = true;
  refreshProgress.value = null;
  refreshNote.value = '';
  try {
    const path = `plugin/${props.pluginId}/refresh`;
    let status = payload<RefreshStatus>(await props.api.post(path, { force }));
    if (status?.started || status?.running) {
      refreshProgress.value = {
        done: status.done,
        total: status.total,
        current: status.current,
      };
      for (let i = 0; i < 900 && alive && token === refreshToken; i++) {
        await new Promise((resolve) => window.setTimeout(resolve, 1000));
        status = payload<RefreshStatus>(await props.api.get(path));
        if (!status) break;
        refreshProgress.value = {
          done: status.done,
          total: status.total,
          current: status.current,
        };
        if (!status.running) break;
      }
      if (!alive || token !== refreshToken) return;
      if (status?.running) {
        refreshNote.value = '刷新仍在后台进行，稍后重新打开即可查看结果。';
        return;
      }
      refreshNote.value = status?.message || '刷新完成。';
      if (!status?.revision || status.revision !== data.value.revision) {
        await refresh(!today.value);
      }
    } else if (status?.message) {
      refreshNote.value = status.message;
    }
  } catch {
    if (alive && token === refreshToken) {
      refreshNote.value = '刷新失败，请稍后重试。';
    }
  } finally {
    if (token === refreshToken) {
      refreshing.value = false;
      refreshProgress.value = null;
    }
  }
}
function top() {
  nextTick(() => {
    root.value?.scrollTo?.(0, 0);
  });
}
function navigate(tab: string, id = '') {
  const returning = !id && !!detailId.value && tab === active.value && tab === '站点';
  active.value = tab;
  detailId.value = id;
  selected.value = '';
  metric.value = 'both';
  rankDialog.value = false;
  shareDialog.value = false;
  statusDialog.value = false;
  insightDialog.value = false;
  anniversaryDialog.value = false;
  limitDialog.value = false;
  profileDialog.value = false;
  levelId.value = '';
  editing.value = false;
  if (returning) void nextTick(restoreDirectory);
  else top();
}
function restoreDirectory() {
  const container = root.value;
  const saved = directoryReturn.value;
  if (!container) return;
  container.scrollTop = saved?.scrollTop ?? 0;
  const id = saved?.id;
  if (!id) return;
  const card = [...container.querySelectorAll<HTMLElement>('[data-directory-site]')].find(
    (el) => el.dataset.directorySite === id,
  );
  if (!card) return;
  const view = container.getBoundingClientRect();
  const mast = container.querySelector<HTMLElement>('.si-mast');
  const covered = mast ? Math.max(0, mast.getBoundingClientRect().bottom - view.top) : 0;
  const box = card.getBoundingClientRect();
  // 数据刷新导致列表位置变化时，把当前站点重新滚入视口并避开粘性头部。
  if (box.top < view.top + covered + 8 || box.bottom > view.bottom - 8) {
    card.scrollIntoView?.({ block: 'center' });
  }
}
function openLevel(id: string) {
  rankDialog.value = false;
  shareDialog.value = false;
  statusDialog.value = false;
  levelId.value = id;
}
function open(id: string) {
  if (active.value === '站点' && !detailId.value && root.value) {
    directoryReturn.value = { id, scrollTop: root.value.scrollTop };
  }
  navigate(active.value, id);
}
watch([period, start, end], () => {
  if (!days.value.includes(selected.value)) selected.value = '';
  const wanted = period.value || 365;
  if (wanted > historyDays.value) void ensureHistory(wanted);
});
watch(metric, (m) => {
  if (!site.value && m !== 'bonus' && m !== 'both') rankBy.value = m;
});
async function save(next: Config) {
  if (saving.value || loading.value) return;
  const epoch = generation;
  saving.value = true;
  error.value = '';
  try {
    const res = await props.api.put(`plugin/${props.pluginId}`, next);
    if (!res || typeof res !== 'object' || !('success' in res) || res.success !== true)
      throw Error();
    if (epoch !== generation) return;
    editing.value = false;
    config.value = next;
    requestRefresh();
    top();
  } catch {
    if (epoch === generation) error.value = '保存未成功，修改已保留，请重试。';
  } finally {
    saving.value = false;
  }
}
// 低隐私站点存插件配置：先乐观更新界面，保存失败时回滚并提示。
async function saveLowPrivacy(next: LowPrivacySite[]) {
  const previous = config.value.low_privacy_sites;
  const updated = settings({ ...config.value, low_privacy_sites: next });
  config.value = updated;
  if (!props.api.put) return;
  try {
    const res = await props.api.put(`plugin/${props.pluginId}`, updated);
    if (!res || typeof res !== 'object' || !('success' in res) || res.success !== true)
      throw Error();
  } catch {
    config.value = { ...config.value, low_privacy_sites: previous };
    error.value = '低隐私站点保存未成功，请重试。';
  }
}
function favorite(id: string) {
  const fav = config.value.favorites;
  return save({
    ...config.value,
    favorites: fav.includes(id) ? fav.filter((v) => v !== id) : [...fav, id],
  });
}
const detail = ref<InstanceType<typeof RetentionDetail>>();
const dialogOpen = computed(
  () =>
    rankDialog.value ||
    shareDialog.value ||
    statusDialog.value ||
    insightDialog.value ||
    anniversaryDialog.value ||
    limitDialog.value ||
    profileDialog.value ||
    !!levelId.value,
);
watch(dialogOpen, (open) => root.value?.classList.toggle('si-dialog-open', open));
const requestRefresh = useDayRefresh(
  data,
  () => loading.value || saving.value || editing.value || !!detail.value?.working,
  () => refresh(!today.value),
);
watch(
  () => props.pluginId,
  () => {
    generation++;
    refreshToken++;
    invalidateHistory();
    refreshing.value = false;
    refreshProgress.value = null;
    refreshNote.value = '';
    loading.value = false;
    data.value = { today: '', sites: [] };
    config.value = settings();
    configLoaded.value = false;
    navigate('总览');
    // 站点数据由后台定时刷新；打开或切回插件只读取现有快照，不主动触发全量刷新。
    requestRefresh();
  },
  { immediate: true },
);
onActivated(() => {
  alive = true;
  if (firstActivation) {
    firstActivation = false;
    return;
  }
  requestRefresh();
});
onDeactivated(() => {
  alive = false;
  refreshToken++;
  historyToken++;
  historyPending = 0;
  refreshing.value = false;
  refreshProgress.value = null;
  generation++;
  rankDialog.value = false;
  shareDialog.value = false;
  statusDialog.value = false;
  insightDialog.value = false;
  anniversaryDialog.value = false;
  limitDialog.value = false;
  profileDialog.value = false;
  levelId.value = '';
  if (loading.value || saving.value || detail.value?.working) requestRefresh();
  loading.value = false;
});
onBeforeUnmount(() => {
  alive = false;
  refreshToken++;
  historyToken++;
  historyPending = 0;
  generation++;
  rankDialog.value = false;
  shareDialog.value = false;
  statusDialog.value = false;
  insightDialog.value = false;
  anniversaryDialog.value = false;
  limitDialog.value = false;
  profileDialog.value = false;
  levelId.value = '';
  root.value?.classList.remove('si-dialog-open');
});
function openSettings(tab = '外观与显示') {
  settingsTab.value = tab;
  editing.value = true;
  top();
}
const history = computed(
  () => site.value?.history.filter((p) => scope.value.includes(p.day)).reverse() ?? [],
);
const rounded = computed(() => history.value.some((p) => p.up_approx || p.down_approx));
</script>
<template>
  <div
    ref="root"
    class="si-root si-workspace"
    lang="zh-CN"
    :data-theme="theme"
    :data-host="host.isShell ? 'app' : 'web'"
  >
    <div class="si-main">
      <p v-if="error" role="alert" class="si-notice">
        {{ error }} <button v-if="!editing" @click="requestRefresh">重试</button>
      </p>
      <ConfigPage
        v-if="editing"
        :api="api"
        :plugin-id="pluginId"
        :host-sdk="hostSdk"
        :initial-config="config"
        :initial-tab="settingsTab"
        embedded
        :saving="saving"
        @save="save"
        @close="
          editing = false;
          top();
        "
      />
      <template v-else>
        <Masthead
          :key="pluginId"
          :sites="data.sites"
          :site="site"
          :today="today"
          :active="active"
          :busy="loading || saving"
          :refreshing="refreshing"
          :ready="!!today"
          :can-close="canClose"
          :profile="config.privacy || config.hide_username ? null : data.profile"
          :monitor="data.monitor"
          :monitor-enabled="config.monitor_enabled"
          :favorite="!!site && config.favorites.includes(site.id)"
          :saving="saving"
          :groups="config.groups"
          @close="emit('close')"
          @navigate="navigate"
          @open="open"
          @level="openLevel"
          @favorite="favorite"
          @refresh="runRefresh(true)"
          @settings="openSettings"
        />
        <p v-if="refreshStatusText" role="status" class="si-muted si-refresh-note">
          {{ refreshStatusText }}
        </p>
        <div v-if="loading && !today" class="si-card si-empty" role="status">正在读取站点快照…</div>
        <template v-if="today">
          <div v-if="sites.length && (site || active === '总览')" class="si-intro">
            <div class="si-welcome">
              {{ site ? '站点详情' : '数据总览' }}
              <button
                v-if="!site && pageAgeInfo"
                type="button"
                class="si-pageage"
                aria-haspopup="dialog"
                :title="`入圈自 ${pageAgeInfo.day}（${pageAgeInfo.site.name}），按最早注册站点起算 · 点击查看 PT 档案`"
                @click="profileDialog = true"
              >
                <svg
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  stroke-width="2"
                  stroke-linecap="round"
                  stroke-linejoin="round"
                  aria-hidden="true"
                >
                  <circle cx="12" cy="12" r="9" />
                  <path d="M12 7v5l3 2" />
                </svg>
                总P龄 <b>{{ pageAgeInfo.label }}</b>
                <svg
                  class="si-pageage-chev"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  stroke-width="2.4"
                  stroke-linecap="round"
                  stroke-linejoin="round"
                  aria-hidden="true"
                >
                  <path d="M9 6l6 6-6 6" />
                </svg>
              </button>
              <small v-if="last">最近更新 {{ last }}</small>
            </div>
            <div class="si-segment">
              <button
                v-for="k in [1, 7, 30, 365, 0]"
                :key="k"
                :aria-pressed="period === k"
                @click="
                  period = k;
                  selected = '';
                "
              >
                {{ k ? periodLabel(k) : '自定义' }}
              </button>
            </div>
          </div>
          <div v-if="!sites.length" class="si-card si-empty">
            暂无可统计站点，请在站点管理中启用站点，并检查统计范围。
          </div>
          <template v-else>
            <template v-if="site || active === '总览'">
              <Summary
                :sites="sites"
                :metrics="config.metrics"
                :today="today"
                :day="selected"
                :days="days"
                @metric="metric = $event"
              />
              <div v-if="!period" class="si-row si-dates">
                <input
                  v-model="start"
                  type="date"
                  aria-label="起始日期"
                  :min="earliest"
                  :max="end"
                />至<input
                  v-model="end"
                  type="date"
                  aria-label="结束日期"
                  :min="start"
                  :max="today"
                />
              </div>
              <div v-if="!days.length" class="si-empty">请选择最近一年内的有效起止日期</div>
              <div v-else class="si-layout" :class="{ 'si-wide': site }">
                <Trend
                  v-model:metric="metric"
                  v-model:selected="selected"
                  :sites="sites"
                  :days="days"
                  :detail="!!site"
                />
                <SharePanel
                  v-if="!site"
                  :sites="sites"
                  :days="scope"
                  compact
                  @open="open"
                  @more="shareDialog = true"
                />
                <section v-if="!site" class="si-card si-ranking">
                  <div class="si-row">
                    <h2 class="si-heading">站点排行</h2>
                    <select v-model="rankBy" aria-label="排行指标" class="si-select">
                      <option v-for="(label, k) in rankLabels" :key="k" :value="k">
                        {{ label }}
                      </option>
                    </select>
                  </div>
                  <p class="si-muted">{{ rankRange }} · {{ ranking.length }} 站有数据</p>
                  <SiteRow
                    v-for="(r, i) in ranking.slice(0, 5)"
                    :key="r.site.id"
                    :name="r.site.name"
                    class="si-rank"
                    @open="open(r.site.id)"
                  >
                    <span class="si-place">{{ String(i + 1).padStart(2, '0') }}</span>
                    <SiteIcon :site="r.site" />
                    <span class="si-flex"
                      ><span class="si-row"
                        ><b>{{ r.site.name }}</b
                        ><strong :class="rankBy === 'net' ? tone(r.n) : ''">{{
                          fmt(r.n, rankBy, rankBy === 'net')
                        }}</strong></span
                      >
                      <span
                        v-if="!['ratio', 'net', 'bonus'].includes(rankBy)"
                        class="si-row si-muted"
                        ><span class="si-bar"><i :style="{ width: r.part + '%' }" /></span
                        >{{ r.part.toFixed(1) }}%</span
                      ></span
                    >
                  </SiteRow>
                  <div v-if="!ranking.length" class="si-empty">暂无可比较记录</div>
                  <button v-if="ranking.length > 5" class="si-more" @click="rankDialog = true">
                    全部站点
                  </button>
                </section>
              </div>
              <RetentionDetail
                v-if="site?.retention"
                ref="detail"
                :key="site.id"
                :api="api"
                :plugin-id="pluginId"
                :site="site"
                :config="config"
                :today="today"
                :busy="saving || loading"
                @refresh="requestRefresh"
              />
              <AnniversaryStrip
                v-if="!site && config.monitor_enabled"
                :sites="data.sites"
                :today="today"
                @open="open"
                @more="anniversaryDialog = true"
              />
              <InsightCard
                v-if="!site && (insight || issues.length)"
                :insight="insight"
                :issues="issues"
                @open="open"
                @more="insightDialog = true"
              />
              <SiteStatus
                v-if="!site"
                :api="api"
                :plugin-id="pluginId"
                :sites="sites"
                :today="today"
                :busy="loading || saving"
                :paused="statusDialog"
                :privacy="config.privacy"
                @open="open"
                @level="openLevel"
                @more="statusDialog = true"
                @refresh="requestRefresh"
              />
              <SiteScarcity v-if="site" :rows="site.scarcity" />
              <section v-if="site" class="si-card">
                <h2 class="si-heading">历史记录</h2>
                <div class="si-scroll">
                  <table>
                    <thead>
                      <tr>
                        <th
                          v-for="h in ['日期', '上传', '下载', '做种变化', '积分变化', '备注']"
                          :key="h"
                        >
                          {{ h }}
                        </th>
                      </tr>
                    </thead>
                    <tbody>
                      <tr v-for="p in history" :key="p.day">
                        <td>{{ p.day }}</td>
                        <td>{{ approx(p.up, p.up_approx) }}</td>
                        <td>{{ approx(p.down, p.down_approx) }}</td>
                        <td :class="tone(p.seed_delta)">
                          {{ fmt(p.seed_delta, 'seeding', true) }}
                        </td>
                        <td :class="tone(p.bonus_delta)">
                          {{ fmt(p.bonus_delta, 'bonus', true) }}
                        </td>
                        <td>{{ p.issue }}</td>
                      </tr>
                    </tbody>
                  </table>
                </div>
                <p v-if="rounded" class="si-muted">
                  ≈ 表示两期 PB 读数疑似按 0.001 PiB 舍入，差值误差可达约 1.02
                  TiB；读数未变不代表没有流量。
                </p>
                <p v-if="!history.length" class="si-muted">所选日期没有记录</p>
              </section>
              <LimitRules
                v-if="!site"
                :api="api"
                :plugin-id="pluginId"
                :version="last || today"
                :sites="data.sites"
                @more="limitDialog = true"
              />
              <SiteRuleExcerpts
                v-if="site"
                :api="api"
                :plugin-id="pluginId"
                :site-id="site.id"
                :version="last || today"
              />
              <div v-if="site" class="si-muted">
                流量按站点记账，做种体积按站相加，可能包含重复文件。综合分享率按有效站点总上传与总下载计算。
              </div>
            </template>
            <KeepAlive>
              <Directory
                v-if="!site && active === '站点'"
                :sites="sites"
                :config="config"
                :today="today"
                :saving="saving"
                :monitor="data.monitor"
                @open="open"
                @level="openLevel"
                @favorite="favorite"
              />
            </KeepAlive>
            <SigninPanel
              v-if="!site && active === '签到'"
              :api="api"
              :plugin-id="pluginId"
              :sites="sites"
              :config="config"
              :today="today"
              :privacy="config.privacy"
              @settings="
                settingsTab = '自动签到';
                editing = true;
                top();
              "
            />
          </template>
        </template>
      </template>
    </div>
    <RankingDialog
      v-if="rankDialog && !site"
      :ranking="ranking"
      :metric="rankBy"
      :metric-label="rankLabel"
      :range="rankRange"
      :config="config"
      @update:metric="rankBy = $event"
      @open="open"
      @close="rankDialog = false"
    />
    <ShareDialog
      v-if="shareDialog && !site"
      :sites="sites"
      :days="scope"
      @open="open"
      @close="shareDialog = false"
    />
    <StatusDialog
      v-if="statusDialog && !site"
      :api="api"
      :plugin-id="pluginId"
      :sites="sites"
      :today="today"
      :busy="loading || saving"
      :privacy="config.privacy"
      @open="open"
      @level="openLevel"
      @refresh="requestRefresh"
      @close="statusDialog = false"
    />
    <InsightDialog
      v-if="insightDialog && !site"
      :insight="insight"
      :issues="issues"
      @open="open"
      @close="insightDialog = false"
    />
    <AnniversaryDialog
      v-if="anniversaryDialog && !site"
      :sites="data.sites"
      :today="today"
      @open="open"
      @close="anniversaryDialog = false"
    />
    <LimitRulesDialog
      v-if="limitDialog && !site"
      :api="api"
      :plugin-id="pluginId"
      :version="last || today"
      :sites="data.sites"
      @close="limitDialog = false"
    />
    <ProfileDialog
      v-if="profileDialog && !site && today"
      :sites="data.sites"
      :today="today"
      :profile="data.owner ?? data.profile ?? null"
      :identities="data.identities ?? null"
      :low-privacy="config.low_privacy_sites"
      :native="nativeBridge"
      :generated="last || today"
      close-label="关闭 PT 档案"
      @update:low-privacy="saveLowPrivacy"
      @close="profileDialog = false"
    />
    <LevelDialog
      v-if="levelSite && today"
      :api="api"
      :plugin-id="pluginId"
      :site="levelSite"
      :today="today"
      @close="levelId = ''"
    />
  </div>
</template>
