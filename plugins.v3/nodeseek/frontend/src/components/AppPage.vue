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
import {
  configFromResponse,
  DEFAULT_CONFIG,
  errorMessage,
  pluginPath,
  requestHost,
  workbenchFromResponse,
} from '../lib/api';
import type { Config, FederationProps, ForumSnapshot, Workbench } from '../types';
import { useHostEnvironment } from '../lib/hostEnv';
import '../styles.css';

const props = withDefaults(defineProps<FederationProps & { followUpIntervalMs?: number }>(), {
  api: () => ({}),
  pluginId: 'NodeSeek',
  sourcePluginId: '',
  initialConfig: () => ({}),
  followUpIntervalMs: 8000,
});
const emit = defineEmits<{ close: []; save: [config: Config]; cancel: [] }>();
const instance = getCurrentInstance();
const rootEl = ref<HTMLElement>();
// 宿主在插件弹窗里以 onClose 传入关闭能力，侧栏全页不传。
const canClose = computed(() => typeof instance?.vnode.props?.onClose === 'function');

/* 状态页承载全部只读信息，设置页承载全部写操作；两页用 v-show 保留，切换不丢未保存的修改。 */
const views = ['signin', 'settings'] as const;
type View = (typeof views)[number];
const viewLabels: Record<View, string> = { signin: '状态', settings: '设置' };
const viewIcons: Record<View, string> = { signin: 'check', settings: 'settings' };
const view = ref<View>('signin');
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
// 只有 App 本地联邦壳才套满幅布局；兼容网页容器没有壳留白，按网页布局走。
const hostAttributes = computed(() => ({
  'data-host': host.value.isShell ? 'app' : 'web',
  'data-platform': host.value.platform,
}));
const FORUM_DOMAINS: Record<string, string> = {
  nodeseek: 'nodeseek.com',
};
const FORUM_TONES = ['nodeseek'];
const RECORD_PAGE_SIZE = 10;
// 一次性任务在保存后约 3 秒由后端触发，这里安排几次只读刷新把结果带回来。
const FOLLOW_UP_REFRESHES = 3;
// 仍有站点在执行时继续读取的上限，避免无限轮询。
const FOLLOW_UP_RUNNING_LIMIT = 12;

// 只接受已知站点键，避免把接口字符串直接拼进 class 或选择器。
function forumClass(key: string): string {
  return FORUM_TONES.includes(key) ? `forum-${key}` : '';
}

const config = ref<Config>({ ...DEFAULT_CONFIG, ...props.initialConfig });
const configLoaded = ref(false);
const configLoading = ref(false);
const configSaving = ref(false);
const configFeedback = ref('');
const configError = ref('');
const workbench = ref<Workbench>({ enabled: false, updated_at: '', forums: [], records: [] });
const workbenchLoading = ref(false);
const workbenchLoaded = ref(false);
const workbenchError = ref('');
// 提交一次性任务后的提示，随自动刷新结束而消失。
const notice = ref('');
const recordStatusFilter = ref('all');
const visibleRecords = ref(RECORD_PAGE_SIZE);
const expandedForum = ref('');
const pendingForumKey = ref('');
let alive = true;
let followUpTimer: ReturnType<typeof setTimeout> | undefined;

const numberFormat = new Intl.NumberFormat('zh-CN');
const readyCount = computed(() => workbench.value.forums.filter((forum) => forum.ready).length);
const signedToday = computed(
  () => workbench.value.forums.filter((forum) => forum.today === '已签到').length,
);
const filteredRecords = computed(() =>
  workbench.value.records.filter(
    (record) => recordStatusFilter.value === 'all' || record.status === recordStatusFilter.value,
  ),
);
const shownRecords = computed(() => filteredRecords.value.slice(0, visibleRecords.value));
const expandedForumData = computed(() =>
  workbench.value.forums.find((forum) => forum.key === expandedForum.value),
);
watch(recordStatusFilter, () => {
  visibleRecords.value = RECORD_PAGE_SIZE;
});

// 后端与页面都用它表示没有数据。
const EMPTY_TEXT = '—';
function display(value: unknown): string {
  if (value === null || value === undefined || value === '') return EMPTY_TEXT;
  if (typeof value === 'number') return numberFormat.format(value);
  return String(value);
}
// 从未运行过的站点只有标签没有数据，整卡「—」不如一句提示；数值 0 算有数据。
function hasOverview(forum: ForumSnapshot): boolean {
  return forum.overview.some((item) => item.value !== '' && item.value !== EMPTY_TEXT);
}
function date(value: string): string {
  if (!value) return '尚未更新';
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? value : parsed.toLocaleString('zh-CN');
}
function recordStatus(status: string): string {
  return (
    ({ success: '签到成功', already: '已签到', failed: '签到失败' } as Record<string, string>)[
      status
    ] ||
    status ||
    '—'
  );
}
function statusTone(tone: string, status: string): string {
  if (tone) return `tone-${tone}`;
  if (status === 'failed') return 'tone-error';
  if (status === 'success' || status === 'already') return 'tone-success';
  return /失败|错误/.test(status)
    ? 'tone-error'
    : /成功|已签到|完成/.test(status)
      ? 'tone-success'
      : 'tone-muted';
}
function toggleRecent(key: string): void {
  expandedForum.value = expandedForum.value === key ? '' : key;
}
// 宿主弹窗的滚动容器不是 window，向上找到真正可滚动的祖先再回到顶部；
// App 壳里滚动容器就是根节点自己，第一轮即命中。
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
async function scrollSettingsForum(forumKey: string): Promise<void> {
  const name = forumClass(forumKey);
  const section = name ? rootEl.value?.querySelector(`.settings-card.${name}`) : null;
  // 设置尚未载入时保留待定位的站点，载入完成后再定位。
  if (!section) return;
  pendingForumKey.value = '';
  section.scrollIntoView({ block: 'start' });
}
async function openSettings(forumKey = ''): Promise<void> {
  view.value = 'settings';
  scrollPageTop();
  if (!forumKey) return;
  pendingForumKey.value = forumKey;
  await nextTick();
  await scrollSettingsForum(forumKey);
}

/** 表单接口只给默认值，配置接口给已保存的值；分开返回，避免默认值盖住刚保存的内容。 */
async function readConfigSources(): Promise<{ defaults: Config; stored: Config }> {
  const [formResponse, configResponse] = await Promise.all([
    requestHost(
      props.api,
      'get',
      `plugin/form/${encodeURIComponent(props.pluginId || 'NodeSeek')}`,
    ),
    requestHost(props.api, 'get', pluginPath(props.pluginId || 'NodeSeek')),
  ]);
  return {
    defaults: configFromResponse(formResponse),
    stored: configFromResponse(configResponse),
  };
}
/** 优先级：表单默认值 < 宿主传入或刚提交的内容 < 宿主实际保存的值。 */
function mergeConfig(defaults: Config, base: Config, stored: Config): Config {
  return { ...DEFAULT_CONFIG, ...defaults, ...base, ...stored };
}
async function loadConfig(): Promise<void> {
  if (!props.api?.get) {
    configError.value = '宿主未提供配置读取 API，保存已禁用。';
    configLoaded.value = false;
    return;
  }
  configLoading.value = true;
  configError.value = '';
  try {
    const { defaults, stored } = await readConfigSources();
    if (!alive) return;
    config.value = mergeConfig(defaults, props.initialConfig, stored);
    configLoaded.value = true;
    configFeedback.value = '已从宿主读取默认值与当前配置。';
    if (pendingForumKey.value) {
      const forumKey = pendingForumKey.value;
      await nextTick();
      await scrollSettingsForum(forumKey);
    }
  } catch (error) {
    if (!alive) return;
    configError.value = errorMessage(error);
    configLoaded.value = false;
  } finally {
    if (alive) configLoading.value = false;
  }
}
// silent 为 true 时用于后台自动刷新，不改动按钮的读取状态。
async function refreshWorkbench(silent = false): Promise<void> {
  if (!props.api?.get) {
    workbenchError.value = '宿主未提供 GET API，无法读取工作台缓存。';
    return;
  }
  if (!silent) workbenchLoading.value = true;
  workbenchError.value = '';
  try {
    const response = await requestHost(
      props.api,
      'get',
      `${pluginPath(props.pluginId || 'NodeSeek')}/workbench`,
    );
    const next = workbenchFromResponse(response);
    if (!alive) return;
    workbench.value = next;
    workbenchLoaded.value = true;
  } catch (error) {
    if (alive) workbenchError.value = errorMessage(error);
  } finally {
    if (alive) workbenchLoading.value = false;
  }
}
async function refreshNow(): Promise<void> {
  notice.value = '';
  await refreshWorkbench();
}
// 提交一次性任务后，按间隔读取几次缓存；仍有站点在执行时多读几次，直到用尽上限。
function scheduleFollowUp(): void {
  clearTimeout(followUpTimer);
  let planned = FOLLOW_UP_REFRESHES;
  let extra = FOLLOW_UP_RUNNING_LIMIT;
  const tick = async () => {
    if (!alive) return;
    planned -= 1;
    await refreshWorkbench(true);
    if (!alive) return;
    const running = workbench.value.forums.some((forum) => forum.running);
    if (planned > 0 || (running && extra > 0)) {
      extra -= 1;
      followUpTimer = setTimeout(() => void tick(), props.followUpIntervalMs);
    } else {
      notice.value = '';
    }
  };
  followUpTimer = setTimeout(() => void tick(), props.followUpIntervalMs);
}
async function saveConfig(next: Config): Promise<void> {
  if (!configLoaded.value || configSaving.value || !props.api?.put) {
    if (!props.api?.put) configError.value = '宿主未提供 PUT API，无法保存配置。';
    return;
  }
  const runNow = Boolean(next.onlyonce);
  configSaving.value = true;
  configError.value = '';
  configFeedback.value = '正在保存完整配置…';
  const payload = { ...config.value, ...next };
  try {
    const response = await requestHost(
      props.api,
      'put',
      pluginPath(props.pluginId || 'NodeSeek'),
      payload,
    );
    if (!alive) return;
    const message =
      typeof response === 'object' && response !== null && 'message' in response
        ? String((response as { message: unknown }).message)
        : '配置已保存。';
    try {
      const { defaults, stored } = await readConfigSources();
      if (!alive) return;
      config.value = {
        ...mergeConfig(defaults, payload, stored),
        onlyonce: false,
      };
      configFeedback.value = `${message} 已回读配置，一次性开关已复位。`;
    } catch (error) {
      config.value = { ...DEFAULT_CONFIG, ...payload, onlyonce: false };
      configFeedback.value = `${message} 回读失败；一次性开关已在本页复位。`;
      configError.value = errorMessage(error);
    }
    emit('save', { ...config.value });
    // 总开关、凭据状态和周期可能已变化，保存后静默更新一次状态页。
    void refreshWorkbench(true);
    if (runNow) {
      notice.value = '已提交「立即签到一次」，结果会自动更新。';
      view.value = 'signin';
      scheduleFollowUp();
    }
  } catch (error) {
    if (alive) {
      configError.value = errorMessage(error);
      configFeedback.value = '保存失败；修改仍保留在表单中，可修正后重试。';
    }
  } finally {
    if (alive) configSaving.value = false;
  }
}
function cancelSettings(): void {
  config.value = { ...DEFAULT_CONFIG, ...config.value, onlyonce: false };
  emit('cancel');
}
function close(): void {
  emit('close');
}

onMounted(() => {
  void refreshWorkbench();
  void loadConfig();
});
onBeforeUnmount(() => {
  alive = false;
  clearTimeout(followUpTimer);
});
</script>

<template>
  <div ref="rootEl" class="nodeseek-root" :data-theme="theme" v-bind="hostAttributes">
    <div class="app-shell">
      <header class="topbar">
        <a
          class="brand"
          href="#signin"
          aria-label="站点签到工作台"
          @click.prevent="switchView('signin')"
        >
          <span class="brand-mark"><span class="brand-disc">NS</span></span>
          <span class="brand-copy"><strong>NODESEEK</strong><small>自动签到工作台</small></span>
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
            <Icon :name="viewIcons[item]" :size="16" /><span>{{ viewLabels[item] }}</span>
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
            <Icon :name="theme === 'dark' ? 'sun' : 'moon'" :size="15" />
          </button>
          <button
            v-if="canClose"
            class="icon-button"
            type="button"
            aria-label="关闭"
            @click="close"
          >
            ×
          </button>
        </div>
      </header>

      <main>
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
              <div class="eyebrow">NODESEEK · STATUS</div>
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
                  >今日已签到 <b>{{ signedToday }}</b> / {{ workbench.forums.length }}</span
                >
                <span class="summary-chip"
                  >账号就绪 <b>{{ readyCount }}</b> / {{ workbench.forums.length }}</span
                >
                <span class="summary-time">更新于 {{ date(workbench.updated_at) }}</span>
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
          <div v-else-if="!workbench.forums.length" class="empty-state panel">
            暂无站点数据。请先在设置中配置站点与凭证。
          </div>
          <div v-else class="forum-grid">
            <article
              v-for="forum in workbench.forums"
              :key="forum.key"
              class="panel forum-card"
              :class="forumClass(forum.key)"
            >
              <div class="forum-card-head">
                <span class="forum-icon">{{ forum.icon || '◉' }}</span>
                <div class="forum-card-title">
                  <strong>{{ forum.title }}</strong>
                  <small>{{ FORUM_DOMAINS[forum.key] || forum.key }}</small>
                </div>
                <span
                  class="badge"
                  :class="forum.running ? 'badge-running' : statusTone(forum.tone, forum.status)"
                  >{{ forum.running ? '执行中…' : forum.status || '暂无状态' }}</span
                >
              </div>
              <dl v-if="hasOverview(forum)" class="forum-rows">
                <template v-for="(item, index) in forum.overview" :key="`${item.label}-${index}`">
                  <dt>{{ item.label }}</dt>
                  <dd>{{ display(item.value) }}</dd>
                </template>
              </dl>
              <p v-else class="forum-rows-empty">暂无缓存数据，签到或刷新站点信息后显示。</p>
              <div class="forum-card-foot">
                <span :class="{ 'state-warning': !forum.ready }"
                  >{{ forum.ready ? '账号就绪' : '未配置凭证'
                  }}<template v-if="forum.cron"> · {{ forum.cron }}</template></span
                >
                <span class="forum-card-actions">
                  <button
                    v-if="forum.recent.rows.length"
                    class="text-link"
                    type="button"
                    :aria-expanded="expandedForum === forum.key"
                    @click="toggleRecent(forum.key)"
                  >
                    {{ expandedForum === forum.key ? '收起记录' : '近期记录' }}
                  </button>
                  <button
                    v-if="!forum.ready"
                    class="text-link"
                    type="button"
                    @click="openSettings(forum.key)"
                  >
                    去配置
                  </button>
                </span>
              </div>
            </article>
          </div>

          <article v-if="expandedForumData" class="panel recent-panel">
            <div class="section-heading">
              <div>
                <span class="section-kicker">RECENT FORUM DATA</span>
                <h2>{{ expandedForumData.title }} · 近期站点记录</h2>
                <p>
                  来自站点的只读缓存，最多 10 条；更新于 {{ date(expandedForumData.updated_at) }}。
                </p>
              </div>
              <button class="text-link" type="button" @click="expandedForum = ''">收起</button>
            </div>
            <div class="table-scroll">
              <table>
                <thead>
                  <tr>
                    <th
                      v-for="(header, index) in expandedForumData.recent.headers"
                      :key="`${header}-${index}`"
                    >
                      {{ header }}
                    </th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="(row, index) in expandedForumData.recent.rows" :key="index">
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
                      <th>时间</th>
                      <th>结果</th>
                      <th>鸡腿收益</th>
                      <th>当前鸡腿</th>
                      <th>说明</th>
                    </tr>
                  </thead>
                  <tbody>
                    <!-- 窄屏下由样式改成逐条排列；data-label 充当行内标签，is-empty 的格在窄屏隐藏。 -->
                    <tr v-for="(record, index) in shownRecords" :key="`${record.time}-${index}`">
                      <td class="cell-time">{{ record.time || '—' }}</td>
                      <td>
                        <span class="badge" :class="statusTone('', record.status)">{{
                          recordStatus(record.status)
                        }}</span>
                      </td>
                      <td data-label="鸡腿收益" :class="{ 'is-empty': !record.reward }">
                        {{ record.reward || '—' }}
                      </td>
                      <td data-label="当前鸡腿" :class="{ 'is-empty': !record.points }">
                        {{ record.points || '—' }}
                      </td>
                      <td :class="{ 'is-empty': !record.message }">{{ record.message || '—' }}</td>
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
            @save="saveConfig"
            @reload="loadConfig"
            @cancel="cancelSettings"
          />
        </section>

        <footer class="page-footer">
          <span>NodeSeek签到·焕新版 · 只读缓存，打开页面不会自动签到</span>
          <span
            ><i class="status-dot" :class="workbenchLoaded ? 'is-on' : 'is-off'" />{{
              workbenchLoaded
                ? `更新于 ${date(workbench.updated_at)}`
                : workbenchLoading
                  ? '正在读取缓存…'
                  : '等待缓存数据'
            }}</span
          >
        </footer>
      </main>
    </div>
  </div>
</template>
