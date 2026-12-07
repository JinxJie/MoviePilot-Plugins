<script setup lang="ts">
import { computed, getCurrentInstance, onBeforeUnmount, ref, watch } from 'vue';
import Icon from './Icon.vue';
import brandLogo from '../assets/baozi-mascot.png';
import SettingsEditor from './SettingsEditor.vue';
import { cloneConfig, configFromResponse, errorMessage, pluginPath, requestHost } from '../lib/api';
import { useWorkbench } from '../composables/useWorkbench';
import { useHostEnvironment } from '../lib/hostEnv';
import type { FederationProps, PluginConfig } from '../types';
import '../styles.css';

const props = withDefaults(defineProps<FederationProps & { pollIntervalMs?: number }>(), {
  api: () => ({}),
  pluginId: '',
  sourcePluginId: '',
  initialConfig: () => ({}),
  pollIntervalMs: 6000,
});

const instance = getCurrentInstance();
const emit = defineEmits<{ close: [] }>();
const canClose = computed(() => typeof instance?.vnode.props?.onClose === 'function');

const viewNames = ['overview', 'statistics', 'records', 'settings'] as const;
type ViewName = (typeof viewNames)[number];
const view = ref<ViewName>('overview');
const viewLabel: Record<ViewName, string> = {
  overview: '总览',
  statistics: '统计',
  records: '抽奖记录',
  settings: '任务设置',
};
const viewIcon: Record<ViewName, string> = {
  overview: 'grid',
  statistics: 'chart',
  records: 'record',
  settings: 'settings',
};

// App 客户端主题优先：深色壳里不再渲染整块奶油色面板。
// 浏览器宿主与旧行为一致，读取 plugins 自己的主题记忆。
const { host } = useHostEnvironment();
const themeOverride = ref<'light' | 'dark' | null>(null);
const theme = computed<'light' | 'dark'>({
  get: () => themeOverride.value ?? host.value.theme ?? 'light',
  set: (value) => {
    themeOverride.value = value;
  },
});
const hostAttributes = computed(() => ({
  'data-host': host.value.isShell ? 'app' : 'web',
  'data-platform': host.value.platform,
}));
try {
  if (!host.value.isApp) {
    const stored = localStorage.getItem('baozilottery_theme');
    if (stored === 'dark' || stored === 'light') themeOverride.value = stored;
  }
} catch {
  /* 宿主可能禁用 localStorage，保持跟随宿主/默认浅色。 */
}
watch(themeOverride, (value) => {
  if (!value || host.value.isApp) return;
  try {
    localStorage.setItem('baozilottery_theme', value);
  } catch {
    /* 忽略不可写存储。 */
  }
});

const { snapshot, loading, actionPending, requestError, lastUpdated, refresh, performAction } =
  useWorkbench(props.api, props.pluginId, props.pollIntervalMs);

const numberFormat = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 1 });
const compactFormat = new Intl.NumberFormat('zh-CN', { notation: 'compact', maximumFractionDigits: 1 });

function formatNumber(value: number | null | undefined): string {
  return value === null || value === undefined || !Number.isFinite(value)
    ? '—'
    : numberFormat.format(value);
}
function formatCompact(value: number | null | undefined): string {
  return value === null || value === undefined || !Number.isFinite(value)
    ? '—'
    : compactFormat.format(value);
}
function signed(value: number): string {
  return `${value >= 0 ? '+' : ''}${numberFormat.format(value)}`;
}
function pnlClass(value: number): string {
  return value > 0 ? 'bz-up' : value < 0 ? 'bz-down' : 'bz-flat';
}
function formatDateTime(value: string | null | undefined, withYear = false): string {
  if (!value) return '—';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  const pad = (item: number) => String(item).padStart(2, '0');
  const head = withYear
    ? `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`
    : `${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
  return `${head} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}
function formatDay(value: string): string {
  return value ? value.slice(5) : '—';
}

const statusLabel = computed(() => {
  if (snapshot.value.pending) return '结果待核对';
  return { idle: '就绪', running: '运行中', stopping: '停止中' }[snapshot.value.state] ?? '就绪';
});
const statusClass = computed(() => {
  if (snapshot.value.pending || snapshot.value.unknown_guard) return 'bz-status-warn';
  if (snapshot.value.state === 'running') return 'bz-status-running';
  if (snapshot.value.state === 'stopping') return 'bz-status-stopping';
  return 'bz-status-idle';
});
const actionIsStop = computed(
  () => snapshot.value.running || snapshot.value.state === 'running' || snapshot.value.state === 'stopping',
);
const actionLabel = computed(() => (actionIsStop.value ? '请求停止' : '立即执行'));
const balanceText = computed(() =>
  snapshot.value.balance.value === null ? '未读取' : formatNumber(snapshot.value.balance.value),
);
const balanceTimeText = computed(() => {
  if (snapshot.value.balance.value === null) return '运行一次抽奖后即可缓存余额';
  return snapshot.value.balance.time
    ? `最近读取 ${formatDateTime(snapshot.value.balance.time, true)}`
    : '余额来自最近一次确认记录';
});
const nextRunText = computed(() => {
  if (!snapshot.value.enabled) return '定时未启用';
  return snapshot.value.next_run ? formatDateTime(snapshot.value.next_run, true) : '表达式待检查';
});
const modeText = computed(
  () =>
    ({ auto: '智能十连 + 单抽', single: '仅单抽', bulk: '优先十连' })[snapshot.value.mode] ??
    '智能十连 + 单抽',
);
const lastUpdatedText = computed(() =>
  lastUpdated.value ? `更新于 ${formatDateTime(lastUpdated.value)}` : '等待首次同步',
);

const prizeIcon: Record<string, string> = {
  invite: '📨',
  rainbow: '🌈',
  vip: '👑',
  medal: '🏅',
  rename: '📛',
  makeup: '✅',
  upload: '📤',
  magic: '💰',
  thankyou: '🙏',
  other: '🎁',
};
function iconFor(type: string): string {
  return prizeIcon[type] ?? '🎁';
}

const overviewPrizes = computed(() => snapshot.value.prizes.filter((item) => item.type !== 'thankyou').slice(0, 8));
const prizeTotal = computed(() => snapshot.value.prizes.reduce((sum, item) => sum + item.count, 0));
const prizeRows = computed(() =>
  snapshot.value.prizes.map((item) => ({
    ...item,
    share: prizeTotal.value > 0 ? (item.count / prizeTotal.value) * 100 : 0,
  })),
);

const dailyBars = computed(() => {
  const entries = snapshot.value.daily.slice(-10);
  const max = Math.max(1, ...entries.map((entry) => Math.abs(entry.pnl)));
  return entries.map((entry) => ({
    ...entry,
    height: Math.max(6, Math.round((Math.abs(entry.pnl) / max) * 100)),
    label: formatDay(entry.date),
  }));
});
const dailyTotal = computed(() => dailyBars.value.reduce((sum, entry) => sum + entry.pnl, 0));

const search = ref('');
const recordFilter = ref<'all' | 'profit' | 'loss'>('all');
const filteredRecords = computed(() => {
  const query = search.value.trim().toLocaleLowerCase('zh-CN');
  return snapshot.value.records.filter((record) => {
    const matchesFilter =
      recordFilter.value === 'all' ||
      (recordFilter.value === 'profit' && record.pnl >= 0) ||
      (recordFilter.value === 'loss' && record.pnl < 0);
    if (!matchesFilter) return false;
    if (!query) return true;
    const searchable = [
      record.time,
      record.count,
      record.cost,
      record.earned,
      record.pnl,
      ...record.prizes.map(([name]) => name),
    ]
      .join(' ')
      .toLocaleLowerCase('zh-CN');
    return searchable.includes(query);
  });
});
const recentRecords = computed(() => snapshot.value.records.slice(0, 5));

const config = ref<PluginConfig>(cloneConfig(props.initialConfig));
const configLoading = ref(false);
const configSaving = ref(false);
const configFeedback = ref('');
const configError = ref('');
let mounted = true;
let readController: AbortController | undefined;
let saveController: AbortController | undefined;

watch(
  () => props.initialConfig,
  (value) => {
    config.value = cloneConfig(value);
  },
  { deep: true },
);

async function readConfig(): Promise<void> {
  if (!props.pluginId || !props.api?.get) {
    config.value = cloneConfig(props.initialConfig);
    return;
  }
  readController?.abort();
  const controller = new AbortController();
  readController = controller;
  configLoading.value = true;
  configError.value = '';
  try {
    const result = await requestHost(props.api, 'get', pluginPath(props.pluginId), undefined, controller.signal);
    if (!mounted || controller.signal.aborted) return;
    config.value = cloneConfig(configFromResponse(result));
  } catch (error) {
    if (mounted && !controller.signal.aborted) configError.value = errorMessage(error);
  } finally {
    if (readController === controller) readController = undefined;
    if (mounted && !controller.signal.aborted) configLoading.value = false;
  }
}

async function saveConfig(next: PluginConfig): Promise<void> {
  if (configSaving.value || !props.pluginId) return;
  saveController?.abort();
  const controller = new AbortController();
  saveController = controller;
  configSaving.value = true;
  configError.value = '';
  configFeedback.value = '正在提交完整配置…';
  try {
    const response = await requestHost(
      props.api,
      'put',
      pluginPath(props.pluginId),
      next,
      controller.signal,
      45_000, // 配置保存可能等待后端最多 35 秒收尾；读取仍用默认超时。
    );
    if (!mounted || controller.signal.aborted) return;
    const message =
      typeof response === 'object' && response !== null && 'message' in response
        ? String(response.message)
        : '配置已保存。';
    try {
      const persisted = await requestHost(
        props.api,
        'get',
        pluginPath(props.pluginId),
        undefined,
        controller.signal,
      );
      if (!mounted || controller.signal.aborted) return;
      config.value = { ...cloneConfig(next), ...cloneConfig(configFromResponse(persisted)) };
      config.value.onlyonce = false;
      config.value.stop_current = false;
      configFeedback.value = `${message} 已重新读取配置，一次性开关已复位。`;
    } catch (readError) {
      if (!mounted || controller.signal.aborted) return;
      config.value = { ...cloneConfig(next), onlyonce: false, stop_current: false };
      configFeedback.value = `${message} 但重新读取失败，一次性开关已在本页复位。`;
      configError.value = errorMessage(readError);
    }
  } catch (error) {
    if (mounted && !controller.signal.aborted) {
      configError.value = errorMessage(error);
      configFeedback.value = '保存失败；修改仍保留在表单中，可以修正后重试。';
    }
  } finally {
    if (saveController === controller) saveController = undefined;
    if (mounted && !controller.signal.aborted) configSaving.value = false;
  }
}

function switchView(next: ViewName): void {
  view.value = next;
  if (next === 'settings') void readConfig();
}

function toggleTheme(): void {
  theme.value = theme.value === 'dark' ? 'light' : 'dark';
}

function handleAction(): void {
  if (actionPending.value || snapshot.value.starting) return;
  void performAction(actionIsStop.value ? 'stop' : 'start');
}

onBeforeUnmount(() => {
  mounted = false;
  readController?.abort();
  saveController?.abort();
});
</script>

<template>
  <div class="bz-root" :data-theme="theme" v-bind="hostAttributes">
    <div class="bz-ambient bz-ambient-a" aria-hidden="true" />
    <div class="bz-ambient bz-ambient-b" aria-hidden="true" />
    <div class="bz-ambient bz-ambient-c" aria-hidden="true" />
    <div class="bz-shell">
      <header class="bz-topbar bz-glass">
        <a class="bz-brand" href="#overview" @click.prevent="switchView('overview')">
          <span class="bz-brand-mark bz-glass" aria-hidden="true">
            <img :src="brandLogo" alt="" />
          </span>
          <span class="bz-brand-copy">
            <strong>BAOZI LOTTERY</strong>
            <small>包子幸运大转盘·焕新版</small>
          </span>
        </a>
        <nav class="bz-nav" role="tablist" aria-label="工作台导航">
          <button
            v-for="item in viewNames"
            :key="item"
            class="bz-nav-item"
            :class="{ 'is-active': view === item }"
            type="button"
            role="tab"
            :aria-selected="view === item"
            @click="switchView(item)"
          >
            <Icon :name="viewIcon[item]" :size="15" />
            <span>{{ viewLabel[item] }}</span>
            <em v-if="item === 'records'" class="bz-nav-count">{{ snapshot.records.length }}</em>
          </button>
        </nav>
        <div class="bz-topbar-actions">
          <span class="bz-live" :data-busy="snapshot.running"><i />{{ snapshot.running ? '运行中' : '实时工作台' }}</span>
          <button
            class="bz-icon-button"
            type="button"
            :aria-label="theme === 'dark' ? '切换浅色主题' : '切换深色主题'"
            :aria-pressed="theme === 'dark'"
            @click="toggleTheme"
          >
            <Icon :name="theme === 'dark' ? 'sun' : 'moon'" :size="15" />
          </button>
          <button v-if="canClose" class="bz-icon-button" type="button" aria-label="关闭" @click="emit('close')">
            <Icon name="close" :size="15" />
          </button>
        </div>
      </header>

      <main class="bz-main">
        <div v-if="requestError" class="bz-alert is-error" role="alert">
          <Icon name="alert" :size="15" />
          <div>{{ requestError }}</div>
        </div>
        <div v-if="snapshot.pending" class="bz-alert" role="alert">
          <Icon name="alert" :size="15" />
          <div>
            <strong>存在待核对请求</strong> {{ snapshot.pending_detail }}。旧请求不会重发，未知奖品不计入统计；
            下次运行会先归档，再发起新的抽奖。
          </div>
        </div>
        <div v-if="snapshot.unknown_guard" class="bz-alert" role="alert">
          <Icon name="info" :size="15" />
          <div>
            <strong>历史未知结果尚未核对</strong> 中奖邮件清理仍按自动清理设置执行；请在站点核对后，
            到设置页勾选一次「已在站点核对所有未知抽奖结果」。
          </div>
        </div>

        <div v-if="snapshot.last_stop_reason && !actionIsStop" class="bz-alert" role="status">
          <Icon name="info" :size="15" />
          <div><strong>上轮停止原因</strong> {{ snapshot.last_stop_reason }}</div>
        </div>

        <div v-if="loading" class="bz-loading"><span class="bz-spinner" />正在读取工作台…</div>

        <template v-else>
          <section v-if="view === 'overview'" class="bz-view" role="tabpanel" aria-labelledby="bz-overview-heading">
            <div class="bz-hero bz-glass">
              <div class="bz-hero-copy">
                <span class="bz-eyebrow"><Icon name="coin" :size="12" /> BAOZI LUCKY DRAW</span>
                <h1 id="bz-overview-heading">今天，也去转一转<span>.</span></h1>
                <p class="bz-hero-sub">
                  单抽与官方十连按配置节奏排队；站点明确拒绝不会误标待核对，结果不明时停止且不重发付费请求。
                </p>
                <div class="bz-hero-meta">
                  <span class="bz-status" :class="statusClass">{{ statusLabel }}</span>
                  <span class="bz-chip">⏱ 最小间隔 <strong>{{ snapshot.interval }}s</strong></span>
                  <span class="bz-chip">🎯 {{ modeText }}</span>
                  <span class="bz-chip">🕐 下次 <strong>{{ nextRunText }}</strong></span>
                </div>
                <div class="bz-hero-actions">
                  <button
                    class="bz-button"
                    :class="actionIsStop ? 'bz-button-stop' : 'bz-button-primary'"
                    type="button"
                    :disabled="actionPending || snapshot.starting"
                    @click="handleAction"
                  >
                    <Icon :name="actionIsStop ? 'stop' : 'play'" :size="14" />
                    {{ actionPending ? '处理中…' : actionLabel }}
                  </button>
                  <button class="bz-button bz-button-ghost" type="button" :disabled="loading" @click="refresh">
                    <Icon name="refresh" :size="14" />刷新
                  </button>
                </div>
              </div>
              <div class="bz-balance bz-glass">
                <div class="bz-balance-label"><Icon name="coin" :size="13" />当前魔力</div>
                <div class="bz-balance-value" :class="{ 'is-muted': snapshot.balance.value === null }">
                  {{ balanceText }}
                </div>
                <div class="bz-balance-foot">{{ balanceTimeText }}</div>
              </div>
            </div>

            <div class="bz-kpis">
              <article class="bz-kpi bz-glass">
                <div class="bz-kpi-label"><Icon name="dice" :size="13" />今日抽奖</div>
                <div class="bz-kpi-value">{{ formatNumber(snapshot.today.count) }}<small> 次</small></div>
                <div class="bz-kpi-note">{{ snapshot.today.rounds }} 轮 · 中奖 {{ snapshot.today.wins }} 次</div>
              </article>
              <article class="bz-kpi bz-glass">
                <div class="bz-kpi-label"><Icon name="chart" :size="13" />今日盈亏</div>
                <div class="bz-kpi-value" :class="pnlClass(snapshot.today.pnl)">{{ signed(snapshot.today.pnl) }}</div>
                <div class="bz-kpi-note">消耗 {{ formatNumber(snapshot.today.cost) }} · 获得 {{ formatNumber(snapshot.today.magic) }}</div>
              </article>
              <article class="bz-kpi bz-glass">
                <div class="bz-kpi-label"><Icon name="record" :size="13" />累计抽奖</div>
                <div class="bz-kpi-value">{{ formatCompact(snapshot.total.count) }}<small> 次</small></div>
                <div class="bz-kpi-note">{{ formatNumber(snapshot.total.rounds) }} 轮已确认</div>
              </article>
              <article class="bz-kpi bz-glass">
                <div class="bz-kpi-label"><Icon name="coin" :size="13" />累计总盈亏</div>
                <div class="bz-kpi-value" :class="pnlClass(snapshot.total.pnl)">{{ signed(snapshot.total.pnl) }}</div>
                <div class="bz-kpi-note">中奖 {{ formatNumber(snapshot.total.wins) }} 次 · 谢谢参与 {{ formatNumber(snapshot.total.thankyou) }}</div>
              </article>
            </div>

            <section class="bz-panel bz-glass">
              <div class="bz-panel-head">
                <div class="bz-panel-title">
                  <Icon name="gift" :size="15" />
                  <h2>奖品总览</h2>
                  <small>按已确认中奖次数累计</small>
                </div>
                <button class="bz-link" type="button" @click="switchView('statistics')">查看分布</button>
              </div>
              <div class="bz-panel-body">
                <div v-if="overviewPrizes.length" class="bz-prizes">
                  <div v-for="prize in overviewPrizes" :key="prize.name" class="bz-prize">
                    <span class="bz-prize-icon" aria-hidden="true">{{ iconFor(prize.type) }}</span>
                    <div>
                      <div class="bz-prize-name">{{ prize.name }}</div>
                      <div class="bz-prize-value">{{ formatNumber(prize.count) }}<small> 次</small></div>
                    </div>
                  </div>
                </div>
                <div v-else class="bz-empty">
                  <Icon name="gift" :size="26" />
                  还没有已确认的中奖记录，运行一轮后这里会亮起来。
                </div>
              </div>
            </section>

            <div class="bz-panel-grid">
              <section class="bz-panel bz-glass">
                <div class="bz-panel-head">
                  <div class="bz-panel-title">
                    <Icon name="chart" :size="15" />
                    <h2>今日概览</h2>
                  </div>
                </div>
                <div class="bz-panel-body">
                  <div class="bz-table-wrap">
                  <table class="bz-table">
                    <tbody>
                      <tr><td class="is-name">抽奖轮次</td><td class="is-num">{{ formatNumber(snapshot.today.rounds) }} 轮</td></tr>
                      <tr><td class="is-name">抽奖次数</td><td class="is-num">{{ formatNumber(snapshot.today.count) }} 次</td></tr>
                      <tr><td class="is-name">消耗魔力</td><td class="is-num">{{ formatNumber(snapshot.today.cost) }}</td></tr>
                      <tr><td class="is-name">总获得魔力（含已确认回收）</td><td class="is-num">{{ formatNumber(snapshot.today.magic) }}</td></tr>
                      <tr><td class="is-name">抽奖获得魔力</td><td class="is-num">{{ formatNumber(snapshot.today.draw_magic ?? 0) }}</td></tr>
                      <tr><td class="is-name">其中：邀请达上限自动兑换</td><td class="is-num">{{ formatNumber(snapshot.today.invite_conversion_count ?? 0) }} 次 · {{ formatNumber(snapshot.today.invite_conversion_magic ?? 0) }} 魔力</td></tr>
                      <tr><td class="is-name">邀请回收数量</td><td class="is-num">{{ formatNumber(snapshot.today.reclaim_count ?? 0) }} 个</td></tr>
                      <tr><td class="is-name">邀请回收获得魔力</td><td class="is-num">{{ formatNumber(snapshot.today.reclaim_magic ?? 0) }}</td></tr>
                      <tr v-if="snapshot.today.reclaim_unconfirmed"><td class="is-name">回收数量 / 收益待确认</td><td class="is-num">{{ formatNumber(snapshot.today.reclaim_unconfirmed) }} 笔</td></tr>
                      <tr>
                        <td class="is-name">魔力盈亏</td>
                        <td class="is-num" :class="pnlClass(snapshot.today.pnl)">{{ signed(snapshot.today.pnl) }}</td>
                      </tr>
                      <tr><td class="is-name">中奖 / 谢谢参与</td><td class="is-num">{{ snapshot.today.wins }} / {{ snapshot.today.thankyou }}</td></tr>
                    </tbody>
                  </table>
                  </div>
                  <p class="bz-note">今日按本机日期统计；总获得 = 抽奖魔力 + 已确认回收魔力，盈亏再减抽奖消耗。达上限自动兑换已包含在抽奖魔力中，不重复相加；待确认回收收益不计入。</p>
                </div>
              </section>

              <section class="bz-panel bz-glass">
                <div class="bz-panel-head">
                  <div class="bz-panel-title">
                    <Icon name="record" :size="15" />
                    <h2>最近记录</h2>
                  </div>
                  <button class="bz-link" type="button" @click="switchView('records')">全部记录</button>
                </div>
                <div class="bz-panel-body">
                  <div v-if="recentRecords.length" class="bz-records">
                    <div v-for="record in recentRecords" :key="record.number ?? record.id ?? record.time" class="bz-record">
                      <div class="bz-record-time"><strong>{{ formatDateTime(record.time) }}</strong>{{ record.type === 'reclaim' ? '邀请回收' : `${record.count} 次` }}</div>
                      <div class="bz-record-prizes">
                        <span v-if="record.type === 'reclaim'" class="bz-tag">邀请回收</span>
                        <span
                          v-for="prize in record.prizes.slice(0, 4)"
                          :key="prize[0]"
                          class="bz-tag"
                          :class="{ 'is-thankyou': prize[0].includes('谢谢参与') }"
                        >{{ prize[0] }} ×{{ prize[1] }}</span>
                      </div>
                      <div class="bz-record-pnl">
                        <strong :class="pnlClass(record.pnl)">{{ signed(record.pnl) }}</strong>
                        <small>消耗 {{ formatNumber(record.cost) }}</small>
                      </div>
                    </div>
                  </div>
                  <div v-else class="bz-empty">
                    <Icon name="record" :size="26" />
                    还没有运行记录。
                  </div>
                  <p class="bz-note">{{ lastUpdatedText }}</p>
                </div>
              </section>
            </div>
          </section>

          <section v-else-if="view === 'statistics'" class="bz-view" role="tabpanel" aria-labelledby="bz-statistics-heading">
            <div class="bz-panel">
              <div class="bz-panel-head">
                <div class="bz-panel-title">
                  <Icon name="chart" :size="15" />
                  <h2 id="bz-statistics-heading">近 14 天盈亏</h2>
                  <small>按日期累计</small>
                </div>
                <span class="bz-chip">区间合计 <strong :class="pnlClass(dailyTotal)">{{ signed(dailyTotal) }}</strong></span>
              </div>
              <div class="bz-panel-body">
                <div v-if="dailyBars.length" class="bz-chart" role="img" aria-label="近 14 天盈亏柱状图">
                  <div v-for="bar in dailyBars" :key="bar.date" class="bz-chart-col">
                    <span class="bz-chart-value" :class="pnlClass(bar.pnl)">{{ signed(bar.pnl) }}</span>
                    <div
                      class="bz-chart-bar"
                      :class="bar.pnl < 0 ? 'is-negative' : bar.pnl === 0 ? 'is-zero' : ''"
                      :style="{ height: `${bar.height}%` }"
                      :title="`${bar.date}：${signed(bar.pnl)}`"
                    />
                    <span class="bz-chart-label">{{ bar.label }}</span>
                  </div>
                </div>
                <div v-else class="bz-empty"><Icon name="chart" :size="26" />还没有可统计的抽奖记录。</div>
              </div>
            </div>

            <div class="bz-kpis">
              <article class="bz-kpi bz-glass">
                <div class="bz-kpi-label">今日消耗</div>
                <div class="bz-kpi-value">{{ formatNumber(snapshot.today.cost) }}</div>
                <div class="bz-kpi-note">获得 {{ formatNumber(snapshot.today.magic) }}</div>
              </article>
              <article class="bz-kpi bz-glass">
                <div class="bz-kpi-label">今日盈亏</div>
                <div class="bz-kpi-value" :class="pnlClass(snapshot.today.pnl)">{{ signed(snapshot.today.pnl) }}</div>
                <div class="bz-kpi-note">今日 {{ snapshot.today.rounds }} 轮</div>
              </article>
              <article class="bz-kpi bz-glass">
                <div class="bz-kpi-label">累计消耗</div>
                <div class="bz-kpi-value">{{ formatCompact(snapshot.total.cost) }}</div>
                <div class="bz-kpi-note">获得 {{ formatCompact(snapshot.total.magic) }}</div>
              </article>
              <article class="bz-kpi bz-glass">
                <div class="bz-kpi-label">累计盈亏</div>
                <div class="bz-kpi-value" :class="pnlClass(snapshot.total.pnl)">{{ signed(snapshot.total.pnl) }}</div>
                <div class="bz-kpi-note">中奖 {{ formatNumber(snapshot.total.wins) }} 次</div>
              </article>
            </div>

            <section class="bz-panel bz-glass" aria-labelledby="bz-earnings-heading">
              <div class="bz-panel-head">
                <div class="bz-panel-title">
                  <Icon name="coin" :size="15" />
                  <h2 id="bz-earnings-heading">魔力收益明细</h2>
                </div>
              </div>
              <div class="bz-panel-body">
                <div class="bz-table-wrap">
                  <table class="bz-table" aria-label="今日与累计魔力收益明细">
                    <thead><tr><th>项目</th><th class="is-num">今日</th><th class="is-num">累计</th></tr></thead>
                    <tbody>
                      <tr><td class="is-name">抽奖获得魔力</td><td class="is-num">{{ formatNumber(snapshot.today.draw_magic ?? 0) }}</td><td class="is-num">{{ formatNumber(snapshot.total.draw_magic ?? 0) }}</td></tr>
                      <tr><td class="is-name">其中：邀请达上限自动兑换次数</td><td class="is-num">{{ formatNumber(snapshot.today.invite_conversion_count ?? 0) }}</td><td class="is-num">{{ formatNumber(snapshot.total.invite_conversion_count ?? 0) }}</td></tr>
                      <tr><td class="is-name">其中：邀请达上限自动兑换魔力</td><td class="is-num">{{ formatNumber(snapshot.today.invite_conversion_magic ?? 0) }}</td><td class="is-num">{{ formatNumber(snapshot.total.invite_conversion_magic ?? 0) }}</td></tr>
                      <tr><td class="is-name">邀请回收数量</td><td class="is-num">{{ formatNumber(snapshot.today.reclaim_count ?? 0) }}</td><td class="is-num">{{ formatNumber(snapshot.total.reclaim_count ?? 0) }}</td></tr>
                      <tr><td class="is-name">邀请回收获得魔力</td><td class="is-num">{{ formatNumber(snapshot.today.reclaim_magic ?? 0) }}</td><td class="is-num">{{ formatNumber(snapshot.total.reclaim_magic ?? 0) }}</td></tr>
                      <tr><td class="is-name">回收数量 / 收益待确认</td><td class="is-num">{{ formatNumber(snapshot.today.reclaim_unconfirmed ?? 0) }}</td><td class="is-num">{{ formatNumber(snapshot.total.reclaim_unconfirmed ?? 0) }}</td></tr>
                      <tr><td class="is-name">总获得魔力</td><td class="is-num">{{ formatNumber(snapshot.today.magic) }}</td><td class="is-num">{{ formatNumber(snapshot.total.magic) }}</td></tr>
                      <tr><td class="is-name">魔力盈亏</td><td class="is-num" :class="pnlClass(snapshot.today.pnl)">{{ signed(snapshot.today.pnl) }}</td><td class="is-num" :class="pnlClass(snapshot.total.pnl)">{{ signed(snapshot.total.pnl) }}</td></tr>
                    </tbody>
                  </table>
                </div>
                <p class="bz-note">总获得 = 抽奖魔力 + 已确认回收魔力；达上限自动兑换是抽奖收益的一部分，不再相加。回收数量与收益分别确认，待确认收益不计入；回收不是抽奖奖品，不增加抽奖次数、中奖次数或奖品占比。旧记录缺少的拆分字段显示 0，不从余额推算。</p>
              </div>
            </section>

            <section class="bz-panel bz-glass">
              <div class="bz-panel-head">
                <div class="bz-panel-title">
                  <Icon name="gift" :size="15" />
                  <h2>奖品分布</h2>
                  <small>占全部奖品次数</small>
                </div>
              </div>
              <div class="bz-panel-body">
                <div v-if="prizeRows.length" class="bz-table-wrap">
                  <table class="bz-table">
                    <thead>
                      <tr><th>奖品</th><th class="is-num">次数</th><th>占比</th></tr>
                    </thead>
                    <tbody>
                      <tr v-for="row in prizeRows" :key="row.name">
                        <td class="is-name">{{ iconFor(row.type) }} {{ row.name }}</td>
                        <td class="is-num">{{ formatNumber(row.count) }}</td>
                        <td>
                          <div class="bz-share">
                            <div class="bz-share-track"><div class="bz-share-fill" :style="{ width: `${row.share}%` }" /></div>
                            <span class="bz-share-text">{{ row.share.toFixed(1) }}%</span>
                          </div>
                        </td>
                      </tr>
                    </tbody>
                  </table>
                </div>
                <div v-else class="bz-empty"><Icon name="gift" :size="26" />还没有奖品数据。</div>
              </div>
            </section>
          </section>

          <section v-else-if="view === 'records'" class="bz-view" role="tabpanel" aria-labelledby="bz-records-heading">
            <section class="bz-panel bz-glass">
              <div class="bz-panel-head">
                <div class="bz-panel-title">
                  <Icon name="record" :size="15" />
                  <h2 id="bz-records-heading">抽奖记录</h2>
                  <small>保留最近 {{ snapshot.scope.limit }} 轮</small>
                </div>
                <div class="bz-toolbar">
                  <label class="bz-search">
                    <Icon name="search" :size="14" />
                    <input v-model="search" type="search" placeholder="搜索奖品或盈亏" aria-label="搜索抽奖记录" />
                  </label>
                  <div class="bz-filter" role="group" aria-label="记录筛选">
                    <button type="button" :class="{ 'is-active': recordFilter === 'all' }" @click="recordFilter = 'all'">全部</button>
                    <button type="button" :class="{ 'is-active': recordFilter === 'profit' }" @click="recordFilter = 'profit'">盈利</button>
                    <button type="button" :class="{ 'is-active': recordFilter === 'loss' }" @click="recordFilter = 'loss'">亏损</button>
                  </div>
                </div>
              </div>
              <div class="bz-panel-body">
                <div v-if="filteredRecords.length" class="bz-records">
                  <div v-for="record in filteredRecords" :key="record.number ?? record.id ?? record.time" class="bz-record">
                    <div class="bz-record-time">
                      <strong>{{ formatDateTime(record.time, true) }}</strong>
                      {{ record.type === 'reclaim' ? '邀请回收 · 独立入账' : `${record.count} 次 · 余额 ${record.balance === null ? '—' : formatNumber(record.balance)}` }}
                    </div>
                    <div class="bz-record-prizes">
                      <span v-if="record.type === 'reclaim'" class="bz-tag">邀请回收</span>
                      <span
                        v-for="prize in record.prizes"
                        :key="prize[0]"
                        class="bz-tag"
                        :class="{ 'is-thankyou': prize[0].includes('谢谢参与') }"
                      >{{ prize[0] }} ×{{ prize[1] }}</span>
                    </div>
                    <div class="bz-record-pnl">
                      <strong :class="pnlClass(record.pnl)">{{ signed(record.pnl) }}</strong>
                      <small>消耗 {{ formatNumber(record.cost) }} · 总获得 {{ formatNumber(record.earned) }}</small>
                      <small>抽奖 {{ formatNumber(record.draw_magic ?? 0) }} · 回收 {{ formatNumber(record.reclaim_count ?? 0) }} 个 / {{ formatNumber(record.reclaim_magic ?? 0) }} 魔力</small>
                    </div>
                  </div>
                </div>
                <div v-else class="bz-empty">
                  <Icon name="record" :size="26" />
                  {{ snapshot.records.length ? '没有匹配当前筛选的记录。' : '还没有运行记录。' }}
                </div>
                <p class="bz-note">
                  共 {{ snapshot.scope.rounds }} 轮本地记录{{ snapshot.scope.from ? `，最早 ${formatDateTime(snapshot.scope.from, true)}` : '' }}。
                  已清理的旧记录无法恢复；未知结果不计入统计。
                </p>
              </div>
            </section>
          </section>

          <section v-else class="bz-view" role="tabpanel" aria-labelledby="bz-settings-heading">
            <div class="bz-settings">
              <div>
                <SettingsEditor
                  :initial-config="config"
                  mode="standalone"
                  :loading="configLoading"
                  :saving="configSaving"
                  :feedback="configFeedback"
                  :error="configError"
                  @save="saveConfig"
                  @reload="readConfig"
                />
              </div>
              <aside class="bz-side-note">
                <strong id="bz-settings-heading">运行前请确认</strong>
                <ul>
                  <li>保存后立即运行、定时任务和「立即执行」都会消耗魔力。</li>
                  <li>建议先设置「至少保留魔力」，再用少量次数试跑。</li>
                  <li>结果不明时本轮会停止并保留待核对标记，不会重发付费请求。</li>
                  <li>手动 Cookie 模式需要完整 Cookie，请勿发到聊天或日志。</li>
                </ul>
                <div class="bz-test-warning">
                  自动回收临时邀请为测试功能，不保证稳定性。回收异常只会暂停本轮回收，不会中断抽奖、统计、站内信清理和通知。
                </div>
              </aside>
            </div>
          </section>
        </template>
      </main>
    </div>
  </div>
</template>
