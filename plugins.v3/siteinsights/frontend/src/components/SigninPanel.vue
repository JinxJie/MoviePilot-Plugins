<script setup lang="ts">
import { computed, onActivated, onBeforeUnmount, onDeactivated, onMounted, ref, watch } from 'vue';
import SigninDialog from './SigninDialog.vue';
import SigninMatrix from './SigninMatrix.vue';
import SiteIcon from './SiteIcon.vue';
import {
  type Config,
  type Host,
  type SigninHistory,
  type SigninRowView,
  type SigninStatus,
  type Site,
  payload,
} from '../model';

const props = defineProps<{
  api: Host['api'];
  pluginId: string;
  sites: Site[];
  config: Config;
  today: string;
  privacy?: boolean;
}>();
const emit = defineEmits<{ settings: [] }>();
const history = ref<SigninHistory | null>(null);
const status = ref<SigninStatus | null>(null);
const loading = ref(false);
const error = ref('');
const busy = ref(false);
let timer: ReturnType<typeof setTimeout> | undefined;

const running = computed(() => Boolean(status.value?.running));
const dialogTab = ref<'' | 'today' | 'matrix'>('');
const summary = computed(
  () =>
    history.value?.summary ?? {
      total: 0,
      success: 0,
      login_only: 0,
      failed: 0,
      retry: 0,
      login_success: 0,
    },
);
const recentDates = computed(() => (history.value?.dates ?? []).slice(0, 7));
const configuredText = computed(() => {
  const sign = props.config.signin_sites;
  const login = props.config.signin_login_sites;
  const label = (items: string[]) =>
    items.includes('all') ? '全部站点' : items.length ? `${items.length} 站` : '未选择';
  return `签到：${label(sign)} · 模拟登录：${label(login)}`;
});
const scheduleText = computed(() => {
  const cron = props.config.signin_cron.trim();
  if (!cron) return '每天 9–23 点随机执行 2 次';
  if (cron.split(/\s+/).length === 5) return `Cron：${cron}`;
  const parts = cron.split('/');
  if (parts.length === 2 && parts[1].includes('-')) {
    return `每 ${parts[0]} 小时执行（${parts[1].replace('-', '–')} 点）`;
  }
  return `每 ${cron} 小时执行`;
});
const todayRows = computed(() => {
  const today = history.value?.today || props.today;
  const rows: SigninRowView[] = (history.value?.sites ?? []).map((item) => {
    const signin = (item.signin ?? []).find((record) => record.date === today);
    const login = (item.login ?? []).find((record) => record.date === today);
    let state: 'ok' | 'login' | 'fail' | 'idle' = 'idle';
    let message = '今日未执行';
    if (signin?.success) {
      state = 'ok';
      message = signin.status;
    } else if (signin?.logged_in) {
      state = 'login';
      message = signin.status;
    } else if (signin) {
      state = 'fail';
      message = signin.status;
    } else if (login?.success) {
      state = 'login';
      message = `模拟登录：${login.status}`;
    } else if (login) {
      state = 'fail';
      message = `模拟登录：${login.status}`;
    }
    return { ...item, signin, login, state, message };
  });
  const order = { fail: 0, login: 1, ok: 2, idle: 3 };
  return rows.sort((a, b) => order[a.state] - order[b.state] || a.site.localeCompare(b.site));
});
const configuredRows = computed(() => todayRows.value.length > 0);
type TodayState = 'ok' | 'login' | 'fail' | 'idle';
const TODAY_STATE_LABEL: Record<TodayState, string> = {
  ok: '签到成功',
  login: '仅确认登录',
  fail: '失败 / 待重试',
  idle: '未执行',
};
const TODAY_GROUPS: { state: TodayState; label: string }[] = [
  { state: 'fail', label: '失败 / 待重试' },
  { state: 'login', label: '仅确认登录' },
  { state: 'ok', label: '签到成功' },
  { state: 'idle', label: '未执行' },
];
const statusFilter = ref<'all' | TodayState>('all');
const searchQuery = ref('');
const sortMode = ref<'priority' | 'name'>('priority');
const siteMap = computed(() => new Map(props.sites.map((site) => [site.id, site])));
const rowCounts = computed(() => {
  const counts = { all: 0, ok: 0, login: 0, fail: 0, idle: 0 };
  for (const row of todayRows.value) {
    counts.all += 1;
    counts[row.state] += 1;
  }
  return counts;
});
const executedCount = computed(
  () => rowCounts.value.ok + rowCounts.value.login + rowCounts.value.fail,
);
const successRate = computed(() =>
  executedCount.value ? Math.round((rowCounts.value.ok / executedCount.value) * 100) : 0,
);
function toggleStatus(state: TodayState) {
  statusFilter.value = statusFilter.value === state ? 'all' : state;
}
const filteredTodayRows = computed(() => {
  const query = searchQuery.value.trim().toLowerCase();
  const rows = todayRows.value.filter((row) => {
    if (statusFilter.value !== 'all' && row.state !== statusFilter.value) return false;
    if (!query) return true;
    return (
      row.site.toLowerCase().includes(query) ||
      row.message.toLowerCase().includes(query) ||
      (row.login?.status || '').toLowerCase().includes(query)
    );
  });
  if (sortMode.value === 'name') {
    return [...rows].sort((a, b) => a.site.localeCompare(b.site, 'zh-Hans-CN'));
  }
  return rows;
});
type TodaySection =
  | { type: 'group'; key: string; state: TodayState; label: string; count: number }
  | { type: 'row'; key: string; row: SigninRowView };
const todaySections = computed<TodaySection[]>(() => {
  if (sortMode.value === 'name') {
    return filteredTodayRows.value.map((row) => ({
      type: 'row' as const,
      key: row.site_id,
      row,
    }));
  }
  const sections: TodaySection[] = [];
  for (const group of TODAY_GROUPS) {
    const rows = filteredTodayRows.value.filter((row) => row.state === group.state);
    if (!rows.length) continue;
    sections.push({
      type: 'group',
      key: `group-${group.state}`,
      state: group.state,
      label: group.label,
      count: rows.length,
    });
    for (const row of rows) sections.push({ type: 'row', key: row.site_id, row });
  }
  return sections;
});
const todayFilterActive = computed(
  () =>
    statusFilter.value !== 'all' ||
    searchQuery.value.trim() !== '' ||
    sortMode.value !== 'priority',
);
function clearTodayFilters() {
  statusFilter.value = 'all';
  searchQuery.value = '';
  sortMode.value = 'priority';
}
function extraLogin(row: SigninRowView): string {
  const loginStatus = row.login?.status?.trim() ?? '';
  if (!row.signin || !loginStatus || row.message.includes(loginStatus)) return '';
  return loginStatus;
}

function stop() {
  if (timer !== undefined) {
    clearTimeout(timer);
    timer = undefined;
  }
}
function schedulePoll() {
  stop();
  timer = setTimeout(() => void poll(), 1000);
}
async function poll() {
  timer = undefined;
  try {
    const next = payload<SigninStatus>(
      await props.api.get(`plugin/${props.pluginId}/signin/status`),
    );
    if (next) status.value = next;
    if (next?.running) {
      schedulePoll();
      return;
    }
    await load();
  } catch {
    error.value = '签到状态读取失败，请稍后重试。';
  }
}
function openDialog(tab: 'today' | 'matrix') {
  dialogTab.value = tab;
}

function normalizeHistory(raw: SigninHistory | null): SigninHistory | null {
  if (!raw || !Array.isArray(raw.sites) || !Array.isArray(raw.dates)) return null;
  return {
    ...raw,
    dates: raw.dates.filter((item) => item && typeof item.date === 'string'),
    sites: raw.sites
      .filter((item) => item && typeof item === 'object')
      .map((item) => ({
        ...item,
        site_id: String(item.site_id ?? ''),
        site: String(item.site ?? item.site_id ?? ''),
        signin: Array.isArray(item.signin) ? item.signin : [],
        login: Array.isArray(item.login) ? item.login : [],
      })),
    status: raw.status,
  };
}
async function load() {
  loading.value = true;
  error.value = '';
  try {
    const raw = payload<SigninHistory>(
      await props.api.get(`plugin/${props.pluginId}/signin/history`),
    );
    const result = normalizeHistory(raw);
    if (result) {
      history.value = result;
      status.value = result.status;
      if (result.status?.running) schedulePoll();
    }
  } catch {
    error.value = '签到记录读取失败，请稍后重试。';
  } finally {
    loading.value = false;
  }
}
async function run(mode: 'signin' | 'login' | 'both', clean = false) {
  if (busy.value || running.value || !props.api.post) return;
  busy.value = true;
  error.value = '';
  try {
    const next = payload<SigninStatus>(
      await props.api.post(`plugin/${props.pluginId}/signin/run`, { mode, clean }),
    );
    if (next) status.value = next;
    if (next?.running) schedulePoll();
    else await load();
  } catch {
    error.value = '自动签到执行失败，请稍后重试。';
  } finally {
    busy.value = false;
  }
}
function cleanToday() {
  if (busy.value || running.value || !props.api.post) return;
  if (!window.confirm('清理今日签到与登录缓存，并重新执行全部已选站点？')) return;
  void run('both', true);
}
function timeText(value: string) {
  if (!value) return '';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return new Intl.DateTimeFormat('zh-CN', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  }).format(date);
}

watch(
  () => props.pluginId,
  () => {
    stop();
    history.value = null;
    status.value = null;
    void load();
  },
);
onMounted(() => void load());
onActivated(() => {
  if (!history.value && !loading.value) void load();
});
onDeactivated(stop);
onBeforeUnmount(stop);
</script>

<template>
  <div class="si-signin">
    <section class="si-card si-signin-head">
      <div class="si-signin-head-row">
        <div>
          <h2 class="si-heading">自动签到</h2>
          <p class="si-muted si-signin-sub">{{ configuredText }} · {{ scheduleText }}</p>
        </div>
        <div class="si-signin-actions">
          <button
            type="button"
            class="si-signin-btn primary"
            :disabled="busy || running || !api.post"
            @click="run('signin')"
          >
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m5 12 4 4 10-10" /></svg>
            立即签到
          </button>
          <button
            type="button"
            class="si-signin-btn"
            :disabled="busy || running || !api.post"
            @click="run('login')"
          >
            模拟登录
          </button>
          <button
            type="button"
            class="si-signin-btn"
            :disabled="busy || running || !api.post"
            @click="run('both')"
          >
            全部执行
          </button>
          <button
            type="button"
            class="si-signin-btn ghost"
            :disabled="busy || running || !api.post"
            @click="cleanToday"
          >
            清理今日缓存
          </button>
          <button type="button" class="si-signin-btn ghost" @click="emit('settings')">设置</button>
        </div>
      </div>
      <p v-if="running" role="status" class="si-signin-progress">
        正在执行自动签到… {{ status?.done || 0 }}/{{ status?.total || 0
        }}<template v-if="status?.current"> · {{ status.current }}</template>
      </p>
      <p v-else-if="status?.message" class="si-muted si-signin-status">
        {{ status.message
        }}<template v-if="status?.finished_at"> · {{ timeText(status.finished_at) }}</template>
      </p>
      <p v-if="error" role="alert" class="si-neg si-signin-error">{{ error }}</p>
    </section>

    <section class="si-card si-today-card">
      <div class="si-today-head">
        <div class="si-today-title">
          <span class="si-today-ico" aria-hidden="true">
            <svg viewBox="0 0 24 24"><path d="M4 12.5 9 17.5 20 6.5" /></svg>
          </span>
          <div>
            <h2 class="si-heading">今日结果</h2>
            <p class="si-muted si-today-sub">
              {{ history?.today || today }} · {{ configuredText }}
            </p>
          </div>
        </div>
        <div v-if="todayRows.length" class="si-today-head-right">
          <button type="button" class="si-signin-more si-today-all" @click="openDialog('today')">
            全部站点 <span aria-hidden="true">↗</span>
          </button>
        </div>
      </div>
      <div v-if="!configuredRows && !loading" class="si-empty si-signin-empty">
        尚未配置自动签到站点，请前往「设置 → 自动签到」选择站点与执行周期。
        <button type="button" class="si-signin-btn primary" @click="emit('settings')">
          去设置
        </button>
      </div>
      <template v-else>
        <div class="si-today-tiles" role="group" aria-label="签到状态统计与筛选">
          <button
            type="button"
            class="si-today-tile t-all"
            :class="{ active: statusFilter === 'all' }"
            :aria-pressed="statusFilter === 'all'"
            @click="statusFilter = 'all'"
          >
            <span class="si-today-tile-label">全部</span>
            <strong class="si-today-tile-num">{{ rowCounts.all }}</strong>
            <small class="si-today-tile-sub">已执行 {{ executedCount }} 站</small>
          </button>
          <button
            type="button"
            class="si-today-tile t-ok"
            :class="{ active: statusFilter === 'ok' }"
            :aria-pressed="statusFilter === 'ok'"
            @click="toggleStatus('ok')"
          >
            <span class="si-today-tile-label"><i class="si-today-dot ok" />签到成功</span>
            <strong class="si-today-tile-num">{{ rowCounts.ok }}</strong>
            <small class="si-today-tile-sub">成功率 {{ successRate }}%</small>
          </button>
          <button
            type="button"
            class="si-today-tile t-login"
            :class="{ active: statusFilter === 'login' }"
            :aria-pressed="statusFilter === 'login'"
            @click="toggleStatus('login')"
          >
            <span class="si-today-tile-label"><i class="si-today-dot login" />仅确认登录</span>
            <strong class="si-today-tile-num">{{ rowCounts.login }}</strong>
            <small class="si-today-tile-sub">登录成功 {{ summary.login_success || 0 }} 站</small>
          </button>
          <button
            type="button"
            class="si-today-tile t-fail"
            :class="{ active: statusFilter === 'fail' }"
            :aria-pressed="statusFilter === 'fail'"
            @click="toggleStatus('fail')"
          >
            <span class="si-today-tile-label"><i class="si-today-dot fail" />失败 / 待重试</span>
            <strong class="si-today-tile-num">{{ rowCounts.fail }}</strong>
            <small class="si-today-tile-sub">下次重试 {{ summary.retry || 0 }} 站</small>
          </button>
          <button
            type="button"
            class="si-today-tile t-idle"
            :class="{ active: statusFilter === 'idle' }"
            :aria-pressed="statusFilter === 'idle'"
            @click="toggleStatus('idle')"
          >
            <span class="si-today-tile-label"><i class="si-today-dot idle" />未执行</span>
            <strong class="si-today-tile-num">{{ rowCounts.idle }}</strong>
            <small class="si-today-tile-sub">尚未执行</small>
          </button>
        </div>
        <div class="si-today-bar">
          <div class="si-today-tools">
            <label class="si-today-search">
              <svg viewBox="0 0 24 24" aria-hidden="true">
                <circle cx="11" cy="11" r="7" />
                <path d="m20 20-3.6-3.6" />
              </svg>
              <input
                v-model="searchQuery"
                type="search"
                placeholder="搜索站点或结果关键词"
                aria-label="搜索站点或结果关键词"
              />
            </label>
            <select v-model="sortMode" class="si-today-sort" aria-label="排序方式">
              <option value="priority">失败优先</option>
              <option value="name">按站名</option>
            </select>
            <button
              v-if="todayFilterActive"
              type="button"
              class="si-today-clear"
              @click="clearTodayFilters"
            >
              清空筛选
            </button>
          </div>
        </div>
        <div class="si-today-meta">
          <span
            >显示 <b>{{ filteredTodayRows.length }}</b> / <b>{{ todayRows.length }}</b> 站</span
          >
          <span class="si-today-hint">点击卡片筛选 · 搜索可匹配站点与结果关键词</span>
        </div>
        <div
          v-if="filteredTodayRows.length"
          class="si-today-list"
          :class="{ 'si-today-sort-name': sortMode === 'name' }"
        >
          <template v-for="item in todaySections" :key="item.key">
            <div
              v-if="item.type === 'group'"
              class="si-today-group-head"
              :class="`g-${item.state}`"
            >
              <i class="si-today-dot" />{{ item.label }}
              <span>{{ item.count }} 站</span>
            </div>
            <div v-else class="si-today-row" :class="`r-${item.row.state}`">
              <span class="si-today-stico" :class="`i-${item.row.state}`" aria-hidden="true">
                <svg v-if="item.row.state === 'ok'" viewBox="0 0 24 24">
                  <path d="m5 12 4.2 4.2L19 7" />
                </svg>
                <svg v-else-if="item.row.state === 'login'" viewBox="0 0 24 24">
                  <circle cx="12" cy="12" r="9" />
                  <path d="M12 7v5l3 2" />
                </svg>
                <svg v-else-if="item.row.state === 'fail'" viewBox="0 0 24 24">
                  <circle cx="12" cy="12" r="9" />
                  <path d="M12 7.5v5.2" />
                  <path d="M12 16.2h.01" />
                </svg>
                <svg v-else viewBox="0 0 24 24">
                  <circle cx="12" cy="12" r="9" />
                  <path d="M8 12h8" />
                </svg>
              </span>
              <SiteIcon
                v-if="!privacy && siteMap.has(item.row.site_id)"
                :site="siteMap.get(item.row.site_id)!"
                small
                class="si-today-site-ico"
              />
              <span v-else class="si-today-site-fallback" aria-hidden="true">
                {{ Array.from(item.row.site)[0] || '站' }}
              </span>
              <div class="si-today-main">
                <b class="si-today-name">{{ item.row.site }}</b>
                <span class="si-today-msg" :title="item.row.message">{{ item.row.message }}</span>
                <span
                  v-if="extraLogin(item.row)"
                  class="si-today-extra"
                  :title="`登录：${extraLogin(item.row)}`"
                >
                  登录：{{ extraLogin(item.row) }}
                </span>
              </div>
              <span class="si-today-state" :class="`s-${item.row.state}`">
                <i class="si-today-dot" />{{ TODAY_STATE_LABEL[item.row.state] }}
              </span>
            </div>
          </template>
        </div>
        <div v-else class="si-today-empty">
          <span class="si-today-empty-ico" aria-hidden="true">
            <svg viewBox="0 0 24 24">
              <circle cx="11" cy="11" r="7" />
              <path d="m20 20-3.6-3.6" />
            </svg>
          </span>
          <b>没有符合条件的站点</b>
          <p>试试更换状态筛选或清空搜索关键词。</p>
          <button type="button" class="si-today-clear" @click="clearTodayFilters">清空筛选</button>
        </div>
      </template>
    </section>

    <section class="si-card">
      <div class="si-row si-signin-section-head">
        <h2 class="si-heading">近 7 天签到</h2>
        <span class="si-muted si-signin-legend">
          <i class="si-signin-dot ok" />成功 <i class="si-signin-dot login" />仅登录
          <i class="si-signin-dot fail" />失败 <i class="si-signin-dot idle" />未执行
        </span>
        <button
          v-if="history?.sites.length"
          type="button"
          class="si-signin-more"
          @click="openDialog('matrix')"
        >
          全部 {{ history.sites.length }} 站
        </button>
      </div>
      <SigninMatrix :history="history" :dates="recentDates" scroll />
    </section>
    <SigninDialog
      v-if="dialogTab"
      :history="history"
      :rows="todayRows"
      :dates="recentDates"
      :sites="sites"
      :privacy="privacy"
      :initial-tab="dialogTab"
      @close="dialogTab = ''"
    />
  </div>
</template>

<style scoped>
.si-signin {
  display: grid;
  gap: 14px;
  min-width: 0;
}
.si-signin > * {
  min-width: 0;
}
.si-signin-head {
  display: grid;
  gap: 10px;
}
.si-signin-head-row {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  min-width: 0;
}
.si-signin-head-row > div {
  min-width: 0;
}
.si-signin-head-row > div:first-child {
  flex: 1 1 220px;
}
.si-signin-sub {
  margin: 6px 0 0;
}
.si-signin-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  min-width: 0;
  max-width: 100%;
}
.si-signin-btn {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  min-height: 32px;
  padding: 6px 12px;
  border: 1px solid var(--sep);
  border-radius: 10px;
  background: var(--track);
  color: var(--text);
  font: inherit;
  font-size: 13px;
  font-weight: 550;
  cursor: pointer;
  transition:
    border-color 0.16s,
    background 0.16s;
}
.si-signin-btn svg {
  width: 14px;
  height: 14px;
  fill: none;
  stroke: currentColor;
  stroke-width: 2;
  stroke-linecap: round;
  stroke-linejoin: round;
}
.si-signin-btn.primary {
  border-color: transparent;
  background: var(--blue);
  color: #fff;
}
.si-signin-btn.ghost {
  background: transparent;
}
.si-signin-btn:hover:not(:disabled) {
  border-color: var(--blue);
}
.si-signin-btn.primary:hover:not(:disabled) {
  background: color-mix(in srgb, var(--blue) 88%, #000);
}
.si-signin-btn:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}
.si-signin-progress {
  margin: 0;
  font-size: 13px;
  font-weight: 600;
  color: var(--blue);
}
.si-signin-status {
  margin: 0;
}
.si-signin-error {
  margin: 0;
}
.si-signin-section-head {
  align-items: center;
  gap: 10px;
  margin-bottom: 10px;
}
.si-signin-empty {
  display: grid;
  justify-items: center;
  gap: 10px;
  padding: 18px 0;
  text-align: center;
}
.si-signin-dot {
  display: inline-block;
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--muted);
  flex: none;
}
.si-signin-dot.ok {
  background: var(--green);
}
.si-signin-dot.login {
  background: var(--orange);
}
.si-signin-dot.fail {
  background: var(--red);
}
.si-signin-dot.idle {
  background: var(--sep);
}
.si-signin-sub {
  flex: 0 1 220px;
  min-width: 0;
  font-size: 12px;
  color: var(--muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.si-signin-legend {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 11px;
}
.si-signin-legend .si-signin-dot {
  width: 7px;
  height: 7px;
  margin-left: 4px;
}
.si-signin-matrix-wrap {
  overflow-x: auto;
  border: 1px solid var(--sep);
  border-radius: 10px;
}
.si-signin-matrix {
  width: 100%;
  min-width: 520px;
  border-collapse: collapse;
  font-size: 13px;
}
.si-signin-matrix th,
.si-signin-matrix td {
  padding: 9px 10px;
  text-align: center;
  border-top: 1px solid var(--sep);
  white-space: nowrap;
}
.si-signin-matrix thead th {
  border-top: 0;
  color: var(--muted);
  font-size: 12px;
  font-weight: 500;
  background: var(--track);
}
.si-signin-matrix th[scope='row'] {
  text-align: left;
  font-weight: 550;
  max-width: 180px;
  overflow: hidden;
  text-overflow: ellipsis;
}
.si-signin-cell {
  display: inline-block;
  width: 10px;
  height: 10px;
  border-radius: 50%;
  background: var(--sep);
  vertical-align: middle;
}
.si-signin-cell.ok {
  background: var(--green);
}
.si-signin-cell.login {
  background: var(--orange);
}
.si-signin-cell.fail {
  background: var(--red);
}

/* ===== 今日结果卡片（方案 A：状态筛选 + 搜索 + 排序 + 分组列表） ===== */
.si-today-card {
  padding: 16px 18px 12px;
  min-width: 0;
}
.si-today-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 12px;
  min-width: 0;
}
.si-today-title {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}
.si-today-ico {
  display: grid;
  place-items: center;
  width: 34px;
  height: 34px;
  flex: none;
  border-radius: 11px;
  color: var(--blue);
  background: linear-gradient(
    135deg,
    color-mix(in srgb, var(--blue) 16%, transparent),
    color-mix(in srgb, var(--teal) 12%, transparent)
  );
  box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--blue) 22%, transparent);
}
.si-today-ico svg {
  width: 18px;
  height: 18px;
  fill: none;
  stroke: currentColor;
  stroke-width: 2.1;
  stroke-linecap: round;
  stroke-linejoin: round;
}
.si-today-title h2 {
  margin: 0;
  font-size: 16px;
  line-height: 1.25;
  font-weight: 700;
  letter-spacing: -0.01em;
}
.si-today-sub {
  margin: 2px 0 0;
  font-size: 11.5px;
  line-height: 1.45;
}
.si-today-head-right {
  display: flex;
  align-items: center;
  gap: 8px;
  flex: none;
}
.si-today-all {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  height: 30px;
  padding: 0 11px;
  border-radius: 9px;
  border: 1px solid color-mix(in srgb, var(--sep) 85%, transparent);
  background: color-mix(in srgb, var(--track) 44%, var(--card));
  color: var(--muted);
  font-size: 12px;
  font-weight: 600;
  white-space: nowrap;
  cursor: pointer;
  transition:
    color 0.16s,
    border-color 0.16s;
}
.si-today-all:hover {
  color: var(--blue);
  border-color: color-mix(in srgb, var(--blue) 44%, transparent);
}
.si-today-tiles {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 8px;
  margin-bottom: 8px;
}
.si-today-tile {
  --st: var(--muted);
  display: grid;
  gap: 2px;
  justify-items: start;
  min-width: 0;
  padding: 10px 12px 9px;
  border-radius: 13px;
  border: 1px solid color-mix(in srgb, var(--sep) 76%, transparent);
  background: color-mix(in srgb, var(--track) 32%, var(--card));
  color: var(--text);
  text-align: left;
  font: inherit;
  cursor: pointer;
  transition:
    border-color 0.16s,
    background 0.16s,
    box-shadow 0.16s,
    transform 0.12s;
}
.si-today-tile:hover {
  border-color: color-mix(in srgb, var(--st) 42%, transparent);
  background: color-mix(in srgb, var(--st) 5%, var(--card));
}
.si-today-tile:active {
  transform: translateY(1px);
}
.si-today-tile.t-all {
  --st: var(--blue);
}
.si-today-tile.t-ok {
  --st: var(--green);
}
.si-today-tile.t-login {
  --st: var(--orange);
}
.si-today-tile.t-fail {
  --st: var(--red);
}
.si-today-tile.t-idle {
  --st: var(--muted);
}
.si-today-tile.active {
  border-color: color-mix(in srgb, var(--st) 52%, transparent);
  background: color-mix(in srgb, var(--st) 9%, var(--card));
  box-shadow: 0 3px 10px color-mix(in srgb, var(--st) 14%, transparent);
}
.si-today-tile-label {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 11.5px;
  font-weight: 600;
  color: var(--muted);
}
.si-today-tile.active .si-today-tile-label {
  color: color-mix(in srgb, var(--st) 82%, var(--text));
}
.si-today-tile-num {
  font-size: 22px;
  line-height: 1.15;
  font-weight: 700;
  letter-spacing: -0.02em;
  color: var(--st);
  font-variant-numeric: tabular-nums;
}
.si-today-tile.t-all .si-today-tile-num {
  color: var(--text);
}
.si-today-tile-sub {
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 10.5px;
  line-height: 1.4;
  color: var(--muted);
}
.si-today-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  padding: 8px;
  border-radius: 13px;
  background: color-mix(in srgb, var(--track) 42%, var(--card));
  border: 1px solid color-mix(in srgb, var(--sep) 68%, transparent);
}
.si-today-tools {
  display: flex;
  align-items: center;
  gap: 6px;
  flex: 1 1 auto;
  justify-content: flex-start;
  min-width: 0;
}
.si-today-search {
  display: flex;
  align-items: center;
  gap: 7px;
  flex: 1 1 210px;
  min-width: 0;
  height: 34px;
  padding: 0 11px;
  border-radius: 10px;
  border: 1px solid color-mix(in srgb, var(--sep) 90%, transparent);
  background: color-mix(in srgb, var(--track) 46%, var(--card));
  transition:
    border-color 0.16s,
    background 0.16s;
}
.si-today-search:focus-within {
  border-color: color-mix(in srgb, var(--blue) 58%, transparent);
  background: var(--card);
}
.si-today-search svg {
  width: 14px;
  height: 14px;
  flex: none;
  fill: none;
  stroke: var(--muted);
  stroke-width: 2;
  stroke-linecap: round;
}
.si-today-search input {
  width: 100%;
  min-width: 0;
  border: 0;
  outline: 0;
  background: transparent;
  color: var(--text);
  font: inherit;
  font-size: 12.5px;
}
.si-today-search input::placeholder {
  color: var(--muted);
  opacity: 0.82;
}
.si-today-sort {
  height: 34px;
  padding: 0 26px 0 10px;
  border-radius: 10px;
  border: 1px solid color-mix(in srgb, var(--sep) 90%, transparent);
  background: color-mix(in srgb, var(--track) 46%, var(--card));
  font: inherit;
  font-size: 12.5px;
  color: var(--text);
  appearance: none;
  background-image: linear-gradient(45deg, transparent 50%, var(--muted) 50%),
    linear-gradient(135deg, var(--muted) 50%, transparent 50%);
  background-position:
    calc(100% - 14px) 14px,
    calc(100% - 10px) 14px;
  background-size:
    4px 4px,
    4px 4px;
  background-repeat: no-repeat;
  cursor: pointer;
}
.si-today-clear {
  height: 34px;
  padding: 0 12px;
  border-radius: 10px;
  border: 1px solid color-mix(in srgb, var(--blue) 34%, transparent);
  background: color-mix(in srgb, var(--blue) 9%, transparent);
  color: var(--blue);
  font: inherit;
  font-size: 12.5px;
  font-weight: 600;
  white-space: nowrap;
  cursor: pointer;
  transition:
    background 0.16s,
    border-color 0.16s;
}
.si-today-clear:hover {
  background: color-mix(in srgb, var(--blue) 16%, transparent);
  border-color: color-mix(in srgb, var(--blue) 56%, transparent);
}
.si-today-meta {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 4px 10px;
  flex-wrap: wrap;
  padding: 8px 2px 4px;
  font-size: 11.5px;
  color: var(--muted);
}
.si-today-meta b {
  color: var(--text);
  font-weight: 700;
}
.si-today-list {
  max-height: 380px;
  overflow-y: auto;
  padding-right: 2px;
  scrollbar-width: thin;
}
.si-today-group-head {
  position: sticky;
  top: 0;
  z-index: 3;
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 7px 4px 5px;
  background: var(--card);
  box-shadow: 0 1px 0 color-mix(in srgb, var(--sep) 72%, transparent);
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.04em;
  color: var(--st, var(--muted));
}
.si-today-group-head span {
  margin-left: auto;
  color: var(--muted);
  font-weight: 550;
  letter-spacing: 0;
}
.si-today-group-head .si-today-dot {
  width: 7px;
  height: 7px;
  background: currentColor;
}
.si-today-row {
  display: grid;
  grid-template-columns: 24px 26px minmax(0, 1fr) auto;
  align-items: center;
  gap: 9px;
  padding: 8px 4px;
  border-radius: 10px;
  border-top: 1px solid color-mix(in srgb, var(--sep) 66%, transparent);
  transition: background 0.14s;
}
.si-today-group-head + .si-today-row {
  border-top: 0;
}
.si-today-row:hover {
  background: color-mix(in srgb, var(--track) 34%, transparent);
}
.si-today-stico {
  display: inline-grid;
  place-items: center;
  flex: none;
  width: 24px;
  height: 24px;
  border-radius: 8px;
  color: var(--st, var(--muted));
  background: color-mix(in srgb, var(--st, var(--muted)) 11%, transparent);
}
.si-today-stico svg {
  width: 14px;
  height: 14px;
  fill: none;
  stroke: currentColor;
  stroke-width: 2.2;
  stroke-linecap: round;
  stroke-linejoin: round;
}
.si-today-stico.i-ok,
.si-today-state.s-ok {
  --st: var(--green);
}
.si-today-stico.i-login,
.si-today-state.s-login {
  --st: var(--orange);
}
.si-today-stico.i-fail,
.si-today-state.s-fail {
  --st: var(--red);
}
.si-today-stico.i-idle,
.si-today-state.s-idle {
  --st: var(--muted);
}
.si-today-row.r-fail .si-today-msg {
  color: color-mix(in srgb, var(--red) 62%, var(--text));
}
.si-today-row.r-ok .si-today-msg {
  color: color-mix(in srgb, var(--green) 52%, var(--muted));
}
.si-today-site-ico {
  width: 26px;
  height: 26px;
  font-size: 12px;
  border-radius: 8px;
}
.si-today-site-fallback {
  display: inline-grid;
  place-items: center;
  width: 26px;
  height: 26px;
  border-radius: 8px;
  background: var(--track);
  color: var(--muted);
  font-size: 11px;
  font-weight: 700;
}
.si-today-main {
  display: grid;
  gap: 1px;
  min-width: 0;
}
.si-today-name {
  font-size: 13px;
  font-weight: 650;
  line-height: 1.4;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.si-today-msg {
  font-size: 12px;
  line-height: 1.45;
  color: var(--muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  min-width: 0;
}
.si-today-extra {
  font-size: 11px;
  line-height: 1.45;
  color: var(--muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.si-today-state {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  flex: none;
  padding: 2px 8px;
  border-radius: 999px;
  border: 1px solid color-mix(in srgb, var(--st, var(--muted)) 30%, transparent);
  background: color-mix(in srgb, var(--st, var(--muted)) 10%, transparent);
  color: var(--st, var(--muted));
  font-size: 11px;
  font-weight: 650;
  line-height: 1.55;
  white-space: nowrap;
}
.si-today-state .si-today-dot {
  width: 5px;
  height: 5px;
  background: currentColor;
}
.si-today-dot {
  display: inline-block;
  width: 7px;
  height: 7px;
  flex: none;
  border-radius: 50%;
  background: var(--muted);
}
.si-today-dot.ok {
  background: var(--green);
}
.si-today-dot.login {
  background: var(--orange);
}
.si-today-dot.fail {
  background: var(--red);
}
.si-today-dot.idle {
  background: var(--muted);
}
.si-today-group-head.g-fail {
  --st: var(--red);
}
.si-today-group-head.g-login {
  --st: var(--orange);
}
.si-today-group-head.g-ok {
  --st: var(--green);
}
.si-today-group-head.g-idle {
  --st: var(--muted);
}
.si-today-empty {
  display: grid;
  justify-items: center;
  gap: 6px;
  padding: 34px 16px;
  text-align: center;
  color: var(--muted);
}
.si-today-empty-ico {
  display: grid;
  place-items: center;
  width: 38px;
  height: 38px;
  border-radius: 12px;
  background: var(--track);
  color: var(--muted);
  margin-bottom: 4px;
}
.si-today-empty-ico svg {
  width: 19px;
  height: 19px;
  fill: none;
  stroke: currentColor;
  stroke-width: 1.8;
  stroke-linecap: round;
}
.si-today-empty b {
  color: var(--text);
  font-size: 13.5px;
  font-weight: 650;
}
.si-today-empty p {
  margin: 0 0 6px;
  font-size: 12px;
}
.si-today-empty .si-today-clear {
  height: 30px;
  font-size: 12px;
}
@container insights (max-width: 700px) {
  .si-today-card {
    padding: 12px 11px 8px;
  }
  .si-today-head {
    margin-bottom: 9px;
  }
  .si-today-title h2 {
    font-size: 15px;
  }
  .si-today-ico {
    width: 30px;
    height: 30px;
    border-radius: 10px;
  }
  .si-today-ico svg {
    width: 16px;
    height: 16px;
  }
  .si-today-all {
    height: 28px;
    padding: 0 9px;
    font-size: 11px;
  }
  .si-today-tiles {
    display: flex;
    gap: 6px;
    margin: 0 -2px 8px;
    padding: 1px 2px 3px;
    overflow-x: auto;
    scrollbar-width: none;
    scroll-snap-type: x proximity;
  }
  .si-today-tile {
    flex: 0 0 auto;
    min-width: 96px;
    padding: 7px 9px 6px;
    border-radius: 11px;
    scroll-snap-align: start;
  }
  .si-today-tile-label {
    font-size: 10.5px;
  }
  .si-today-tile-num {
    font-size: 18px;
  }
  .si-today-tile-sub {
    font-size: 9.5px;
  }
  .si-today-bar {
    padding: 7px;
    gap: 6px;
  }
  .si-today-tools {
    flex: 1 1 100%;
    justify-content: flex-start;
  }
  .si-today-sort {
    flex: none;
  }
  .si-today-meta {
    padding-top: 7px;
    font-size: 10.5px;
  }
  .si-today-hint {
    display: none;
  }
  .si-today-row {
    grid-template-columns: 22px 24px minmax(0, 1fr);
    gap: 8px;
    padding: 8px 2px;
  }
  .si-today-state {
    display: none;
  }
  .si-today-site-ico,
  .si-today-site-fallback {
    width: 24px;
    height: 24px;
    font-size: 11px;
  }
  .si-today-msg {
    white-space: normal;
    display: -webkit-box;
    -webkit-line-clamp: 2;
    -webkit-box-orient: vertical;
    font-size: 11.5px;
  }
  .si-today-extra {
    white-space: normal;
    display: -webkit-box;
    -webkit-line-clamp: 2;
    -webkit-box-orient: vertical;
    font-size: 10.5px;
  }
  .si-today-list {
    max-height: 330px;
  }
}

@container insights (max-width: 420px) {
  .si-today-tools {
    flex-wrap: wrap;
  }
  .si-today-search {
    flex: 1 1 100%;
  }
  .si-today-sort {
    flex: 1 1 auto;
    min-width: 0;
  }
}
@media (max-width: 700px) {
  .si-signin-sub {
    flex: 1 1 100%;
    max-width: none;
    white-space: normal;
    overflow: visible;
    text-overflow: clip;
    line-height: 1.45;
  }
  .si-signin-actions {
    width: 100%;
    min-width: 0;
  }
  .si-signin-btn {
    flex: 1 1 calc(50% - 6px);
    justify-content: center;
  }
}
</style>
