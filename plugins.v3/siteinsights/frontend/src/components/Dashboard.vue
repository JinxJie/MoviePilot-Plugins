<script setup lang="ts">
import { computed, ref, watch, onBeforeUnmount, onDeactivated } from 'vue';
import { useDayRefresh } from '../dayRefresh';
import {
  load,
  type Host,
  type SigninHistory,
  type Snapshot,
  anniversaryRows,
  anniversarySummary,
  settings,
  range,
  series,
  fmt,
  tone,
  sum,
  latestFlow,
  payload,
} from '../model';
import { resolveTheme, useHostEnvironment } from '../hostEnv';
import SiteIcon from './SiteIcon.vue';
import '../styles.css';
const props = defineProps<
  Host & {
    dashboardKey?: string;
    refreshKey?: string | number;
    config?: unknown;
    allowRefresh?: boolean;
  }
>();
const { host } = useHostEnvironment(() => props.hostSdk);
// 宿主仪表盘主题始终跟随宿主/系统外观，不受插件设置里固定浅/深主题影响。
const theme = computed(() => resolveTheme('auto', host.value.theme));
const hostAttributes = computed(() => ({
  'data-host': host.value.isShell ? 'app' : 'web',
  'data-surface': host.value.surface || 'web',
}));
const state = ref<Snapshot>({ today: '', sites: [] }),
  prefs = ref(settings()),
  signin = ref<SigninHistory | null>(null),
  error = ref(false);
const sites = computed(() => state.value.sites);
const flow = computed(() => {
  const today = state.value.today;
  const points = sites.value
    .map((site) => site.history.find((point) => point.day === today))
    .filter((point): point is NonNullable<typeof point> => Boolean(point));
  if (points.length) {
    return {
      label: '今日',
      up: sum(points.map((point) => point.up)),
      down: sum(points.map((point) => point.down)),
      net: sum(
        points.map((point) =>
          point.up != null && point.down != null ? point.up - point.down : null,
        ),
      ),
    };
  }
  return latestFlow(sites.value, today);
});
const attention = computed(() => sites.value.filter((s) => s.alerts.length).length);
const annivRows = computed(() => anniversaryRows(sites.value, state.value.today));
const annivSummary = computed(() => anniversarySummary(annivRows.value));
const annivTop = computed(() =>
  annivSummary.value.monitored ? annivRows.value.filter((row) => row.days != null).slice(0, 3) : [],
);
function annivDays(days: number) {
  if (days === 0) return '今天';
  if (days === 1) return '明天';
  return `${days}天`;
}
const dateText = computed(() => {
  const today = state.value.today;
  return today.length >= 10 ? `${today.slice(5, 7)}月${today.slice(8, 10)}日` : today;
});
const heroLabel = computed(() =>
  flow.value.label === '今日' ? '今日净上传' : `${flow.value.label} · 净上传`,
);
type TotalKey = 'upload' | 'download' | 'seeding' | 'size' | 'bonus';
function latestSum(key: TotalKey) {
  const values = sites.value
    .map((site) => site.history.at(-1)?.[key])
    .filter((value): value is number => typeof value === 'number' && Number.isFinite(value));
  return values.length ? values.reduce((a, b) => a + b, 0) : null;
}
function compactNumber(n: number | null) {
  if (n == null || !Number.isFinite(n)) return '—';
  if (Math.abs(n) >= 1e8) return `${(n / 1e8).toFixed(2)} 亿`;
  if (Math.abs(n) >= 1e4) return `${(n / 1e4).toFixed(1)} 万`;
  return n.toLocaleString('zh-CN', { maximumFractionDigits: 0 });
}
const totals = computed(() => {
  const upload = latestSum('upload');
  const download = latestSum('download');
  return {
    upload,
    download,
    ratio: upload != null && download ? upload / download : null,
    seeding: latestSum('seeding'),
    size: latestSum('size'),
    bonus: latestSum('bonus'),
  };
});
const kpis = computed(() => [
  {
    key: 'upload',
    label: '累计上传',
    value: fmt(totals.value.upload),
    accent: 'blue',
    title: fmt(totals.value.upload),
  },
  {
    key: 'download',
    label: '累计下载',
    value: fmt(totals.value.download),
    accent: 'teal',
    title: fmt(totals.value.download),
  },
  {
    key: 'seeding',
    label: '做种数',
    value: fmt(totals.value.seeding, 'seeding'),
    accent: 'orange',
    title: fmt(totals.value.seeding, 'seeding'),
  },
  {
    key: 'size',
    label: '做种体积',
    value: fmt(totals.value.size),
    accent: 'green',
    title: fmt(totals.value.size),
  },
  {
    key: 'bonus',
    label: '魔力值',
    value: compactNumber(totals.value.bonus),
    accent: 'purple',
    title: totals.value.bonus == null ? '—' : totals.value.bonus.toLocaleString('zh-CN'),
  },
  {
    key: 'ratio',
    label: '综合分享率',
    value: fmt(totals.value.ratio, 'ratio'),
    accent: 'purple',
    title: totals.value.ratio?.toFixed(2) ?? '—',
  },
]);
function barHeight(value: number | null, max: number) {
  if (value == null || value <= 0) return 0;
  return Math.max(7, Math.round((100 * value) / max));
}
const chart = computed(() => {
  const days = range(state.value.today, 7);
  const up = series(sites.value, days, 'up');
  const down = series(sites.value, days, 'down');
  const max = Math.max(1, ...up.map((v) => v ?? 0), ...down.map((v) => v ?? 0));
  return days.map((day, i) => ({
    day,
    label: day === state.value.today ? '今天' : day.slice(5),
    up: up[i],
    down: down[i],
    upH: barHeight(up[i], max),
    downH: barHeight(down[i], max),
    today: day === state.value.today,
  }));
});
const alertTypes = computed(() => {
  const counts = new Map<string, number>();
  for (const site of sites.value) {
    for (const alert of site.alerts) counts.set(alert, (counts.get(alert) ?? 0) + 1);
  }
  return [...counts.entries()]
    .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0], 'zh-CN'))
    .map(([label, count]) => ({ label, count }));
});
const moreAlerts = computed(() => Math.max(0, alertTypes.value.length - 3));
const updatedAt = computed(() => {
  const latest = sites.value
    .map((site) => site.updated || '')
    .filter(Boolean)
    .sort()
    .at(-1);
  return latest && latest.length >= 16 ? latest.slice(5, 16) : (latest ?? '');
});
type SigninTone = 'ok' | 'warn' | 'run' | 'idle';
const signinView = computed(() => {
  const history = signin.value;
  const summaryTotal = Number(history?.summary?.total ?? 0);
  const running = Boolean(history?.status?.running);
  if (history && (summaryTotal > 0 || running)) {
    const status = history.status;
    const total = running && !summaryTotal ? Number(status.total ?? 0) : Math.max(0, summaryTotal);
    const failed =
      running && !summaryTotal ? Number(status.failed ?? 0) : Number(history.summary.failed ?? 0);
    const success =
      running && !summaryTotal
        ? Math.max(0, Number(status.done ?? 0) - failed)
        : Number(history.summary.success ?? 0);
    const loginOnly = running && !summaryTotal ? 0 : Number(history.summary.login_only ?? 0);
    const retry = Number(history.summary.retry ?? 0);
    const pending = Math.max(0, total - success - loginOnly - failed);
    const tone: SigninTone = running ? 'run' : failed > 0 ? 'warn' : success > 0 ? 'ok' : 'idle';
    const stateLabel = running
      ? '运行中'
      : total > 0 || status.started
        ? failed > 0
          ? '有失败'
          : success > 0 || loginOnly > 0
            ? '已完成'
            : '待执行'
        : '待执行';
    const time = (status.finished_at || status.started_at || '').slice(11, 16);
    const message = running
      ? status.current
        ? `正在签到：${status.current}`
        : status.message || '正在执行…'
      : status.message ||
        (total ? `已签到 ${success} 站${failed ? `，失败 ${failed} 站` : ''}` : '今日暂无签到记录');
    return {
      source: 'auto' as const,
      total,
      success,
      loginOnly,
      failed,
      retry,
      pending,
      running,
      tone,
      stateLabel,
      message,
      time,
    };
  }
  const total = sites.value.length;
  const success = sites.value.filter((site) => site.signed_today === true).length;
  const failed = sites.value.filter((site) => site.signed_today === false).length;
  const pending = Math.max(0, total - success - failed);
  const enabled = Boolean(prefs.value.signin_enabled);
  const tone: SigninTone = failed > 0 ? 'warn' : success > 0 ? 'ok' : 'idle';
  return {
    source: 'snapshot' as const,
    total,
    success,
    loginOnly: 0,
    failed,
    retry: 0,
    pending,
    running: false,
    tone,
    stateLabel: enabled ? '未执行' : '未启用',
    message: enabled ? '今日自动签到尚未执行，按站点核验' : '自动签到未启用，按站点核验',
    time: '',
  };
});
const segments = computed(() => {
  const view = signinView.value;
  const total = Math.max(1, view.total);
  const auto = view.source === 'auto';
  const rows = [
    { key: 'ok', label: auto ? '成功' : '已签', count: view.success, color: 'var(--green)' },
    { key: 'login', label: '仅登录', count: view.loginOnly, color: 'var(--orange)' },
    { key: 'fail', label: auto ? '失败' : '未签', count: view.failed, color: 'var(--red)' },
    { key: 'idle', label: auto ? '待执行' : '待确认', count: view.pending, color: 'var(--muted)' },
  ];
  return rows
    .filter((row) => row.count > 0)
    .map((row) => ({ ...row, pct: (100 * row.count) / total }));
});
const retryText = computed(() => {
  const view = signinView.value;
  return view.source === 'auto' && view.retry > 0 && view.retry !== view.failed
    ? `待重试 ${view.retry}`
    : '';
});
const chartAria = computed(() => '近 7 天上传与下载趋势');
const signinAria = computed(() => {
  const view = signinView.value;
  return `签到成功 ${view.success} 站，仅登录 ${view.loginOnly} 站，失败 ${view.failed} 站，待确认 ${view.pending} 站`;
});
function readSignin(raw: unknown): SigninHistory | null {
  if (!raw) return null;
  try {
    const data = payload<SigninHistory>(raw);
    if (data && typeof data === 'object' && 'today' in data && 'summary' in data) {
      return data;
    }
  } catch {
    return null;
  }
  return null;
}
let epoch = 0;
const loading = ref(false);
async function fetchData() {
  const request = ++epoch;
  loading.value = true;
  try {
    const [result, history] = await Promise.all([
      load(props, 7),
      props.api.get(`plugin/${props.pluginId}/signin/history`).catch(() => null),
    ]);
    if (request === epoch) {
      state.value = result.data;
      prefs.value = result.config;
      signin.value = readSignin(history);
      error.value = false;
    }
  } catch {
    if (request === epoch) error.value = true;
  } finally {
    if (request === epoch) loading.value = false;
  }
}
const requestRefresh = useDayRefresh(state, () => loading.value, fetchData);
watch(
  () => [props.pluginId, props.refreshKey],
  () => {
    epoch++;
    loading.value = false;
    state.value = { today: '', sites: [] };
    signin.value = null;
    requestRefresh();
  },
  { immediate: true },
);
onDeactivated(() => {
  epoch++;
  if (loading.value) requestRefresh();
  loading.value = false;
});
onBeforeUnmount(() => epoch++);
</script>
<template>
  <section class="si-root si-widget" :data-theme="theme" v-bind="hostAttributes">
    <div class="si-wd-card">
      <header class="si-wd-head">
        <div class="si-wd-brand">
          <span class="si-wd-mark" aria-hidden="true">
            <img src="../siteinsights.svg" alt="" />
          </span>
          <div class="si-wd-title">
            <h2>站点数仓</h2>
            <p v-if="state.today">{{ dateText }} · {{ sites.length }} 站</p>
          </div>
        </div>
        <div class="si-wd-tools">
          <span
            v-if="state.today && sites.length"
            class="si-wd-pill"
            :class="attention ? 'is-warn' : 'is-ok'"
          >
            <i aria-hidden="true"></i>{{ attention ? `${attention} 站需关注` : '全部正常' }}
          </span>
          <button
            class="si-wd-refresh"
            type="button"
            :disabled="loading"
            :aria-busy="loading"
            title="刷新站点数据"
            @click="requestRefresh"
          >
            <svg aria-hidden="true" :class="{ spinning: loading }" viewBox="0 0 24 24">
              <path d="M20 11a8 8 0 1 0-2.3 6.3M20 5v6h-6" />
            </svg>
            <span>刷新</span>
          </button>
        </div>
      </header>

      <div v-if="error" class="si-wd-state">
        <span>读取失败，请稍后重试</span>
        <button type="button" @click="requestRefresh">重新加载</button>
      </div>
      <div v-else-if="!state.today" class="si-wd-state"><span>正在读取站点数据…</span></div>
      <div v-else-if="!sites.length" class="si-wd-state">
        <span>暂无站点数据，请先在站点管理中启用站点</span>
      </div>
      <template v-else>
        <div class="si-wd-body">
          <section class="si-wd-hero" aria-label="今日流量">
            <p class="si-wd-hero-label">{{ heroLabel }}</p>
            <p class="si-wd-net">
              <strong :class="tone(flow.net)">{{ fmt(flow.net, 'net', true) }}</strong>
            </p>
            <div class="si-wd-flow">
              <span class="is-up">↑ {{ fmt(flow.up) }}</span>
              <span class="is-down">↓ {{ fmt(flow.down) }}</span>
            </div>
            <div class="si-wd-chart" role="img" :aria-label="chartAria">
              <div
                v-for="bar in chart"
                :key="bar.day"
                class="si-wd-col"
                :class="{ 'is-today': bar.today }"
                :title="`${bar.label} 上传 ${fmt(bar.up)} · 下载 ${fmt(bar.down)}`"
              >
                <div class="si-wd-bars">
                  <i class="is-up" :style="{ height: `${bar.upH}%` }"></i>
                  <i class="is-down" :style="{ height: `${bar.downH}%` }"></i>
                </div>
                <span>{{ bar.label }}</span>
              </div>
            </div>
          </section>

          <section class="si-wd-kpis" aria-label="数据汇总">
            <div
              v-for="k in kpis"
              :key="k.key"
              class="si-wd-kpi"
              :data-key="k.key"
              :style="{ '--accent': `var(--${k.accent})` }"
            >
              <span class="si-wd-kpi-label"><i aria-hidden="true"></i>{{ k.label }}</span>
              <strong :title="k.title">{{ k.value }}</strong>
            </div>
          </section>

          <section class="si-wd-signin" aria-label="今日签到">
            <div class="si-wd-signin-head">
              <span class="si-wd-panel-title">今日签到</span>
              <span class="si-wd-state-pill" :class="`is-${signinView.tone}`">{{
                signinView.stateLabel
              }}</span>
            </div>
            <p class="si-wd-signin-main">
              <strong>{{ signinView.success }}</strong
              ><span>/ {{ signinView.total }} 站已签到</span>
            </p>
            <div class="si-wd-bar" role="img" :aria-label="signinAria">
              <span
                v-for="seg in segments"
                :key="seg.key"
                :class="`seg-${seg.key}`"
                :style="{ width: `${seg.pct}%` }"
              ></span>
            </div>
            <ul class="si-wd-legend">
              <li v-for="seg in segments" :key="seg.key">
                <i :class="`seg-${seg.key}`"></i>{{ seg.label }}<b>{{ seg.count }}</b>
              </li>
            </ul>
            <p class="si-wd-signin-msg" :title="signinView.message">
              <span>{{ signinView.message }}</span>
              <time v-if="signinView.time">{{ signinView.time }}</time>
              <em v-if="retryText">{{ retryText }}</em>
            </p>
          </section>
        </div>

        <section v-if="annivTop.length" class="si-wd-anniv" aria-label="站庆时间与站点状态">
          <div class="si-wd-anniv-left">
            <span class="si-wd-anniv-title">站庆时间</span>
            <span
              v-for="(row, i) in annivTop"
              :key="row.site.id"
              class="si-wd-anniv-chip"
              :class="{ 'is-next': i === 0 }"
              :title="`${row.site.name} · ${row.date} · 第 ${row.years} 周年 · ${row.statusText}`"
            >
              <SiteIcon :site="row.site" small />
              <b>{{ row.site.name }}</b>
              <em>{{ annivDays(row.days!) }}</em>
            </span>
          </div>
          <div class="si-wd-anniv-status">
            <span class="si-anniv-st is-ok"><i></i>运行中 {{ annivSummary.healthy }}</span>
            <span v-if="annivSummary.critical" class="si-anniv-st is-critical"
              ><i></i>故障中 {{ annivSummary.critical }}</span
            >
            <span v-if="annivSummary.unknown" class="si-anniv-st is-unknown"
              ><i></i>状态未知 {{ annivSummary.unknown }}</span
            >
            <span v-if="annivSummary.closed" class="si-anniv-st is-closed"
              ><i></i>已关站 {{ annivSummary.closed }}</span
            >
            <span v-if="annivSummary.unmatched" class="si-anniv-st is-plain"
              ><i></i>未收录 {{ annivSummary.unmatched }}</span
            >
          </div>
        </section>

        <footer class="si-wd-foot">
          <div class="si-wd-alerts">
            <span class="si-wd-foot-label">{{ alertTypes.length ? '需关注' : '状态' }}</span>
            <template v-if="alertTypes.length">
              <span v-for="a in alertTypes.slice(0, 3)" :key="a.label" class="si-wd-chip"
                >{{ a.label }}<b>{{ a.count }}</b></span
              >
              <span v-if="moreAlerts" class="si-wd-chip is-more">+{{ moreAlerts }}</span>
            </template>
            <span v-else class="si-wd-chip is-ok">暂无告警</span>
          </div>
          <span v-if="updatedAt" class="si-wd-updated">更新于 {{ updatedAt }}</span>
        </footer>
      </template>
    </div>
  </section>
</template>
