<script setup lang="ts">
import { computed, getCurrentInstance, onBeforeUnmount, onMounted, ref } from 'vue';
import Icon from './Icon.vue';
import SettingsEditor from './SettingsEditor.vue';
import {
  cloneConfig,
  configFromResponse,
  errorMessage,
  pluginFormPath,
  pluginPath,
  requestHost,
} from '../lib/api';
import { useWorkbench } from '../composables/useWorkbench';
import { useHostEnvironment } from '../lib/hostEnv';
import type { FederationProps, PluginConfig, RoundRecord } from '../types';
import QingWaMark from './QingWaMark.vue';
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
// 宿主在插件弹窗里以 onClose 传入关闭能力，侧栏全页不传；没有监听方时不显示关闭按钮。
const canClose = computed(() => typeof instance?.vnode.props?.onClose === 'function');

function requestClose(): void {
  emit('close');
}

const viewNames = ['overview', 'statistics', 'records', 'settings'] as const;
type ViewName = (typeof viewNames)[number];
const view = ref<ViewName>('overview');
// App 客户端自带主题，插件默认跟随以免深色壳里出现一整块浅色面板；
// 用户手动切换后以本次选择为准，不写死到宿主。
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
// App 里整页滚动容器是根节点本身，切页时要滚动它而不是 window。
const rootRef = ref<HTMLElement>();
const search = ref('');
const recordFilter = ref('all');
const siteRecordsPage = ref(1);
const siteRecordsLimit = ref(50);
const config = ref<PluginConfig>({ ...props.initialConfig });
const configLoading = ref(false);
const configSaving = ref(false);
const configFeedback = ref('');
const configError = ref('');
const configReadController = ref<AbortController>();
const configSaveController = ref<AbortController>();
let mounted = true;

const { snapshot, loading, actionPending, requestError, lastUpdated, refresh, performAction } =
  useWorkbench(props.api, props.pluginId, props.pollIntervalMs);
const numberFormat = new Intl.NumberFormat('zh-CN');
const viewLabel: Record<ViewName, string> = {
  overview: '总览',
  statistics: '统计',
  records: '抽奖记录',
  settings: '任务设置',
};
const stateLabel = computed(
  () =>
    ({ idle: '就绪', queued: '排队中', running: '运行中', stopping: '停止中' })[
      snapshot.value.state
    ],
);
const actionIsStop = computed(
  () =>
    snapshot.value.running ||
    snapshot.value.state === 'running' ||
    snapshot.value.state === 'queued',
);
const actionLabel = computed(() => (actionIsStop.value ? '请求停止' : '立即执行'));
const estimatedRunCost = computed(() => {
  const maxCount = Number(config.value.max_count ?? 0);
  const unitCost = snapshot.value.cost_per_draw;
  return maxCount > 0 && unitCost !== null ? maxCount * unitCost : null;
});
// 上限低于所选连抽时后端会拒绝启动；在点击时直接说明原因，避免用户以为已在抽 5/10 连抽。
const batchLimitConflict = computed(() => {
  if (config.value.gambler_mode) return false;
  const maxCount = Number(config.value.max_count ?? 0);
  const batchSize = Number(config.value.batch_size || 1);
  return (
    Number.isFinite(maxCount) &&
    Number.isFinite(batchSize) &&
    maxCount > 0 &&
    batchSize > 1 &&
    maxCount < batchSize
  );
});
const filteredRecords = computed(() => {
  const query = search.value.trim().toLocaleLowerCase('zh-CN');
  return snapshot.value.records.filter((record) => {
    const state = record.status || record.stop_reason || (record.pnl >= 0 ? '已完成' : '有亏损');
    const searchable = [
      record.time,
      record.number,
      record.stop_reason,
      state,
      record.count,
      record.pnl,
    ]
      .join(' ')
      .toLocaleLowerCase('zh-CN');
    const matchesQuery = !query || searchable.includes(query);
    const matchesFilter =
      recordFilter.value === 'all' ||
      (recordFilter.value === 'profit' && record.pnl >= 0) ||
      (recordFilter.value === 'loss' && record.pnl < 0) ||
      (recordFilter.value === 'stopped' && Boolean(record.stop_reason));
    return matchesQuery && matchesFilter;
  });
});
const dailyBars = computed(() => {
  const entries = snapshot.value.daily.slice(-7);
  const max = Math.max(1, ...entries.map((entry) => Math.abs(entry.pnl)));
  return entries.map((entry) => ({
    ...entry,
    height: Math.max(4, Math.round((Math.abs(entry.pnl) / max) * 100)),
  }));
});
const chartTotal = computed(() => dailyBars.value.reduce((total, entry) => total + entry.pnl, 0));
const prizeUnits: Record<string, string> = {
  beans: '蝌蚪',
  vip: '天',
  rainbow: '天',
  upload: 'GB',
  invite: '个',
  makeup: '个',
  rename_card: '张',
  badge: '枚',
};
const prizeUnit = (type: string) => prizeUnits[type] ?? '数量';
const publicError = computed(() => requestError.value || snapshot.value.error || '');

async function readFullConfig(signal: AbortSignal): Promise<PluginConfig> {
  const [formResponse, configResponse] = await Promise.all([
    requestHost(props.api, 'get', pluginFormPath(props.pluginId), undefined, signal),
    requestHost(props.api, 'get', pluginPath(props.pluginId), undefined, signal),
  ]);
  return {
    ...configFromResponse(formResponse),
    ...configFromResponse(configResponse),
  };
}

async function loadConfig(): Promise<void> {
  if (!props.pluginId || !mounted) return;
  configReadController.value?.abort();
  const controller = new AbortController();
  configReadController.value = controller;
  configLoading.value = true;
  configError.value = '';
  try {
    const current = await readFullConfig(controller.signal);
    if (!mounted || controller.signal.aborted) return;
    config.value = { ...cloneConfig(props.initialConfig), ...current };
    configFeedback.value = '已重新读取宿主默认值与当前配置。';
  } catch (error) {
    if (mounted && !controller.signal.aborted) configError.value = errorMessage(error);
  } finally {
    if (configReadController.value === controller) configReadController.value = undefined;
    if (mounted && !controller.signal.aborted) configLoading.value = false;
  }
}

async function saveConfig(next: PluginConfig): Promise<void> {
  if (configSaving.value || !props.pluginId) return;
  configSaveController.value?.abort();
  const controller = new AbortController();
  configSaveController.value = controller;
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
    );
    if (!mounted || controller.signal.aborted) return;
    const successMessage =
      typeof response === 'object' && response !== null && 'message' in response
        ? String(response.message)
        : '配置已保存。';
    try {
      const persisted = await readFullConfig(controller.signal);
      if (!mounted || controller.signal.aborted) return;
      config.value = { ...next, ...persisted };
      config.value.onlyonce = false;
      config.value.stop_current = false;
      configFeedback.value = `${successMessage} 已重新读取配置，一次性开关已复位。`;
    } catch (readError) {
      if (!mounted || controller.signal.aborted) return;
      config.value = { ...next, onlyonce: false, stop_current: false };
      configFeedback.value = `${successMessage} 但重新读取失败，一次性开关已在本页复位。`;
      configError.value = errorMessage(readError);
    }
  } catch (error) {
    if (mounted && !controller.signal.aborted) {
      configError.value = errorMessage(error);
      configFeedback.value = '保存失败；修改仍保留在表单中，可以修正后重试。';
    }
  } finally {
    if (configSaveController.value === controller) configSaveController.value = undefined;
    if (mounted && !controller.signal.aborted) configSaving.value = false;
  }
}

function handleAction(): void {
  if (actionIsStop.value) {
    void performAction('stop');
    return;
  }
  if (batchLimitConflict.value) {
    const maxCount = Number(config.value.max_count ?? 0);
    const batchSize = Number(config.value.batch_size || 1);
    const message = `当前每轮上限 ${formatNumber(maxCount)} 抽，小于所选 ${formatNumber(batchSize)} 连抽，启动会被拒绝。请先到「任务设置」把上限提高到至少 ${formatNumber(batchSize)} 抽，或改回单抽。`;
    if (typeof window !== 'undefined') window.alert(message);
    switchView('settings');
    return;
  }
  const unitCost = snapshot.value.cost_per_draw;
  const batchSize = Number(config.value.batch_size || 1);
  const estimate = estimatedRunCost.value;
  const costDescription =
    unitCost === null
      ? '目前没有单抽费用信息，无法计算预估消耗。'
      : estimate === null
        ? `单抽 ${formatNumber(unitCost)} 蝌蚪；本轮次数未设上限，无法计算最大总消耗。`
        : `本轮最多 ${formatNumber(Number(config.value.max_count))} 抽，按单抽 ${formatNumber(unitCost)} 蝌蚪估算，最高约 ${formatNumber(estimate)} 蝌蚪。`;
  const message = `确定启动 青蛙 幸运大转盘？\n\n${costDescription}\n当前每批 ${formatNumber(batchSize)} 抽。实际消耗以站点返回为准。VIP 与徽章转换仅在响应确认后计入收益。`;
  if (typeof window !== 'undefined' && window.confirm(message)) void performAction('start');
}

function changeSiteRecordsPage(page: number): void {
  siteRecordsPage.value = page;
  void refresh(page, siteRecordsLimit.value);
}

async function resolveUnknown(consumed: boolean): Promise<void> {
  const guard = snapshot.value.outcome_unknown;
  if (!guard) return;
  const prompt = consumed
    ? `已确认站点扣除了这 ${formatNumber(guard.count)} 抽（${formatNumber(guard.cost)} 蝌蚪）？\n\n将只补记消耗，奖品不计入统计，并解除提交保护。`
    : `已确认站点没有扣除这 ${formatNumber(guard.count)} 抽的费用？\n\n将解除提交保护，不写入任何消耗。`;
  if (typeof window !== 'undefined' && !window.confirm(prompt)) return;
  try {
    await requestHost(props.api, 'post', pluginPath(props.pluginId, '/workbench/resolve'), {
      consumed,
    });
    requestError.value = '';
    await refresh(siteRecordsPage.value, siteRecordsLimit.value);
  } catch (error) {
    requestError.value = errorMessage(error);
  }
}

async function clearUnknownHistory(): Promise<void> {
  if (
    typeof window !== 'undefined' &&
    !window.confirm('确认已在站点核对完这些批次？将只清除提示，不改动已入账统计。')
  )
    return;
  try {
    await requestHost(props.api, 'post', pluginPath(props.pluginId, '/workbench/resolve'), {
      consumed: false,
    });
    requestError.value = '';
    await refresh(siteRecordsPage.value, siteRecordsLimit.value);
  } catch (error) {
    requestError.value = errorMessage(error);
  }
}

function changeSiteRecordsLimit(event: Event): void {
  siteRecordsLimit.value = Number((event.target as HTMLSelectElement).value);
  siteRecordsPage.value = 1;
  void refresh(1, siteRecordsLimit.value);
}

function pnlClass(value: number): 'positive' | 'negative' | 'neutral' {
  if (value > 0) return 'positive';
  return value < 0 ? 'negative' : 'neutral';
}

function formatNumber(value: number | null | undefined): string {
  return value === null || value === undefined ? '—' : numberFormat.format(value);
}

function formatSigned(value: number): string {
  return `${value > 0 ? '+' : ''}${formatNumber(value)}`;
}

function formatRecordTime(value: string | null | undefined): string {
  if (!value) return '—';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  const pad = (part: number) => String(part).padStart(2, '0');
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(
    date.getHours(),
  )}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`;
}

function formatScopeDay(value: string | null | undefined): string {
  const formatted = formatRecordTime(value);
  return formatted === '—' ? '—' : formatted.slice(0, 10);
}

function displayDate(value: string | null): string {
  if (!value) return '暂无计划';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString('zh-CN');
}

function statusFor(record: RoundRecord): string {
  return record.status || record.stop_reason || (record.pnl >= 0 ? '已完成' : '有亏损');
}

function statusClass(record: RoundRecord): string {
  if (record.pnl < 0) return 'badge-error';
  return record.stop_reason ? 'badge-success' : 'badge-primary';
}

function switchView(next: ViewName): void {
  view.value = next;
  if (typeof window === 'undefined') return;
  if (host.value.isShell && rootRef.value) {
    rootRef.value.scrollTo({ top: 0, behavior: 'smooth' });
    return;
  }
  window.scrollTo({ top: 0, behavior: 'smooth' });
}

function focusMain(): void {
  if (typeof document === 'undefined') return;
  document.getElementById('qingwawheel-main')?.focus();
}

onMounted(() => {
  void loadConfig();
});

onBeforeUnmount(() => {
  mounted = false;
  configReadController.value?.abort();
  configSaveController.value?.abort();
});
</script>

<template>
  <div ref="rootRef" class="qingwawheel-root" :data-theme="theme" v-bind="hostAttributes">
    <a class="skip-link" href="#qingwawheel-main" @click.prevent="focusMain">跳到主要内容</a>
    <div class="ambient ambient-primary" aria-hidden="true" />
    <div class="ambient ambient-info" aria-hidden="true" />
    <div class="app-shell">
      <header class="topbar">
        <a
          class="brand"
          href="#overview"
          aria-label="青蛙 抽奖工作台"
          @click.prevent="switchView('overview')"
        >
          <QingWaMark class="brand-mark" :size="42" />
          <span class="brand-copy"><strong>青蛙</strong><small>幸运大转盘·焕新版</small></span>
        </a>
        <nav class="main-nav" aria-label="主要导航" role="tablist">
          <button
            v-for="item in viewNames"
            :key="item"
            class="nav-item"
            :class="{ 'is-active': view === item }"
            type="button"
            role="tab"
            :aria-selected="view === item"
            @click="switchView(item)"
          >
            <Icon
              :name="
                item === 'overview'
                  ? 'grid'
                  : item === 'statistics'
                    ? 'chart'
                    : item === 'records'
                      ? 'record'
                      : 'settings'
              "
              :size="16"
            />
            <span>{{ viewLabel[item] }}</span>
            <em v-if="item === 'records'" class="nav-count">{{ snapshot.records.length }}</em>
          </button>
        </nav>
        <div class="topbar-actions">
          <span class="live-pill"><span />实时工作台</span>
          <button
            class="icon-button"
            type="button"
            :aria-label="theme === 'dark' ? '切换浅色主题' : '切换深色主题'"
            :aria-pressed="theme === 'dark'"
            @click="theme = theme === 'dark' ? 'light' : 'dark'"
          >
            <Icon :name="theme === 'dark' ? 'sun' : 'moon'" :size="15" />
          </button>
          <button
            v-if="canClose"
            class="icon-button"
            type="button"
            aria-label="关闭"
            title="关闭"
            @click="requestClose"
          >
            <Icon name="close" :size="15" />
          </button>
        </div>
      </header>

      <main id="qingwawheel-main" tabindex="-1">
        <div v-if="publicError" class="error-banner" role="alert">
          <Icon name="info" />{{ publicError }}
        </div>
        <div v-if="snapshot.outcome_unknown" class="guard-banner" role="alert">
          <div>
            <strong>上一笔付费提交结果待确认</strong>
            <p>
              {{ snapshot.outcome_unknown.time || '时间未知' }} · 约
              {{ formatNumber(snapshot.outcome_unknown.count) }} 抽 /
              {{ formatNumber(snapshot.outcome_unknown.cost) }}
              蝌蚪。为避免重复扣费，已暂停新的抽奖提交。
              请先登录站点核对中奖记录与余额，再在下方确认一次。
            </p>
          </div>
          <div class="guard-actions">
            <button class="button button-secondary" type="button" @click="resolveUnknown(false)">
              站点未扣费
            </button>
            <button class="button button-danger" type="button" @click="resolveUnknown(true)">
              站点已扣费
            </button>
          </div>
        </div>
        <div v-else-if="snapshot.unknown_history.length" class="guard-banner" role="status">
          <div>
            <strong>有 {{ snapshot.unknown_history.length }} 笔历史结果未计入统计</strong>
            <p>
              最近一笔：{{ formatRecordTime(snapshot.unknown_history.at(-1)?.time) }} · 约
              {{ formatNumber(snapshot.unknown_history.at(-1)?.count) }} 抽 /
              {{ formatNumber(snapshot.unknown_history.at(-1)?.cost) }}
              蝌蚪。已归档，不影响后续抽奖； 到站点核对后可清除提示。
            </p>
          </div>
          <div class="guard-actions">
            <button class="button button-secondary" type="button" @click="clearUnknownHistory">
              已在站点核对，清除提示
            </button>
          </div>
        </div>
        <section
          v-if="view === 'overview'"
          class="view-panel"
          role="tabpanel"
          aria-labelledby="overview-heading"
        >
          <div class="page-heading">
            <div>
              <div class="eyebrow">青蛙 · LOTTERY CONTROL</div>
              <h1 id="overview-heading">把每一次抽奖，交给计划<span>.</span></h1>
              <p>青蛙幸运大转盘 · 本地账本与站点快照，随时掌握每一笔蝌蚪。</p>
            </div>
            <button
              class="button button-secondary"
              type="button"
              :disabled="loading"
              @click="refresh(siteRecordsPage, siteRecordsLimit)"
            >
              <Icon name="refresh" /><span>{{ loading ? '正在读取…' : '刷新数据' }}</span>
            </button>
          </div>
          <div class="hero-grid">
            <article class="panel hero-panel">
              <div class="hero-copy">
                <span class="status-label"
                  ><span class="status-dot" :class="`state-${snapshot.state}`" /><span>{{
                    stateLabel
                  }}</span
                  ><i />{{ snapshot.pending ? '有待处理任务' : '状态来自插件工作台' }}</span
                >
                <h2>
                  今天也要<br /><strong>好运连连<span>。</span></strong>
                </h2>
                <p>按计划管理每一轮好运。<br />打开页面只读取状态，抽奖由你决定。</p>
                <div class="hero-actions">
                  <button
                    class="button"
                    :class="actionIsStop ? 'button-danger' : 'button-primary'"
                    type="button"
                    :disabled="
                      actionPending ||
                      loading ||
                      snapshot.state === 'stopping' ||
                      (!actionIsStop && Boolean(snapshot.outcome_unknown))
                    "
                    @click="handleAction"
                  >
                    <Icon :name="actionIsStop ? 'stop' : 'play'" /><span>{{
                      actionPending ? '请求处理中…' : actionLabel
                    }}</span>
                  </button>
                  <span class="hero-schedule"
                    ><Icon name="clock" />下次执行
                    <strong>{{ displayDate(snapshot.next_run) }}</strong></span
                  >
                </div>
              </div>
              <div class="hero-art" aria-hidden="true">
                <div class="orbit-ring orbit-ring-one" />
                <div class="orbit-ring orbit-ring-two" />
                <div class="orbit-dot dot-one" />
                <div class="orbit-dot dot-two" />
                <div class="qingwa-orb">
                  <QingWaMark :size="118" />
                </div>
                <div class="art-label">
                  AUTOMATION<br /><b>{{ snapshot.state.toUpperCase() }}</b>
                </div>
              </div>
            </article>
            <article class="panel site-card">
              <div class="card-topline">
                <span class="section-kicker">PLUGIN STATUS</span><Icon name="globe" />
              </div>
              <div class="site-identity">
                <QingWaMark class="site-logo" :size="42" />
                <div>
                  <h2>青蛙</h2>
                  <span>{{ props.pluginId || '当前实例' }}</span>
                </div>
                <span class="site-verified"><Icon name="check" /></span>
              </div>
              <div class="site-rule" />
              <div class="site-details">
                <div>
                  <span>任务状态</span><strong>{{ stateLabel }}</strong>
                </div>
                <div>
                  <span>待处理</span><strong>{{ snapshot.pending ? '是' : '否' }}</strong>
                </div>
                <div>
                  <span>最近快照</span
                  ><strong>{{ lastUpdated ? displayDate(lastUpdated) : '尚未读取' }}</strong>
                </div>
              </div>
              <button class="text-link" type="button" @click="switchView('settings')">
                查看任务配置<Icon name="sparkle" />
              </button>
            </article>
          </div>
          <div class="stats-grid" aria-label="插件当前指标">
            <article class="panel stat-card">
              <div class="stat-top">
                <span>当前蝌蚪</span><span class="stat-icon primary"><Icon name="coin" /></span>
              </div>
              <div class="stat-value">
                <span>{{ formatNumber(snapshot.balance.value) }}</span
                ><span class="stat-unit">蝌蚪</span>
              </div>
              <div class="stat-footer">
                <span>余额时间</span><strong>{{ displayDate(snapshot.balance.time) }}</strong>
              </div>
            </article>
            <article class="panel stat-card">
              <div class="stat-top">
                <span>今日抽奖次数</span><span class="stat-icon info"><Icon name="sparkle" /></span>
              </div>
              <div class="stat-value">
                <span>{{ formatNumber(snapshot.today.count) }}</span
                ><span class="stat-unit">次</span>
              </div>
              <div class="stat-footer">
                <span>今日轮次</span><strong>{{ formatNumber(snapshot.today.rounds) }}</strong>
              </div>
            </article>
            <article class="panel stat-card">
              <div class="stat-top">
                <span>今日净收益</span><span class="stat-icon success"><Icon name="check" /></span>
              </div>
              <div class="stat-value" :class="pnlClass(snapshot.today.pnl)">
                <span>{{ formatSigned(snapshot.today.pnl) }}</span
                ><span class="stat-unit">蝌蚪</span>
              </div>
              <div class="stat-footer">
                <span>消耗 {{ formatNumber(snapshot.today.cost) }}</span
                ><span>获得 {{ formatNumber(snapshot.today.earned) }}</span>
              </div>
            </article>
            <article class="panel stat-card">
              <div class="stat-top">
                <span>累计盈亏</span><span class="stat-icon warning"><Icon name="chart" /></span>
              </div>
              <div class="stat-value" :class="pnlClass(snapshot.total.pnl)">
                <span>{{ formatSigned(snapshot.total.pnl) }}</span
                ><span class="stat-unit">蝌蚪</span>
              </div>
              <div class="stat-footer">
                <span
                  >累计 {{ formatNumber(snapshot.total.rounds) }} 轮 ·
                  {{ formatNumber(snapshot.total.count) }} 次</span
                >
              </div>
            </article>
          </div>
          <div class="section-heading section-heading-spaced">
            <div>
              <span class="section-kicker">PRIZE OVERVIEW</span>
              <h2>奖品总览</h2>
              <p>奖品按实际命中汇总；VIP 与徽章转换仅在响应确认后计入蝌蚪收益。</p>
            </div>
            <button class="text-link" type="button" @click="switchView('statistics')">
              查看完整统计<Icon name="sparkle" />
            </button>
          </div>
          <div v-if="snapshot.prizes.length" class="prize-grid">
            <article
              v-for="prize in snapshot.prizes"
              :key="`${prize.name}-${prize.type}`"
              class="panel prize-card"
            >
              <span class="prize-icon purple">✦</span>
              <div>
                <span>{{ prize.name }}</span
                ><strong
                  >{{ formatNumber(prize.count) }}
                  <small
                    >次 · {{ formatNumber(prize.total) }} {{ prizeUnit(prize.type) }}</small
                  ></strong
                >
              </div>
            </article>
          </div>
          <div v-else class="empty-state panel">目前没有可展示的奖品汇总。</div>
          <div class="lower-grid">
            <article class="panel activity-card">
              <div class="section-heading">
                <div>
                  <span class="section-kicker">RECENT ACTIVITY</span>
                  <h2>最近记录</h2>
                  <p>显示接口返回的最新安全轮次。</p>
                </div>
                <button class="text-link" type="button" @click="switchView('records')">
                  全部记录<Icon name="sparkle" />
                </button>
              </div>
              <div v-if="snapshot.records.length" class="activity-list">
                <div
                  v-for="record in snapshot.records.slice(0, 3)"
                  :key="`${record.number ?? ''}-${record.time ?? ''}`"
                  class="activity-item"
                >
                  <span class="activity-icon success"><Icon name="check" /></span>
                  <div>
                    <strong>{{ record.stop_reason || '本轮完成' }}</strong
                    ><span
                      >{{ formatRecordTime(record.time) }} ·
                      {{ formatNumber(record.count) }} 抽</span
                    >
                  </div>
                  <b :class="pnlClass(record.pnl)"
                    >{{ formatSigned(record.pnl) }}<small> 蝌蚪</small></b
                  >
                </div>
              </div>
              <div v-else class="empty-state">暂无轮次记录。</div>
            </article>
            <article class="panel schedule-card">
              <div class="section-heading">
                <div>
                  <span class="section-kicker">TASK SCHEDULE</span>
                  <h2>任务安排</h2>
                  <p>只展示后端报告的计划信息。</p>
                </div>
                <span class="round-icon"><Icon name="clock" /></span>
              </div>
              <div class="schedule-line">
                <span class="timeline-point completed"><Icon name="check" /></span>
                <div>
                  <strong>数据覆盖</strong
                  ><span
                    >{{ formatScopeDay(snapshot.scope.from) }} 至
                    {{ formatScopeDay(snapshot.scope.to) }}</span
                  >
                </div>
                <span class="badge badge-muted">{{ snapshot.scope.rounds }} 轮</span>
              </div>
              <div class="schedule-line">
                <span class="timeline-point upcoming" />
                <div>
                  <strong>下一次自动抽奖</strong><span>{{ displayDate(snapshot.next_run) }}</span>
                </div>
                <span class="badge badge-primary">{{
                  snapshot.next_run ? '待执行' : '未安排'
                }}</span>
              </div>
              <div class="schedule-footnote">
                <Icon name="info" />未计划任务不会在页面打开时自动运行。
              </div>
            </article>
          </div>
        </section>

        <section
          v-else-if="view === 'statistics'"
          class="view-panel"
          role="tabpanel"
          aria-labelledby="statistics-heading"
        >
          <div class="page-heading">
            <div>
              <div class="eyebrow">STATS &amp; INSIGHTS</div>
              <h1 id="statistics-heading">每一笔盈亏，都有迹可循<span>.</span></h1>
              <p>收益来自插件已确认的响应，不以 VIP 或徽章理论转换价值估算。</p>
            </div>
            <button
              class="button button-secondary"
              type="button"
              :disabled="loading"
              @click="refresh(siteRecordsPage, siteRecordsLimit)"
            >
              <Icon name="refresh" />刷新数据
            </button>
          </div>
          <div class="statistics-layout">
            <article class="panel chart-card">
              <div class="section-heading">
                <div>
                  <span class="section-kicker">RECENT DAYS</span>
                  <h2>每日净收益</h2>
                  <p>实际 daily 数据 · 最近 {{ dailyBars.length }} 个有记录日期</p>
                </div>
                <span
                  class="badge"
                  :class="
                    chartTotal === 0
                      ? 'badge-muted'
                      : chartTotal < 0
                        ? 'badge-error'
                        : 'badge-success'
                  "
                  >{{ formatSigned(chartTotal) }} 蝌蚪</span
                >
              </div>
              <div class="chart-total" :class="pnlClass(chartTotal)">
                {{ formatSigned(chartTotal) }}
                <span>蝌蚪</span>
              </div>
              <div v-if="dailyBars.length" class="bar-chart" role="img" aria-label="每日净收益趋势">
                <div class="chart-gridlines"><span>高</span><span>0</span></div>
                <div class="bars">
                  <div v-for="entry in dailyBars" :key="entry.date" class="bar-group">
                    <b :class="pnlClass(entry.pnl)">{{ formatSigned(entry.pnl) }}</b
                    ><i
                      :class="`bar-${pnlClass(entry.pnl)}`"
                      :style="{ height: `${entry.height}%` }"
                    /><small>{{ entry.date }}</small>
                  </div>
                </div>
              </div>
              <div v-else class="empty-state">暂无每日统计数据。</div>
            </article>
            <article class="panel summary-card">
              <span class="section-kicker">TODAY &amp; RETAINED</span>
              <h2>统计摘要</h2>
              <div class="summary-number" :class="pnlClass(snapshot.today.pnl)">
                {{ formatSigned(snapshot.today.pnl)
                }}<span>今日净收益 · {{ formatNumber(snapshot.today.rounds) }} 轮</span>
              </div>
              <div class="summary-row">
                <span>今日抽奖 / 命中</span
                ><strong
                  >{{ formatNumber(snapshot.today.count) }} /
                  {{ formatNumber(snapshot.today.wins) }}</strong
                >
              </div>
              <div class="summary-row">
                <span>保留轮次</span><strong>{{ formatNumber(snapshot.retained.rounds) }}</strong>
              </div>
              <div class="summary-row">
                <span>保留轮次消耗 / 收益</span
                ><strong
                  >{{ formatNumber(snapshot.retained.cost) }} /
                  {{ formatNumber(snapshot.retained.earned) }}</strong
                >
              </div>
              <p class="quiet-note">
                保留范围 {{ formatScopeDay(snapshot.scope.from) }} 至
                {{ formatScopeDay(snapshot.scope.to) }}。
              </p>
            </article>
          </div>
          <article class="panel breakdown-panel">
            <div class="section-heading">
              <div>
                <span class="section-kicker">WINNING BREAKDOWN</span>
                <h2>奖品命中分布</h2>
                <p>按后端当前快照中的奖品明细列出，不使用预设比例。</p>
              </div>
              <span class="badge badge-primary"
                >{{ formatNumber(snapshot.retained.wins) }} 次命中</span
              >
            </div>
            <div v-if="snapshot.prizes.length" class="prize-breakdown">
              <div
                v-for="prize in snapshot.prizes"
                :key="`${prize.name}-${prize.type}`"
                class="prize-row"
              >
                <span class="prize-icon purple">✦</span
                ><span
                  >{{ prize.name }} <small>{{ prize.type || '奖品' }}</small></span
                ><b>{{ formatNumber(prize.count) }} 次</b
                ><strong>{{ formatNumber(prize.total) }} {{ prizeUnit(prize.type) }}</strong>
              </div>
            </div>
            <div v-else class="empty-state">暂无奖品明细。</div>
          </article>
        </section>

        <section
          v-else-if="view === 'records'"
          class="view-panel"
          role="tabpanel"
          aria-labelledby="records-heading"
        >
          <div class="page-heading">
            <div>
              <div class="eyebrow">RUN HISTORY</div>
              <h1 id="records-heading">每一轮结果，都留在这里<span>.</span></h1>
              <p>本地抽奖账本与站点中奖记录分别保留，最新本地轮次优先。</p>
            </div>
            <span class="badge badge-primary"
              >{{ snapshot.records.length }} / {{ snapshot.scope.limit }} 轮</span
            >
          </div>
          <article class="panel records-card">
            <div class="records-toolbar">
              <div>
                <span class="section-kicker">RECENT RUNS</span>
                <h2>本地抽奖明细</h2>
                <span class="record-count"
                  >显示 {{ filteredRecords.length }} 条，共 {{ snapshot.records.length }} 条</span
                >
              </div>
              <div class="record-controls">
                <label class="search-field"
                  ><Icon name="search" /><input
                    v-model="search"
                    type="search"
                    aria-label="搜索运行记录"
                    placeholder="搜索时间、状态或停止原因" /></label
                ><select v-model="recordFilter" aria-label="按盈亏/停止状态筛选">
                  <option value="all">全部记录</option>
                  <option value="profit">非负盈亏</option>
                  <option value="loss">负盈亏</option>
                  <option value="stopped">有停止原因</option>
                </select>
              </div>
            </div>
            <div class="table-scroll">
              <table>
                <thead>
                  <tr>
                    <th>运行时间</th>
                    <th>抽奖次数</th>
                    <th>消耗</th>
                    <th>获得</th>
                    <th>盈亏</th>
                    <th>余额</th>
                    <th>结束原因</th>
                  </tr>
                </thead>
                <tbody>
                  <tr
                    v-for="record in filteredRecords"
                    :key="`${record.number ?? ''}-${record.time ?? ''}`"
                  >
                    <td>{{ formatRecordTime(record.time) }}</td>
                    <td>{{ formatNumber(record.count) }}</td>
                    <td>{{ formatNumber(record.cost) }} 蝌蚪</td>
                    <td :class="pnlClass(record.earned)">{{ formatNumber(record.earned) }} 蝌蚪</td>
                    <td :class="pnlClass(record.pnl)">{{ formatSigned(record.pnl) }} 蝌蚪</td>
                    <td>{{ formatNumber(record.balance) }}</td>
                    <td>
                      <span class="badge" :class="statusClass(record)">{{
                        statusFor(record)
                      }}</span>
                    </td>
                  </tr>
                </tbody>
              </table>
              <div v-if="filteredRecords.length === 0" class="empty-records">
                没有匹配的记录，试试其他关键词或筛选条件。
              </div>
            </div>
            <div class="table-footer">
              <Icon name="info" />覆盖 {{ formatScopeDay(snapshot.scope.from) }} 至
              {{ formatScopeDay(snapshot.scope.to) }}；接口最多返回 {{ snapshot.scope.limit }} 轮。
            </div>
            <section class="site-records-block" aria-label="青蛙 站点中奖记录">
              <div class="section-heading">
                <div>
                  <span class="section-kicker">SITE HISTORY</span>
                  <h2>站点中奖记录</h2>
                  <p>从 www.qingwapt.com 只读同步；站点接口异常不会清空本地账本。</p>
                </div>
                <button
                  class="button button-secondary"
                  type="button"
                  :disabled="actionPending || loading"
                  @click="refresh(siteRecordsPage, siteRecordsLimit)"
                >
                  <Icon name="refresh" />刷新站点记录
                </button>
              </div>
              <p v-if="snapshot.site_records.error" class="site-record-error" role="alert">
                站点记录暂不可用：{{
                  snapshot.site_records.error
                }}。本地抽奖账本仍保留；如有已同步的记录，将继续展示上次结果。
              </p>
              <div v-if="snapshot.site_records.records.length" class="table-scroll">
                <table>
                  <thead>
                    <tr>
                      <th>中奖时间</th>
                      <th>开奖结果</th>
                      <th>消耗蝌蚪</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr
                      v-for="(record, index) in snapshot.site_records.records"
                      :key="`${record.created_at ?? ''}-${index}`"
                    >
                      <td>{{ record.created_at || '—' }}</td>
                      <td>{{ record.result || '—' }}</td>
                      <td>{{ formatNumber(record.cost_bonus) }} 蝌蚪</td>
                    </tr>
                  </tbody>
                </table>
              </div>
              <div v-else-if="!snapshot.site_records.error" class="empty-records">
                还没有站点历史记录。点击“刷新站点记录”同步只读账号与历史数据。
              </div>
              <div
                v-if="snapshot.site_records.records.length || snapshot.site_records.total"
                class="site-record-pagination"
              >
                <label
                  >每页
                  <select
                    :value="siteRecordsLimit"
                    aria-label="站点记录每页条数"
                    @change="changeSiteRecordsLimit"
                  >
                    <option :value="10">10</option>
                    <option :value="25">25</option>
                    <option :value="50">50</option>
                    <option :value="100">100</option>
                  </select>
                </label>
                <span
                  >第 {{ snapshot.site_records.page }} /
                  {{
                    Math.max(
                      1,
                      Math.ceil(snapshot.site_records.total / snapshot.site_records.limit),
                    )
                  }}
                  页</span
                >
                <button
                  class="button button-secondary"
                  type="button"
                  :disabled="snapshot.site_records.page <= 1 || actionPending"
                  @click="changeSiteRecordsPage(snapshot.site_records.page - 1)"
                >
                  上一页
                </button>
                <button
                  class="button button-secondary"
                  type="button"
                  :disabled="
                    snapshot.site_records.page * snapshot.site_records.limit >=
                      snapshot.site_records.total || actionPending
                  "
                  @click="changeSiteRecordsPage(snapshot.site_records.page + 1)"
                >
                  下一页
                </button>
              </div>
              <div class="table-footer">
                <Icon name="info" />{{
                  snapshot.site_records.refreshed_at
                    ? `上次同步 ${snapshot.site_records.refreshed_at}`
                    : '尚未同步站点历史'
                }}
              </div>
            </section>
          </article>
        </section>

        <section v-else class="view-panel" role="tabpanel" aria-labelledby="settings-heading">
          <div class="page-heading">
            <div>
              <div class="eyebrow">AUTOMATION SETTINGS</div>
              <h1 id="settings-heading">把抽奖策略，安排妥当<span>.</span></h1>
              <p>保存会写入当前实例的完整配置并触发插件重新初始化。</p>
            </div>
            <span class="badge badge-primary">15 项可见配置</span>
          </div>
          <SettingsEditor
            :initial-config="config"
            :rules="snapshot.rules"
            :cost-per-draw="snapshot.cost_per_draw"
            mode="standalone"
            :loading="configLoading"
            :saving="configSaving"
            :feedback="configFeedback"
            :error="configError"
            @save="saveConfig"
            @reload="loadConfig"
          />
        </section>

        <footer class="page-footer">
          <span>青蛙 <i>·</i> AUTOMATION CONTROL</span
          ><span
            ><span class="status-dot" />{{
              lastUpdated
                ? `工作台快照 · ${displayDate(lastUpdated)}`
                : loading
                  ? '正在读取工作台…'
                  : '等待工作台快照'
            }}</span
          >
        </footer>
      </main>
      <div class="preview-notice">
        <Icon name="info" /><span>QingWaWheel 3.0.0 <i>/</i> 仅记录已确认结果</span
        ><strong>www.qingwapt.com</strong>
      </div>
    </div>
  </div>
</template>
