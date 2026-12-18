<script setup lang="ts">
import SiteIcon from './SiteIcon.vue';
import { computed, onActivated, onBeforeUnmount, onDeactivated, onMounted, ref, watch } from 'vue';
import {
  type Config,
  type Host,
  type SigninHistory,
  type SigninSiteHistory,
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
const siteMap = computed(() => new Map(props.sites.map((site) => [site.id, site])));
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
const signinSiteCount = computed(() =>
  props.config.signin_sites.includes('all') ? props.sites.length : props.config.signin_sites.length,
);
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
  const rows = (history.value?.sites ?? []).map((item) => {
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
function recordFor(item: SigninSiteHistory, date: string) {
  return (item.signin ?? []).find((record) => record.date === date);
}
function cellClass(item: SigninSiteHistory, date: string) {
  const record = recordFor(item, date);
  if (!record) return 'idle';
  if (record.success) return 'ok';
  if (record.logged_in) return 'login';
  return 'fail';
}
function cellTitle(item: SigninSiteHistory, date: string, label: string) {
  const record = recordFor(item, date);
  return `${item.site} · ${label} · ${record?.status || '未执行'}`;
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

    <div class="si-signin-stats">
      <div class="si-card si-signin-stat">
        <span class="si-signin-stat-label">今日签到成功</span>
        <strong class="si-signin-stat-num ok">{{ summary.success || 0 }}</strong>
        <small>共执行 {{ summary.total || 0 }} 站</small>
      </div>
      <div class="si-card si-signin-stat">
        <span class="si-signin-stat-label">仅确认登录</span>
        <strong class="si-signin-stat-num login">{{ summary.login_only || 0 }}</strong>
        <small>登录成功 {{ summary.login_success || 0 }} 站</small>
      </div>
      <div class="si-card si-signin-stat">
        <span class="si-signin-stat-label">失败 / 待重试</span>
        <strong class="si-signin-stat-num fail">{{ summary.failed || 0 }}</strong>
        <small>下次重试 {{ summary.retry || 0 }} 站</small>
      </div>
      <div class="si-card si-signin-stat">
        <span class="si-signin-stat-label">签到站点</span>
        <strong class="si-signin-stat-num">{{ signinSiteCount }}</strong>
        <small>{{ configuredText }}</small>
      </div>
    </div>

    <section class="si-card">
      <div class="si-row si-signin-section-head">
        <h2 class="si-heading">今日结果</h2>
        <span class="si-muted">{{
          loading && !history ? '读取中…' : `${todayRows.length} 站`
        }}</span>
      </div>
      <div v-if="!configuredRows && !loading" class="si-empty si-signin-empty">
        尚未配置自动签到站点，请前往「设置 → 自动签到」选择站点与执行周期。
        <button type="button" class="si-signin-btn primary" @click="emit('settings')">
          去设置
        </button>
      </div>
      <div v-else class="si-signin-list">
        <div v-for="row in todayRows" :key="row.site_id" class="si-signin-row">
          <span class="si-signin-site">
            <SiteIcon
              v-if="!privacy && siteMap.has(row.site_id)"
              :site="siteMap.get(row.site_id)!"
              small
            />
            <span class="si-signin-name">{{ row.site }}</span>
          </span>
          <span class="si-signin-result" :class="row.state">
            <i class="si-signin-dot" />
            <span class="si-signin-result-text">{{ row.message }}</span>
          </span>
          <span v-if="row.signin && row.login" class="si-signin-sub">
            登录：{{ row.login.status }}
          </span>
        </div>
      </div>
    </section>

    <section class="si-card">
      <div class="si-row si-signin-section-head">
        <h2 class="si-heading">近 7 天签到</h2>
        <span class="si-muted si-signin-legend">
          <i class="si-signin-dot ok" />成功 <i class="si-signin-dot login" />仅登录
          <i class="si-signin-dot fail" />失败 <i class="si-signin-dot idle" />未执行
        </span>
      </div>
      <div class="si-signin-matrix-wrap">
        <table class="si-signin-matrix">
          <thead>
            <tr>
              <th>站点</th>
              <th v-for="day in recentDates" :key="day.date">{{ day.label }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="item in history?.sites ?? []" :key="item.site_id">
              <th scope="row">{{ item.site }}</th>
              <td v-for="day in recentDates" :key="day.date">
                <span
                  class="si-signin-cell"
                  :class="cellClass(item, day.date)"
                  :title="cellTitle(item, day.date, day.label)"
                />
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <p v-if="!history?.sites.length" class="si-muted si-signin-empty">暂无签到历史记录</p>
    </section>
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
.si-signin-stats {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px;
}
.si-signin-stat {
  display: grid;
  gap: 4px;
  padding: 14px 16px;
}
.si-signin-stat-label {
  font-size: 12px;
  color: var(--muted);
}
.si-signin-stat-num {
  font-size: clamp(20px, 2.4cqi, 28px);
  line-height: 1.2;
  font-weight: 650;
  color: var(--text);
}
.si-signin-stat-num.ok {
  color: var(--green);
}
.si-signin-stat-num.login {
  color: var(--orange);
}
.si-signin-stat-num.fail {
  color: var(--red);
}
.si-signin-stat small {
  font-size: 11px;
  color: var(--muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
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
.si-signin-list {
  display: grid;
  gap: 0;
}
.si-signin-row {
  display: flex;
  align-items: center;
  gap: 8px 14px;
  min-width: 0;
  padding: 7px 0;
  border-top: 1px solid var(--sep);
}
.si-signin-row:first-child {
  border-top: 0;
}
.si-signin-site {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  flex: 0 0 170px;
  min-width: 0;
}
.si-signin-name {
  font-size: 14px;
  font-weight: 600;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.si-signin-result {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  flex: 1 1 auto;
  min-width: 0;
  font-size: 13px;
  color: var(--muted);
}
.si-signin-result.ok {
  color: var(--green);
}
.si-signin-result.login {
  color: var(--orange);
}
.si-signin-result.fail {
  color: var(--red);
}
.si-signin-result-text {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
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
@media (max-width: 700px) {
  .si-signin-stats {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .si-signin-row {
    flex-wrap: wrap;
    gap: 3px 8px;
    padding: 8px 0;
  }
  .si-signin-site {
    flex: 1 1 100%;
  }
  .si-signin-sub {
    flex: 1 1 100%;
    max-width: none;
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
