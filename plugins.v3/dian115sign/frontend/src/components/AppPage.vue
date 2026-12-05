<script setup lang="ts">
import {
  computed,
  getCurrentInstance,
  nextTick,
  onBeforeUnmount,
  onMounted,
  ref,
  watch,
} from 'vue';
import Icon from './Icon.vue';
import SettingsEditor from './SettingsEditor.vue';
import ConfirmAction from './ConfirmAction.vue';
import {
  cloneConfig,
  configFromResponse,
  DEFAULT_CONFIG,
  EMPTY_TEXT,
  errorMessage,
  pluginPath,
  readFullConfig,
  requestHost,
  workbenchFromResponse,
} from '../api';
import type {
  FederationProps,
  PluginConfig,
  RecordStatus,
  SiteSnapshot,
  Workbench,
} from '../types';
import { useHostEnvironment } from '../hostEnv';
import '../styles.css';

const props = withDefaults(
  defineProps<FederationProps & { followUpIntervalMs?: number; configMode?: 'host' | 'page' }>(),
  {
    api: () => ({}),
    pluginId: '',
    sourcePluginId: '',
    initialConfig: () => ({}),
    followUpIntervalMs: 8000,
    configMode: 'page',
  },
);
const emit = defineEmits<{ close: []; save: [config: PluginConfig]; cancel: [] }>();
const instance = getCurrentInstance();
const rootEl = ref<HTMLElement>();
// 宿主在插件弹窗里以 onClose 传入关闭能力，侧栏全页与 App 壳不传。
const canClose = computed(() => typeof instance?.vnode.props?.onClose === 'function');

/* 签到插件只有两类任务：看状态、改配置。两页用 v-show 保留，切换不丢未保存的修改。 */
const views = ['signin', 'settings'] as const;
type View = (typeof views)[number];
const viewLabels: Record<View, string> = { signin: '状态', settings: '设置' };
const viewIcons: Record<View, string> = { signin: 'check', settings: 'settings' };
const view = ref<View>('signin');
// App 客户端自带主题，插件默认跟随；用户手动切换后以本次选择为准。
const { host } = useHostEnvironment();
const themeOverride = ref<'light' | 'dark' | null>(null);
const theme = computed<'light' | 'dark'>({
  get: () => themeOverride.value ?? host.value.theme ?? 'dark',
  set: (value) => {
    themeOverride.value = value;
  },
});
// 只有 App 本地联邦壳才套满幅布局；兼容网页容器按网页布局走。
const hostAttributes = computed(() => ({
  'data-host': host.value.isShell ? 'app' : 'web',
  'data-platform': host.value.platform,
}));
const RECORD_PAGE_SIZE = 10;
// 一次性任务在保存后约 3 秒由后端触发，安排几次只读刷新把结果带回来。
const FOLLOW_UP_REFRESHES = 3;
// 仍有任务在执行时继续读取的上限，避免无限轮询。
const FOLLOW_UP_RUNNING_LIMIT = 12;

const config = ref<PluginConfig>(cloneConfig(props.initialConfig));
let loadedConfig = cloneConfig(props.initialConfig);
const configLoaded = ref(false);
const configLoading = ref(false);
const configSaving = ref(false);
const configFeedback = ref('');
const configError = ref('');
const workbench = ref<Workbench>({ enabled: false, updated_at: '', forums: [], records: [] });
const workbenchLoading = ref(false);
const workbenchLoaded = ref(false);
const workbenchError = ref('');
const notice = ref('');
const recordForum = ref('all');
const recordStatusFilter = ref('all');
const visibleRecords = ref(RECORD_PAGE_SIZE);
const expandedForum = ref('');
const pendingSite = ref(false);
const confirm = ref<{ title: string; message: string; config: PluginConfig } | null>(null);
let alive = true;
let followUpTimer: ReturnType<typeof setTimeout> | undefined;
let workbenchController: AbortController | undefined;
const controllers = new Set<AbortController>();

const numberFormat = new Intl.NumberFormat('zh-CN');
const sites = computed(() => workbench.value.forums);
const site = computed<SiteSnapshot | undefined>(() => sites.value[0]);
const readyCount = computed(() => sites.value.filter((item) => item.ready).length);
const signedToday = computed(() => sites.value.filter((item) => item.today === '已签到').length);
const retry = computed(() => workbench.value.retry);
const filteredRecords = computed(() =>
  workbench.value.records.filter(
    (record) =>
      (recordForum.value === 'all' || record.forum === recordForum.value) &&
      (recordStatusFilter.value === 'all' || record.status === recordStatusFilter.value),
  ),
);
const shownRecords = computed(() => filteredRecords.value.slice(0, visibleRecords.value));
watch([recordForum, recordStatusFilter], () => {
  visibleRecords.value = RECORD_PAGE_SIZE;
});

function display(value: unknown): string {
  if (value === null || value === undefined || value === '') return EMPTY_TEXT;
  if (typeof value === 'number') return numberFormat.format(value);
  return String(value);
}
/** 从未运行过时只有标签没有数据，整卡「—」不如一句提示；数值 0 算有数据。 */
function hasOverview(item: SiteSnapshot): boolean {
  return item.overview.some((row) => row.value !== '' && row.value !== EMPTY_TEXT);
}
function displayDate(value: string): string {
  if (!value) return '尚未更新';
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? value : parsed.toLocaleString('zh-CN');
}
/** 奖励文本带符号；正数绿色、负数红色、零与缺失保持中性。 */
function amountClass(value: string): string {
  if (!value) return '';
  const number = Number(value);
  if (!Number.isFinite(number) || number === 0) return '';
  return number > 0 ? 'amount-positive' : 'amount-negative';
}
function recordStatus(status: RecordStatus): string {
  return ({ success: '签到成功', already: '已签到', failed: '签到失败' } as Record<string, string>)[
    status
  ];
}
function statusTone(tone: string, status: string): string {
  if (tone) return `tone-${tone}`;
  return /失败|错误/.test(status)
    ? 'tone-error'
    : /成功|已签到|完成/.test(status)
      ? 'tone-success'
      : 'tone-muted';
}
function toggleRecent(): void {
  expandedForum.value = expandedForum.value ? '' : (site.value?.key ?? '');
}
// 宿主弹窗的滚动容器不是 window，向上找到真正可滚动的祖先再回到顶部。
function scrollPageTop(): void {
  let node: HTMLElement | null = rootEl.value ?? null;
  while (node) {
    if (
      /(auto|scroll)/.test(getComputedStyle(node).overflowY) &&
      node.scrollHeight > node.clientHeight
    ) {
      node.scrollTo({ top: 0 });
      return;
    }
    node = node.parentElement;
  }
  window.scrollTo({ top: 0 });
}
function switchView(next: View): void {
  if (view.value === next) return;
  view.value = next;
  scrollPageTop();
}
async function scrollSettingsSite(): Promise<void> {
  const section = rootEl.value?.querySelector('.settings-card.forum-dian');
  if (!section) return;
  pendingSite.value = false;
  section.scrollIntoView({ block: 'start' });
}
async function openSettings(siteKey = ''): Promise<void> {
  view.value = 'settings';
  scrollPageTop();
  if (!siteKey) return;
  pendingSite.value = true;
  await nextTick();
  await scrollSettingsSite();
}

function controller(): AbortController {
  const value = new AbortController();
  controllers.add(value);
  return value;
}

async function readConfigSources(): Promise<{ defaults: PluginConfig; stored: PluginConfig }> {
  pluginPath(props.pluginId);
  const [formResponse, configResponse] = await Promise.all([
    requestHost(props.api, 'get', `plugin/form/${encodeURIComponent(props.pluginId)}`),
    requestHost(props.api, 'get', pluginPath(props.pluginId)),
  ]);
  return {
    defaults: configFromResponse(formResponse),
    stored: configFromResponse(configResponse),
  };
}
async function loadConfig(): Promise<void> {
  if (configLoading.value || configSaving.value) return;
  configLoading.value = true;
  configError.value = '';
  try {
    const { defaults, stored } = await readConfigSources();
    if (!alive) return;
    config.value = {
      ...cloneConfig(props.initialConfig),
      ...DEFAULT_CONFIG,
      ...defaults,
      ...stored,
    };
    loadedConfig = cloneConfig(config.value);
    configLoaded.value = true;
    configFeedback.value = '已从宿主读取默认值与当前配置。';
    if (pendingSite.value) {
      await nextTick();
      await scrollSettingsSite();
    }
  } catch (error) {
    if (!alive) return;
    configError.value = errorMessage(error);
    configLoaded.value = false;
  } finally {
    if (alive) configLoading.value = false;
  }
}
async function refreshWorkbench(silent = false): Promise<void> {
  if (!props.api?.get) {
    workbenchError.value = '宿主未提供 GET API，无法读取签到状态。';
    return;
  }
  workbenchController?.abort();
  const current = controller();
  workbenchController = current;
  if (!silent) workbenchLoading.value = true;
  workbenchError.value = '';
  try {
    const next = workbenchFromResponse(
      await requestHost(
        props.api,
        'get',
        pluginPath(props.pluginId, '/workbench'),
        undefined,
        current.signal,
      ),
    );
    if (!alive || current.signal.aborted) return;
    workbench.value = next;
    workbenchLoaded.value = true;
  } catch (error) {
    if (alive && !current.signal.aborted) workbenchError.value = errorMessage(error);
  } finally {
    controllers.delete(current);
    if (workbenchController === current) {
      workbenchController = undefined;
      if (alive) workbenchLoading.value = false;
    }
  }
}
async function refreshNow(): Promise<void> {
  notice.value = '';
  await refreshWorkbench();
}
function scheduleFollowUp(): void {
  clearTimeout(followUpTimer);
  let planned = FOLLOW_UP_REFRESHES;
  let extra = FOLLOW_UP_RUNNING_LIMIT;
  const tick = async () => {
    if (!alive) return;
    planned -= 1;
    await refreshWorkbench(true);
    if (!alive) return;
    const running = sites.value.some((item) => item.running);
    if (planned > 0 || (running && extra > 0)) {
      extra -= 1;
      followUpTimer = setTimeout(() => void tick(), props.followUpIntervalMs);
    } else {
      notice.value = '';
    }
  };
  followUpTimer = setTimeout(() => void tick(), props.followUpIntervalMs);
}

async function saveConfig(next: PluginConfig): Promise<void> {
  if (configSaving.value || !configLoaded.value) return;
  if (!props.api?.put && props.configMode !== 'host') {
    configError.value = '宿主未提供 PUT API，无法保存配置。';
    return;
  }
  const runNow = next.onlyonce === true;
  const current = controller();
  configSaving.value = true;
  configError.value = '';
  configFeedback.value = '正在保存完整配置…';
  let writeAttempted = false;
  try {
    // 只覆盖用户相对载入基线实际改动的字段，保留后台续期 Token 与未知字段。
    const latest = await readFullConfig(props.api, props.pluginId, current.signal);
    if (!alive || current.signal.aborted) return;
    const changes = Object.fromEntries(
      Object.entries(next).filter(
        ([key, value]) => JSON.stringify(value) !== JSON.stringify(loadedConfig[key]),
      ),
    );
    const payload = { ...latest, ...changes };
    if (props.configMode === 'host') {
      // 交给宿主后无法观察写入完成；锁定再次提交，待用户重新读取。
      config.value = { ...cloneConfig(payload), onlyonce: false };
      configLoaded.value = false;
      configFeedback.value =
        '保存请求已交给 MoviePilot；结果由宿主反馈。请先核对结果并重新读取后再提交。';
      emit('save', cloneConfig(payload));
      return;
    }
    writeAttempted = true;
    await requestHost(props.api, 'put', pluginPath(props.pluginId), payload, current.signal);
    const persisted = await readFullConfig(props.api, props.pluginId, current.signal);
    if (!alive || current.signal.aborted) return;
    config.value = persisted;
    loadedConfig = cloneConfig(persisted);
    configFeedback.value = '配置已保存并重新读取；一次性开关以宿主复位结果为准。';
    emit('save', cloneConfig(persisted));
    // 总开关、凭证状态与周期可能已变化，保存后静默更新一次状态页。
    void refreshWorkbench(true);
    if (runNow) {
      notice.value = '已提交「立即签到一次」，结果会自动更新。';
      view.value = 'signin';
      scheduleFollowUp();
    }
  } catch (error) {
    if (alive && !current.signal.aborted) {
      configError.value = errorMessage(error);
      const uncertain = writeAttempted && next.onlyonce;
      configFeedback.value = uncertain
        ? '写入或一次性任务结果待核对；已复位本页立即运行开关并暂停提交。请先刷新本地记录，再重新读取配置，勿重复执行。'
        : '保存失败；修改仍保留在表单中，不会自动重试。';
      if (uncertain) {
        config.value = { ...cloneConfig(next), onlyonce: false };
        configLoaded.value = false;
      }
    }
  } finally {
    controllers.delete(current);
    if (alive) configSaving.value = false;
  }
}
function requestSave(next: PluginConfig): void {
  if (
    next.onlyonce ||
    (next.maximum_wheel && !config.value.maximum_wheel) ||
    (next.lucky_mode && !config.value.lucky_mode)
  ) {
    confirm.value = {
      config: cloneConfig(next),
      title: next.onlyonce ? '保存并立即运行一次？' : '确认签到策略',
      message: `${next.onlyonce ? '保存后会立即执行一次签到任务。' : '此设置会影响后续签到任务。'}${
        next.lucky_mode ? '运气签有 21% 概率扣分。' : ''
      }${
        next.maximum_wheel
          ? '定时任务及保存“立即运行一次”时，签到成功或今日已签到后会按剩余额度抽奖并消耗积分，至少保留 5 积分。请关闭独立转盘定时任务，避免双重执行。'
          : ''
      }`,
    };
    return;
  }
  void saveConfig(next);
}
function confirmSave(): void {
  const pending = confirm.value;
  confirm.value = null;
  if (pending) void saveConfig(pending.config);
}
function focusMain(): void {
  document.getElementById('dian115sign-main')?.focus();
}

onMounted(() => {
  void refreshWorkbench();
  void loadConfig();
});
onBeforeUnmount(() => {
  alive = false;
  clearTimeout(followUpTimer);
  for (const item of controllers) item.abort();
  controllers.clear();
});
</script>

<template>
  <div ref="rootEl" class="dian115sign-root" :data-theme="theme" v-bind="hostAttributes">
    <a class="skip-link" href="#dian115sign-main" @click.prevent="focusMain">跳到主要内容</a>
    <div class="app-shell">
      <header class="topbar">
        <a
          class="brand"
          href="#signin"
          aria-label="癫影签到工作台"
          @click.prevent="switchView('signin')"
        >
          <span class="brand-mark">
            <!-- 站点图标：几何取自 m.dian115.com 左上角的 brand-mark（胶片框 + 齿孔 + 衬线 M）。 -->
            <svg class="brand-mark-logo" viewBox="0 0 64 64" aria-hidden="true">
              <g transform="translate(1.75 1.75) scale(0.945)">
                <rect class="brand-mark-frame" x="4.5" y="4.5" width="55" height="55" rx="8" />
                <g class="brand-mark-glyph">
                  <rect x="9.4" y="13" width="3.2" height="4.4" rx=".8" />
                  <rect x="9.4" y="21.2" width="3.2" height="4.4" rx=".8" />
                  <rect x="9.4" y="29.4" width="3.2" height="4.4" rx=".8" />
                  <rect x="9.4" y="37.6" width="3.2" height="4.4" rx=".8" />
                  <rect x="9.4" y="45.8" width="3.2" height="4.4" rx=".8" />
                  <rect x="51.4" y="13" width="3.2" height="4.4" rx=".8" />
                  <rect x="51.4" y="21.2" width="3.2" height="4.4" rx=".8" />
                  <rect x="51.4" y="29.4" width="3.2" height="4.4" rx=".8" />
                  <rect x="51.4" y="37.6" width="3.2" height="4.4" rx=".8" />
                  <rect x="51.4" y="45.8" width="3.2" height="4.4" rx=".8" />
                  <path
                    transform="translate(17.51 21.34) scale(0.2108)"
                    d="M69.86 67.14L113.14-2.00L114.43-2.00L127.00 89.57L127.14 89.57Q127.86 93.86 130.79 96.21Q133.71 98.57 137.57 98.57L137.57 98.57L139.86 98.57L139.86 100L93.00 100L93.00 98.71L95.29 98.71Q97.57 98.71 99.29 96.71L99.29 96.71Q100.86 95 100.86 92.71L100.86 92.71L95.29 46.00L69.71 87L68.29 89.43Q66.86 92 65.43 95.71Q64.00 99.43 64.00 103.14L64.00 103.14L62.71 103.14L25.71 46.71L20.43 91.86L20.43 91.86L20.43 92.57Q20.43 94.86 22.07 96.79Q23.71 98.71 26.00 98.71L26.00 98.71L28.29 98.71L28.29 100L-2.43 100L-2.43 98.57L-0.14 98.57Q3.71 98.57 6.71 96.14L6.71 96.14Q9.29 94.14 10.14 90.57L10.14 90.57L22.43 -2.00L23.71 -2.00L69.86 67.14Z"
                  />
                </g>
              </g>
            </svg>
          </span>
          <span class="brand-copy"
            ><strong>癫影签到</strong><small>每日签到 · 积分工作台</small></span
          >
        </a>
        <nav class="main-nav" aria-label="主要导航" role="tablist">
          <button
            v-for="item in views"
            :id="`tab-${item}`"
            :key="item"
            class="nav-item"
            :class="{ 'is-active': view === item }"
            type="button"
            role="tab"
            :aria-selected="view === item"
            :aria-controls="`panel-${item}`"
            @click="switchView(item)"
          >
            <Icon :name="viewIcons[item]" /><span>{{ viewLabels[item] }}</span>
          </button>
        </nav>
        <div class="topbar-actions">
          <span class="live-pill"><i />只读缓存</span>
          <button
            class="icon-button"
            type="button"
            :aria-label="theme === 'dark' ? '切换浅色主题' : '切换深色主题'"
            :aria-pressed="theme === 'dark'"
            @click="theme = theme === 'dark' ? 'light' : 'dark'"
          >
            <Icon :name="theme === 'dark' ? 'sun' : 'moon'" />
          </button>
          <button
            v-if="canClose"
            class="icon-button"
            type="button"
            aria-label="关闭"
            @click="emit('close')"
          >
            <Icon name="close" />
          </button>
        </div>
      </header>

      <main id="dian115sign-main" tabindex="-1">
        <div v-if="workbenchError" class="error-banner" role="alert">
          <Icon name="info" />签到状态读取失败：{{ workbenchError }}
          <button class="text-link" type="button" @click="refreshNow">重试</button>
        </div>

        <section
          v-show="view === 'signin'"
          id="panel-signin"
          class="view-panel"
          role="tabpanel"
          aria-labelledby="tab-signin"
        >
          <div class="page-heading">
            <div>
              <div class="eyebrow">DIAN YING · SIGN-IN STATUS</div>
              <h1>签到状态</h1>
              <div class="summary-line">
                <span v-if="workbench.enabled" class="summary-chip">
                  <i class="status-dot is-on" />定时签到已启用
                </span>
                <button
                  v-else
                  class="summary-chip is-warning"
                  type="button"
                  @click="openSettings()"
                >
                  定时签到未开启 · 去开启
                </button>
                <span class="summary-chip"
                  >今日已签到 <b>{{ signedToday }}</b> / {{ sites.length }}</span
                >
                <span class="summary-chip"
                  >账号就绪 <b>{{ readyCount }}</b> / {{ sites.length }}</span
                >
                <span class="summary-time">更新于 {{ displayDate(workbench.updated_at) }}</span>
              </div>
            </div>
            <button
              class="button button-secondary"
              type="button"
              :disabled="workbenchLoading"
              @click="refreshNow"
            >
              <Icon name="refresh" /><span>{{ workbenchLoading ? '正在读取…' : '刷新数据' }}</span>
            </button>
          </div>

          <div v-if="notice" class="notice-banner" role="status">
            <Icon name="info" /><span>{{ notice }}</span>
            <button class="text-link" type="button" @click="notice = ''">知道了</button>
          </div>

          <div v-if="workbenchLoading && !workbenchLoaded" class="empty-state panel">
            正在读取签到状态…
          </div>
          <div v-else-if="!site" class="empty-state panel">
            暂无站点数据。请先在设置中配置账号与凭证。
          </div>
          <div v-else class="forum-grid">
            <article :key="site.key" class="panel forum-card" :class="`forum-${site.key}`">
              <div class="forum-card-head">
                <span class="forum-icon">{{ site.icon || '◉' }}</span>
                <div class="forum-card-title">
                  <strong>{{ site.title }}</strong>
                  <small>{{ site.domain }}</small>
                </div>
                <span
                  class="badge"
                  :class="site.running ? 'badge-running' : statusTone(site.tone, site.status)"
                  >{{ site.running ? '执行中…' : site.status || '暂无状态' }}</span
                >
              </div>
              <dl v-if="hasOverview(site)" class="forum-rows">
                <template v-for="(item, index) in site.overview" :key="`${item.label}-${index}`">
                  <dt>{{ item.label }}</dt>
                  <dd>{{ display(item.value) }}</dd>
                </template>
              </dl>
              <p v-else class="forum-rows-empty">暂无缓存数据，签到后显示。</p>
              <div class="forum-card-foot">
                <span :class="{ 'state-warning': !site.ready }"
                  >{{ site.ready ? '账号就绪' : '未配置凭证'
                  }}<template v-if="site.cron"> · {{ site.cron }}</template></span
                >
                <span class="forum-card-actions">
                  <button
                    v-if="site.recent.rows.length"
                    class="text-link"
                    type="button"
                    :aria-expanded="expandedForum === site.key"
                    @click="toggleRecent"
                  >
                    {{ expandedForum === site.key ? '收起记录' : '近期记录' }}
                  </button>
                  <button
                    v-if="!site.ready"
                    class="text-link"
                    type="button"
                    @click="openSettings(site.key)"
                  >
                    去配置
                  </button>
                </span>
              </div>
            </article>
          </div>

          <article v-if="site && expandedForum === site.key" class="panel recent-panel">
            <div class="section-heading">
              <div>
                <span class="section-kicker">RECENT SITE DATA</span>
                <h2>{{ site.title }} · 近期站点记录</h2>
                <p>来自本地只读缓存，最多 10 条；更新于 {{ displayDate(site.updated_at) }}。</p>
              </div>
              <button class="text-link" type="button" @click="expandedForum = ''">收起</button>
            </div>
            <div class="table-scroll">
              <table>
                <thead>
                  <tr>
                    <th v-for="(header, index) in site.recent.headers" :key="`${header}-${index}`">
                      {{ header }}
                    </th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="(row, index) in site.recent.rows" :key="index">
                    <td v-for="(cell, cellIndex) in row" :key="cellIndex">
                      {{ cell || '—' }}
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </article>

          <section class="records-block">
            <div class="section-heading">
              <div>
                <span class="section-kicker">SIGN-IN HISTORY</span>
                <h2>签到记录</h2>
                <p>
                  {{ workbench.records.length ? `共 ${workbench.records.length} 条` : '暂无记录' }}
                </p>
              </div>
              <div class="records-filters">
                <select v-model="recordForum" class="record-filter" aria-label="按站点筛选">
                  <option value="all">全部站点</option>
                  <option v-for="item in sites" :key="item.key" :value="item.title">
                    {{ item.title }}
                  </option>
                </select>
                <select v-model="recordStatusFilter" class="record-filter" aria-label="按状态筛选">
                  <option value="all">全部状态</option>
                  <option value="success">签到成功</option>
                  <option value="already">已签到</option>
                  <option value="failed">签到失败</option>
                </select>
              </div>
            </div>
            <article class="panel records-card">
              <div v-if="shownRecords.length" class="table-scroll">
                <table>
                  <thead>
                    <tr>
                      <th>站点</th>
                      <th>状态</th>
                      <th>时间</th>
                      <th>说明</th>
                      <th>奖励</th>
                      <th>积分</th>
                      <th>连续</th>
                    </tr>
                  </thead>
                  <tbody>
                    <!-- 窄屏下由样式改成逐条排列；data-label 充当行内标签，is-empty 的格在窄屏隐藏。 -->
                    <tr v-for="(record, index) in shownRecords" :key="`${record.time}-${index}`">
                      <td>{{ record.forum || '—' }}</td>
                      <td>
                        <span class="badge" :class="statusTone('', record.status)">{{
                          recordStatus(record.status)
                        }}</span>
                      </td>
                      <td class="cell-time">{{ record.time || '—' }}</td>
                      <td :class="{ 'is-empty': !record.message }">{{ record.message || '—' }}</td>
                      <td
                        data-label="奖励"
                        :class="[{ 'is-empty': !record.reward }, amountClass(record.reward)]"
                      >
                        {{ record.reward || '—' }}
                      </td>
                      <td data-label="积分" :class="{ 'is-empty': !record.points }">
                        {{ record.points || '—' }}
                      </td>
                      <td data-label="连续" :class="{ 'is-empty': !record.streak }">
                        {{ record.streak || '—' }}
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>
              <div v-else class="empty-state">
                {{
                  workbench.records.length
                    ? '没有符合条件的记录，请调整筛选。'
                    : '暂无签到记录。定时任务执行后，或保存设置时勾选「立即签到一次」，记录会显示在这里。'
                }}
              </div>
              <div v-if="filteredRecords.length > shownRecords.length" class="records-more">
                <span>已显示 {{ shownRecords.length }} / {{ filteredRecords.length }} 条</span>
                <button
                  class="button button-secondary"
                  type="button"
                  @click="visibleRecords += RECORD_PAGE_SIZE"
                >
                  显示更多
                </button>
              </div>
            </article>
          </section>
        </section>

        <section
          v-show="view === 'settings'"
          id="panel-settings"
          class="view-panel"
          role="tabpanel"
          aria-labelledby="tab-settings"
        >
          <div class="page-heading">
            <div>
              <div class="eyebrow">AUTOMATION SETTINGS</div>
              <h1>任务设置</h1>
              <p>保存后立即生效；打开页面不会触发签到或刷新站点。</p>
            </div>
            <span class="badge" :class="configLoaded ? 'badge-success' : 'badge-warning'">{{
              configLoading ? '正在读取配置' : configLoaded ? '配置已载入' : '保存已锁定'
            }}</span>
          </div>
          <div v-if="!configLoaded" class="empty-state panel">
            {{
              configLoading
                ? '正在读取默认值与当前配置…'
                : `${configError || '配置尚未成功加载'}。为保护现有凭据，保存已禁用。`
            }}
            <button class="text-link" type="button" :disabled="configLoading" @click="loadConfig">
              重新读取配置
            </button>
          </div>
          <SettingsEditor
            v-else
            :initial-config="config"
            :can-save="configLoaded"
            :saving="configSaving"
            :feedback="configFeedback"
            :error="configError"
            :retry-state="retry"
            @save="requestSave"
            @reload="loadConfig"
            @cancel="emit('cancel')"
          />
        </section>

        <footer class="page-footer">
          <span>癫影签到 · 只读缓存，打开页面不会自动签到</span>
          <span
            ><i class="status-dot" :class="workbenchLoaded ? 'is-on' : 'is-off'" />{{
              workbenchLoaded
                ? `更新于 ${displayDate(workbench.updated_at)}`
                : workbenchLoading
                  ? '正在读取缓存…'
                  : '等待缓存数据'
            }}</span
          >
        </footer>
      </main>
    </div>
    <ConfirmAction
      v-if="confirm"
      :title="confirm.title"
      :message="confirm.message"
      confirm-label="确认保存"
      @confirm="confirmSave"
      @cancel="confirm = null"
    />
  </div>
</template>
