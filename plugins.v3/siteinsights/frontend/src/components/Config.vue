<script setup lang="ts">
import SiteIcon from './SiteIcon.vue';
import { computed, provide, ref, watch } from 'vue';
import {
  type Host,
  type Config,
  type Tile,
  type Entry,
  type MonitorMeta,
  settings,
  payload,
  labels,
  periodLabel,
} from '../model';
import RetentionSettings from './RetentionSettings.vue';
import { resolveTheme, useHostEnvironment } from '../hostEnv';
import '../styles.css';
const props = defineProps<
  Host & {
    initialConfig?: Partial<Config>;
    initialTab?: string;
    embedded?: boolean;
    saving?: boolean;
  }
>();
const emit = defineEmits<{ save: [config: Config]; close: [] }>();
const { host } = useHostEnvironment(() => props.hostSdk);
const form = ref(settings(props.initialConfig));
const baseline = ref(settings(props.initialConfig));
const theme = computed(() => resolveTheme(form.value.theme, host.value.theme));
provide('si-theme', theme);
const cronError = ref('');
const intervalError = ref('');
const diagnoseError = ref('');
const anniversaryError = ref('');
const anniversaryCronError = ref('');
const monitorError = ref('');
const monitorBusy = ref(false);
const monitorNote = ref('');
const monitorMeta = ref<MonitorMeta | null>(null);
const retryError = ref('');
const validating = ref(false);
const retentionSettings = ref<InstanceType<typeof RetentionSettings>>();
const directory = ref<Entry[]>([]),
  error = ref(false);
watch(
  () => [props.pluginId, props.initialConfig] as const,
  async ([id, cfg], _, cleanup) => {
    let obsolete = false;
    cleanup(() => {
      obsolete = true;
    });
    form.value = settings(cfg);
    baseline.value = settings(cfg);
    intervalError.value = '';
    anniversaryError.value = '';
    anniversaryCronError.value = '';
    monitorError.value = '';
    monitorNote.value = '';
    monitorMeta.value = null;
    retryError.value = '';
    error.value = false;
    directory.value = [];
    try {
      const response = payload<{ sites: Entry[] }>(await props.api.get(`plugin/${id}/directory`));
      if (!obsolete) directory.value = response.sites;
    } catch {
      if (!obsolete) error.value = true;
    }
    try {
      const meta = payload<MonitorMeta>(await props.api.get(`plugin/${id}/monitor`));
      if (!obsolete) monitorMeta.value = meta;
    } catch {
      /* 监护状态读取失败时保留空状态，不影响其他设置 */
    }
  },
  { immediate: true },
);
const byId = computed(() => new Map(directory.value.map((s) => [s.id, s])));
const sorted = computed(() => {
  const ids = byId.value;
  return [...new Set([...form.value.order, ...ids.keys()])].filter((id) => ids.has(id));
});
function move<T>(items: T[], index: number) {
  const result = [...items];
  result.splice(index - 1, 0, ...result.splice(index, 1));
  return result;
}
const dirtyCount = computed(() => {
  const now = settings(form.value);
  const base = settings(baseline.value);
  return (Object.keys(now) as (keyof Config)[]).filter(
    (key) => JSON.stringify(now[key]) !== JSON.stringify(base[key]),
  ).length;
});
const dirtyLabel = computed(() =>
  dirtyCount.value ? `已修改 ${dirtyCount.value} 项` : '所有更改已保存',
);
function clearErrors() {
  cronError.value = '';
  intervalError.value = '';
  diagnoseError.value = '';
  anniversaryError.value = '';
  anniversaryCronError.value = '';
  monitorError.value = '';
  retryError.value = '';
}
function resetForm() {
  form.value = settings(baseline.value);
  clearErrors();
  monitorNote.value = '';
}
async function submit() {
  if (validating.value || props.saving) return;
  const current = form.value;
  const cron = current.cron.trim().replace(/\s+/g, ' ');
  cronError.value = '';
  intervalError.value = '';
  diagnoseError.value = '';
  anniversaryError.value = '';
  anniversaryCronError.value = '';
  monitorError.value = '';
  retryError.value = '';
  const monitorUrl = current.monitor_url.trim();
  if (!/^https?:\/\//i.test(monitorUrl)) {
    monitorError.value = '数据源地址需以 http:// 或 https:// 开头。';
    return;
  }
  if (
    !Number.isInteger(current.monitor_interval_hours) ||
    current.monitor_interval_hours < 1 ||
    current.monitor_interval_hours > 168
  ) {
    monitorError.value = '监护刷新间隔请填写 1 至 168 的整数。';
    return;
  }
  const retryKeyword = current.signin_retry_keyword.trim();
  try {
    if (retryKeyword) new RegExp(retryKeyword);
    retryError.value = '';
  } catch {
    retryError.value = '重试关键词不是有效的正则表达式。';
    return;
  }
  if (
    !Number.isInteger(current.refresh_interval_minutes) ||
    current.refresh_interval_minutes < 1 ||
    current.refresh_interval_minutes > 1440
  ) {
    intervalError.value = '自动刷新间隔请填写 1 至 1440 的整数。';
    return;
  }
  if (
    current.diagnose_enabled &&
    (!Number.isInteger(current.diagnose_interval_minutes) ||
      current.diagnose_interval_minutes < 1 ||
      current.diagnose_interval_minutes > 1440)
  ) {
    diagnoseError.value = '健康检查间隔请填写 1 至 1440 的整数。';
    return;
  }
  if (
    current.anniversary_notify &&
    (!Number.isInteger(current.anniversary_days) ||
      current.anniversary_days < 1 ||
      current.anniversary_days > 365)
  ) {
    anniversaryError.value = '站庆提醒天数请填写 1 至 365 的整数。';
    return;
  }
  const anniversaryCron = current.anniversary_cron.trim().replace(/\s+/g, ' ');
  if (current.enabled && current.notify) {
    validating.value = true;
    try {
      const path = `plugin/${props.pluginId}/check-cron?cron=${encodeURIComponent(cron)}`;
      const check = payload<{ valid: boolean }>(await props.api.get(path));
      if (form.value !== current || current.cron.trim().replace(/\s+/g, ' ') !== cron) return;
      if (!check?.valid) {
        cronError.value = '定时表达式无效，请检查分钟、小时、日、月和星期。';
        return;
      }
    } catch {
      if (form.value === current) cronError.value = '暂时无法校验定时表达式，请稍后重试。';
      return;
    } finally {
      validating.value = false;
    }
  }
  if (current.anniversary_notify) {
    validating.value = true;
    try {
      const path = `plugin/${props.pluginId}/check-cron?cron=${encodeURIComponent(anniversaryCron)}`;
      const check = payload<{ valid: boolean }>(await props.api.get(path));
      if (
        form.value !== current ||
        current.anniversary_cron.trim().replace(/\s+/g, ' ') !== anniversaryCron
      )
        return;
      if (!check?.valid) {
        anniversaryCronError.value = '站庆提醒定时表达式无效，请检查分钟、小时、日、月和星期。';
        return;
      }
    } catch {
      if (form.value === current)
        anniversaryCronError.value = '暂时无法校验定时表达式，请稍后重试。';
      return;
    } finally {
      validating.value = false;
    }
  }
  const anniversaryDays =
    Number.isInteger(current.anniversary_days) &&
    current.anniversary_days >= 1 &&
    current.anniversary_days <= 365
      ? current.anniversary_days
      : 7;
  const retention = retentionSettings.value?.collect();
  if (!retention) return;
  const next = settings({
    ...current,
    cron,
    monitor_url: monitorUrl,
    anniversary_days: anniversaryDays,
    anniversary_cron: anniversaryCron,
    ...retention,
  });
  for (const [key, val] of Object.entries(next.ratios))
    if (typeof val !== 'number') delete next.ratios[key];
  emit('save', next);
}
async function refreshMonitor() {
  if (monitorBusy.value || props.saving) return;
  monitorBusy.value = true;
  monitorNote.value = '';
  try {
    const result = payload<{ saved: boolean; message: string; meta?: MonitorMeta | null }>(
      await props.api.post?.(`plugin/${props.pluginId}/monitor/refresh`, {}),
    );
    if (result?.meta) monitorMeta.value = result.meta;
    monitorNote.value =
      result?.message || (result?.saved ? '监护数据已刷新。' : '刷新失败，请稍后重试。');
  } catch {
    monitorNote.value = '刷新失败，请稍后重试。';
  } finally {
    monitorBusy.value = false;
  }
}
const thresholds = {
  min_ratio: '最低分享率',
  stale_hours: '过期时间（小时）',
  drop_percent: '做种骤降（%）',
  idle_days: '上传无增长（天）',
};
const options = {
  enabled: '启用定时任务',
  notify: '发送通知',
  daily: '每日统计',
  weekly: '每周一汇报上周',
  monthly: '每月首日汇报上月',
  warn: '异常提醒',
  warn_unread: '关注未读消息',
};
const tiles = Object.keys(labels) as Tile[];
const tabs = [
  '外观与显示',
  '统计范围',
  '站点监护',
  '站点保号',
  '自动签到',
  '统计报告',
  '异常阈值',
] as const;
type SettingsTab = (typeof tabs)[number];
const tabMeta: Record<SettingsTab, { eyebrow: string; desc: string }> = {
  外观与显示: {
    eyebrow: 'Appearance & Display',
    desc: '按功能分区调整工作台外观、统计周期与首页指标，所见即所得。',
  },
  统计范围: {
    eyebrow: 'Scope & Refresh',
    desc: '控制后台自动刷新、系统代理以及逐站排除、分组与分享率阈值。',
  },
  站点监护: {
    eyebrow: 'Site Monitor',
    desc: '从 savept.icu 读取站点存活状态、开站与站庆信息，展示在卡片与详情中。',
  },
  站点保号: {
    eyebrow: 'Retention Guard',
    desc: '配置保号监控、官方站规核验、提醒阈值与逐站保留等级。',
  },
  自动签到: {
    eyebrow: 'Auto Sign-in',
    desc: '自动执行站点签到或模拟登录，按站点选择范围并设置执行周期。',
  },
  统计报告: {
    eyebrow: 'Reports & Alerts',
    desc: '定时报告、站庆倒计时提醒与系统健康检查分别独立配置。',
  },
  异常阈值: {
    eyebrow: 'Alert Thresholds',
    desc: '设置数据过期、分享率、做种骤降与上传停滞的告警阈值。',
  },
};
const tabIndex = computed(() => tabs.indexOf(tab.value));
const themeOptions = [
  { value: 'auto', label: '跟随系统', desc: '随宿主深浅色切换' },
  { value: 'light', label: '浅色', desc: '明亮通透' },
  { value: 'dark', label: '深色', desc: '低光沉浸' },
] as const;
const periodOptions = [1, 7, 30, 365];
const periodHints: Record<number, string> = { 1: '今日', 7: '默认', 30: '月度', 365: '长期' };
function resolveTab(value?: string): SettingsTab {
  return tabs.includes(value as SettingsTab) ? (value as SettingsTab) : '外观与显示';
}
const tab = ref<SettingsTab>(resolveTab(props.initialTab));
watch(
  () => props.initialTab,
  (value) => {
    tab.value = resolveTab(value);
  },
);

function toggleSigninAll(key: 'signin_sites' | 'signin_login_sites', event: Event) {
  const checked = (event.target as HTMLInputElement).checked;
  form.value[key] = checked ? ['all'] : [];
}
function toggleSigninSite(key: 'signin_sites' | 'signin_login_sites', id: string, event: Event) {
  const checked = (event.target as HTMLInputElement).checked;
  const current = form.value[key].filter((item) => item !== 'all');
  form.value[key] = checked
    ? [...new Set([...current, id])]
    : current.filter((item) => item !== id);
}
function selectAllSignin(key: 'signin_sites' | 'signin_login_sites') {
  if (form.value[key].includes('all')) return;
  form.value[key] = [...sorted.value];
}
function invertSignin(key: 'signin_sites' | 'signin_login_sites') {
  if (form.value[key].includes('all')) return;
  const selected = new Set(form.value[key]);
  const known = new Set(sorted.value);
  form.value[key] = [
    ...form.value[key].filter((id) => !known.has(id)),
    ...sorted.value.filter((id) => !selected.has(id)),
  ];
}
function setTheme(value: Config['theme']) {
  form.value.theme = value;
}
function setPeriod(days: number) {
  form.value.days = days as Config['days'];
}
const metricsOpen = ref(false);
const availableMetrics = computed(() => tiles.filter((t) => !form.value.metrics.includes(t)));
function addMetric(k: Tile) {
  if (!form.value.metrics.includes(k)) form.value.metrics.push(k);
}
function removeMetric(k: Tile) {
  if (form.value.metrics.length <= 1) return;
  form.value.metrics = form.value.metrics.filter((t) => t !== k);
}
</script>
<template>
  <div
    :class="embedded ? 'si-form' : 'si-root si-standalone'"
    :data-host="host.isShell ? 'app' : 'web'"
    :data-theme="theme"
  >
    <form class="si-main si-settings" @submit.prevent="submit">
      <header class="si-settings-head">
        <div class="si-brand">
          <img src="../siteinsights.svg" alt="" />
          <div>SiteInsights<small>Settings</small></div>
        </div>
        <span class="si-head-divider"></span>
        <nav class="si-segment si-settings-tabs" aria-label="设置分页">
          <button
            v-for="item in tabs"
            :key="item"
            type="button"
            :aria-pressed="tab === item"
            @click="tab = item"
          >
            {{ item }}
          </button>
        </nav>
        <div class="si-settings-actions">
          <button
            type="button"
            class="si-btn si-btn-ghost si-settings-close"
            :disabled="saving"
            @click="emit('close')"
          >
            取消
          </button>
          <button type="submit" class="si-btn si-btn-primary" :disabled="saving || validating">
            {{ validating ? '正在校验…' : saving ? '正在保存…' : '保存设置' }}
          </button>
        </div>
      </header>

      <section class="si-hero">
        <div>
          <div class="si-eyebrow">{{ tabMeta[tab].eyebrow }}</div>
          <h1>{{ tab }}</h1>
          <p>{{ tabMeta[tab].desc }}</p>
        </div>
        <div class="si-hero-step">
          <b>{{ String(tabIndex + 1).padStart(2, '0') }}</b>
          <span>/ {{ String(tabs.length).padStart(2, '0') }}</span>
          <span class="si-hero-bars"
            ><i v-for="(item, i) in tabs" :key="item" :class="{ on: i === tabIndex }"></i
          ></span>
        </div>
      </section>

      <div v-show="tab === '外观与显示'" data-settings-tab="appearance" class="si-bento">
        <section class="si-card si-bcard si-bcard--green">
          <div class="si-card-head">
            <div class="si-icon-tile">
              <svg viewBox="0 0 24 24">
                <circle cx="12" cy="12" r="9" />
                <path
                  d="M12 3a9 9 0 0 0 0 18c1.5 0 2-.8 2-1.8 0-1.2-.8-1.7-.8-2.7 0-1 .8-1.5 1.8-1.5h1.5a4.5 4.5 0 0 0 4.5-4.5C21 6 17 3 12 3Z"
                />
              </svg>
            </div>
            <div>
              <h2>外观</h2>
              <p>跟随宿主或固定主题；App 壳内始终跟随 App 外观。</p>
            </div>
          </div>
          <div class="si-theme-options">
            <button
              v-for="opt in themeOptions"
              :key="opt.value"
              type="button"
              class="si-option-tile"
              :class="{ active: form.theme === opt.value }"
              :aria-pressed="form.theme === opt.value"
              @click="setTheme(opt.value)"
            >
              <svg v-if="opt.value === 'auto'" viewBox="0 0 24 24">
                <rect x="3" y="4" width="18" height="12" rx="2.5" />
                <path d="M8 20h8M12 16v4" />
              </svg>
              <svg v-else-if="opt.value === 'light'" viewBox="0 0 24 24">
                <circle cx="12" cy="12" r="4" />
                <path
                  d="M12 2v2m0 16v2M4.9 4.9l1.4 1.4m11.4 11.4 1.4 1.4M2 12h2m16 0h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"
                />
              </svg>
              <svg v-else viewBox="0 0 24 24">
                <path d="M20 14.5A8.5 8.5 0 0 1 9.5 4 8.5 8.5 0 1 0 20 14.5Z" />
              </svg>
              {{ opt.label }}
              <small>{{ opt.desc }}</small>
            </button>
          </div>
        </section>

        <section class="si-card si-bcard si-bcard--green">
          <div class="si-card-head">
            <div class="si-icon-tile si-tile-green">
              <svg viewBox="0 0 24 24"><path d="M4 19V5M4 19h16M8 15l4-5 3 3 4-6" /></svg>
            </div>
            <div>
              <h2>默认周期</h2>
              <p>打开总览时默认展示的时间范围。</p>
            </div>
          </div>
          <div class="si-period-grid">
            <button
              v-for="d in periodOptions"
              :key="d"
              type="button"
              class="si-period"
              :class="{ active: form.days === d }"
              :aria-pressed="form.days === d"
              @click="setPeriod(d)"
            >
              <span>{{ periodLabel(d) }}</span>
              <small>{{ periodHints[d] }}</small>
            </button>
          </div>
        </section>

        <section class="si-card si-bcard si-span-12 si-bcard--purple">
          <div class="si-card-head">
            <div class="si-icon-tile si-tile-purple">
              <svg viewBox="0 0 24 24">
                <rect x="5" y="11" width="14" height="10" rx="3" />
                <path d="M8 11V8a4 4 0 0 1 8 0v3" />
              </svg>
            </div>
            <div>
              <h2>隐私与可见性</h2>
              <p>控制账号名、站点信息在页面与通知中的展示范围。</p>
            </div>
          </div>
          <div class="si-privacy-grid">
            <label class="si-line si-row-rich">
              <span class="si-row-text">
                <b>隐藏用户名</b>
                <small>在总览与站点列表中隐藏各站账号名</small>
              </span>
              <input v-model="form.hide_username" type="checkbox" />
            </label>
            <label class="si-line si-row-rich">
              <span class="si-row-text">
                <b>隐私模式</b>
                <small>隐藏站点名称、图标与个人资料，适合投屏或截图分享</small>
              </span>
              <input v-model="form.privacy" type="checkbox" />
            </label>
          </div>
        </section>

        <section class="si-card si-bcard si-span-12 si-bcard--purple si-metrics-card">
          <div class="si-card-head si-card-head--split">
            <div class="si-card-head-main">
              <div class="si-icon-tile si-tile-purple">
                <svg viewBox="0 0 24 24"><path d="M4 19V5M4 19h16M8 15l4-5 3 3 4-6" /></svg>
              </div>
              <div>
                <h2>首页指标 · {{ form.metrics.length }} 项</h2>
                <p>拖动排序，点击 × 移除；顺序同步到总览顶部指标卡。</p>
              </div>
            </div>
            <button
              type="button"
              class="si-btn si-btn-ghost si-metrics-toggle"
              :aria-expanded="metricsOpen"
              @click="metricsOpen = !metricsOpen"
            >
              {{ metricsOpen ? '收起' : '调整指标' }}
            </button>
          </div>
          <div class="si-metric-chips">
            <span v-for="(k, i) in form.metrics" :key="k" class="si-metric-chip">
              <i :class="`d${i % 4}`"></i>{{ labels[k] }}
              <button
                v-if="i > 0"
                type="button"
                class="si-chip-move"
                :aria-label="`上移 ${labels[k]}`"
                @click="form.metrics = move(form.metrics, i)"
              >
                ↑
              </button>
              <button
                type="button"
                class="si-chip-remove"
                :disabled="form.metrics.length === 1"
                :aria-label="`移除 ${labels[k]}`"
                @click="removeMetric(k)"
              >
                ×
              </button>
            </span>
            <button type="button" class="si-metric-add" @click="metricsOpen = !metricsOpen">
              ＋ 添加指标
            </button>
          </div>
          <div v-if="metricsOpen" class="si-metric-picker-panel">
            <button
              v-for="k in availableMetrics"
              :key="k"
              type="button"
              class="si-metric-option"
              @click="addMetric(k)"
            >
              ＋ {{ labels[k] }}
            </button>
            <span v-if="!availableMetrics.length" class="si-muted tiny">已添加全部指标</span>
          </div>
        </section>
      </div>

      <div v-show="tab === '统计范围'" data-settings-tab="scope" class="si-bento">
        <section class="si-card si-bcard si-span-12 si-bcard--green">
          <div class="si-card-head">
            <div class="si-icon-tile">
              <svg viewBox="0 0 24 24">
                <path d="M4 6h16M7 12h10M10 18h4" />
              </svg>
            </div>
            <div>
              <h2>刷新与代理</h2>
              <p>控制后台自动刷新频率与网络请求代理方式。</p>
            </div>
          </div>
          <label class="si-line"
            >自动刷新间隔（分钟）<input
              v-model.number="form.refresh_interval_minutes"
              name="refresh_interval_minutes"
              type="number"
              min="1"
              max="1440"
              required
          /></label>
          <p class="si-muted">
            后台定时刷新站点数据的间隔，默认 60
            分钟；插件启用后按该间隔自动刷新（与定时报告开关无关），手动刷新不受限制。
          </p>
          <p v-if="intervalError" role="alert" class="si-neg">{{ intervalError }}</p>
          <label class="si-line"
            >使用系统代理<input
              v-model="form.use_system_proxy"
              name="use_system_proxy"
              type="checkbox"
          /></label>
          <p class="si-muted">
            默认关闭；开启后插件的站点页面与 API 请求统一使用 MoviePilot
            系统代理。关闭时仅在站点管理中为该站点启用代理时使用系统代理。
          </p>
        </section>
        <section class="si-card si-bcard si-span-12 si-bcard--teal">
          <div class="si-card-head">
            <div class="si-icon-tile si-tile-teal">
              <svg viewBox="0 0 24 24">
                <path d="M4 6h16M7 12h10M10 18h4" />
              </svg>
            </div>
            <div>
              <h2>站点范围</h2>
              <p>可逐站排除、分组和调整顺序。单站分享率留空时沿用全局设置。</p>
            </div>
          </div>
          <p v-if="error" role="alert">站点列表读取失败，原有范围将保留。</p>
          <div class="si-scope-list">
            <details v-for="(id, i) in sorted" :key="id">
              <summary>
                <SiteIcon v-if="!form.privacy && byId.has(id)" :site="byId.get(id)!" small />
                {{ form.privacy ? `站点 ${i + 1}` : byId.get(id)?.name }} ·
                {{ form.excluded.includes(id) ? '已排除' : '统计中' }}
              </summary>
              <label class="si-line"
                >排除该站<input v-model="form.excluded" type="checkbox" :value="id" /></label
              ><label v-if="!form.privacy" class="si-line"
                >分组<input
                  v-model.trim="form.groups[id]"
                  type="text"
                  maxlength="24"
                  placeholder="未分组" /></label
              ><label class="si-line"
                >最低分享率<input
                  v-model.number="form.ratios[id]"
                  type="number"
                  step="0.01"
                  min="0"
                  placeholder="默认" /></label
              ><button
                v-if="i"
                type="button"
                class="si-link-btn"
                @click="form.order = move(sorted, i)"
              >
                上移一位
              </button>
            </details>
          </div>
        </section>
      </div>

      <div v-show="tab === '站点监护'" data-settings-tab="monitor" class="si-bento">
        <section class="si-card si-bcard si-bcard--green">
          <div class="si-card-head">
            <div class="si-icon-tile">
              <svg viewBox="0 0 24 24">
                <path d="M12 3 4 6v6c0 4.5 3.4 7.7 8 9 4.6-1.3 8-4.5 8-9V6l-8-3Z" />
                <path d="m9 12 2 2 4-4" />
              </svg>
            </div>
            <div>
              <h2>站点监护</h2>
              <p>
                从 savept.icu
                读取站点存活状态、开站与站庆信息，显示在站点卡片与详情中；仅展示站点公开信息。
              </p>
            </div>
          </div>
          <label class="si-line"
            >启用站点监护<input
              v-model="form.monitor_enabled"
              name="monitor_enabled"
              type="checkbox"
          /></label>
          <label class="si-line"
            >数据源地址<input
              v-model.trim="form.monitor_url"
              name="monitor_url"
              type="url"
              autocomplete="off"
              maxlength="200"
              placeholder="https://savept.icu/"
              :disabled="!form.monitor_enabled"
              @input="monitorError = ''"
          /></label>
          <label class="si-line"
            >刷新间隔（小时）<input
              v-model.number="form.monitor_interval_hours"
              name="monitor_interval_hours"
              type="number"
              min="1"
              max="168"
              step="1"
              required
              :disabled="!form.monitor_enabled"
              @input="monitorError = ''"
          /></label>
          <p class="si-muted">
            默认每 12
            小时抓取一次：每次后台定时刷新站点数据时顺带检查是否到期，到期则异步抓取（不阻塞站点刷新）；也可随时手动刷新。抓取失败会保留上次结果并标注原因。
          </p>
          <p v-if="monitorError" role="alert" class="si-neg">{{ monitorError }}</p>
        </section>
        <section class="si-card si-bcard si-bcard--teal">
          <div class="si-card-head">
            <div class="si-icon-tile si-tile-teal">
              <svg viewBox="0 0 24 24">
                <path d="M12 3 4 6v6c0 4.5 3.4 7.7 8 9 4.6-1.3 8-4.5 8-9V6l-8-3Z" />
              </svg>
            </div>
            <div>
              <h2>同步状态</h2>
              <p>查看最近一次监护数据抓取结果与匹配站点数。</p>
            </div>
          </div>
          <div class="si-monitor-status">
            <div class="si-stat-list">
              <div>
                <span>上次更新</span>
                <b>{{ monitorMeta?.fetched_at || '—' }}</b>
              </div>
              <div>
                <span>匹配站点</span>
                <b>{{ monitorMeta ? `${monitorMeta.matched} / ${monitorMeta.total} 站` : '—' }}</b>
              </div>
              <div>
                <span>当前状态</span>
                <b
                  :class="
                    monitorMeta?.enabled === false
                      ? 'muted'
                      : monitorMeta?.warning
                        ? 'warn'
                        : monitorMeta?.fetched_at
                          ? 'ok'
                          : 'muted'
                  "
                  >{{
                    monitorMeta?.enabled === false
                      ? '未启用'
                      : monitorMeta?.warning
                        ? '有警告'
                        : monitorMeta?.fetched_at
                          ? '正常'
                          : '待获取'
                  }}</b
                >
              </div>
            </div>
            <p v-if="monitorMeta?.enabled === false" class="si-muted">站点监护未启用。</p>
            <p v-else-if="monitorMeta?.warning" class="si-muted">{{ monitorMeta.warning }}</p>
            <p v-else-if="!monitorMeta?.fetched_at" class="si-muted">尚未获取站点监护数据。</p>
            <p class="si-muted">数据来自 savept.icu，抓取失败时会保留上次结果并标注原因。</p>
            <button
              type="button"
              class="si-btn si-btn-ghost si-monitor-refresh"
              :disabled="monitorBusy || saving"
              @click="refreshMonitor"
            >
              {{ monitorBusy ? '正在刷新…' : '立即刷新监护数据' }}
            </button>
            <p v-if="monitorNote" role="status" class="si-muted">{{ monitorNote }}</p>
          </div>
        </section>
      </div>

      <div v-show="tab === '站点保号'" data-settings-tab="retention" class="si-bento">
        <RetentionSettings
          ref="retentionSettings"
          class="si-span-12"
          :config="form"
          :sites="sorted.map((id) => byId.get(id)!)"
          :failed="error"
        />
      </div>

      <div v-show="tab === '自动签到'" data-settings-tab="signin" class="si-bento">
        <section class="si-card si-bcard si-span-12 si-bcard--green">
          <div class="si-card-head">
            <div class="si-icon-tile">
              <svg viewBox="0 0 24 24">
                <rect x="4" y="5" width="16" height="15" rx="3" />
                <path d="M8 3v4M16 3v4M4 10h16m-11 4 2 2 4-4" />
              </svg>
            </div>
            <div>
              <h2>签到任务</h2>
              <p>
                自动执行站点签到或模拟登录。每天首次全量执行，其余任务仅重试未确认登录或命中重试关键词的站点。
              </p>
            </div>
          </div>
          <div class="si-signin-task-grid">
            <div class="si-signin-col">
              <label class="si-line"
                >启用自动签到<input
                  v-model="form.signin_enabled"
                  name="signin_enabled"
                  type="checkbox"
              /></label>
              <label class="si-line"
                >发送签到通知<input
                  v-model="form.signin_notify"
                  name="signin_notify"
                  type="checkbox"
              /></label>
              <label class="si-line"
                >队列数量<input
                  v-model.number="form.signin_queue_cnt"
                  name="signin_queue_cnt"
                  type="number"
                  min="1"
                  max="20"
                  required
              /></label>
              <label class="si-line"
                >重试关键词<input
                  v-model.trim="form.signin_retry_keyword"
                  name="signin_retry_keyword"
                  type="text"
                  maxlength="80"
                  placeholder="错误|失败"
                  :aria-invalid="!!retryError"
                  @input="retryError = ''"
              /></label>
              <p v-if="retryError" role="alert" class="si-neg">{{ retryError }}</p>
            </div>
            <div class="si-signin-col">
              <label class="si-line"
                >执行周期<input
                  v-model.trim="form.signin_cron"
                  name="signin_cron"
                  type="text"
                  autocomplete="off"
                  maxlength="160"
                  placeholder="留空随机，或 2.3/9-23、0 9 * * *"
              /></label>
              <p class="si-muted">
                支持 5 位 cron 表达式、间隔小时（如 2.3/9-23 表示 9–23 点之间每 2.3
                小时执行一次）；留空时每天 9–23 点随机执行 2 次。
              </p>
              <label class="si-line"
                >自动优选阈值<input
                  v-model.number="form.signin_auto_cf"
                  name="signin_auto_cf"
                  type="number"
                  min="0"
                  max="100"
              /></label>
              <p class="si-muted">
                自动优选：0 关闭；命中重试关键词的站点数达到阈值时发送 Cloudflare IP
                优选事件（需安装对应插件）。
              </p>
            </div>
          </div>
        </section>
        <section class="si-card si-bcard si-signin-config si-bcard--teal">
          <div class="si-card-head">
            <div class="si-icon-tile si-tile-teal">
              <svg viewBox="0 0 24 24">
                <rect x="4" y="5" width="16" height="15" rx="3" />
                <path d="M8 3v4M16 3v4M4 10h16m-11 4 2 2 4-4" />
              </svg>
            </div>
            <div>
              <h2>签到站点</h2>
              <p>选择需要执行签到的站点，可按全选 / 反选快速调整。</p>
            </div>
          </div>
          <div class="si-line si-signin-all">
            <input
              type="checkbox"
              aria-label="全部签到站点（自动包含后续新增站点）"
              :checked="form.signin_sites.includes('all')"
              @change="toggleSigninAll('signin_sites', $event)"
            />
            <div class="si-signin-bulk" role="group" aria-label="签到站点批量选择">
              <button
                type="button"
                :disabled="form.signin_sites.includes('all')"
                @click="selectAllSignin('signin_sites')"
              >
                全选
              </button>
              <button
                type="button"
                :disabled="form.signin_sites.includes('all')"
                @click="invertSignin('signin_sites')"
              >
                反选
              </button>
            </div>
            <span class="si-signin-all-label">全部站点（自动包含后续新增站点）</span>
          </div>
          <div
            class="si-signin-site-grid"
            :class="{ 'si-signin-site-disabled': form.signin_sites.includes('all') }"
          >
            <label v-for="id in sorted" :key="id" :title="byId.get(id)?.name || id"
              ><input
                type="checkbox"
                :checked="form.signin_sites.includes('all') || form.signin_sites.includes(id)"
                :disabled="form.signin_sites.includes('all')"
                @change="toggleSigninSite('signin_sites', id, $event)"
              />{{ byId.get(id)?.name || id }}</label
            >
          </div>
        </section>
        <section class="si-card si-bcard si-signin-config si-bcard--purple">
          <div class="si-card-head">
            <div class="si-icon-tile si-tile-purple">
              <svg viewBox="0 0 24 24">
                <rect x="4" y="5" width="16" height="15" rx="3" />
                <path d="M8 3v4M16 3v4M4 10h16" />
              </svg>
            </div>
            <div>
              <h2>模拟登录站点</h2>
              <p>选择仅模拟登录、不执行签到的站点。</p>
            </div>
          </div>
          <div class="si-line si-signin-all">
            <input
              type="checkbox"
              aria-label="全部模拟登录站点（自动包含后续新增站点）"
              :checked="form.signin_login_sites.includes('all')"
              @change="toggleSigninAll('signin_login_sites', $event)"
            />
            <div class="si-signin-bulk" role="group" aria-label="模拟登录站点批量选择">
              <button
                type="button"
                :disabled="form.signin_login_sites.includes('all')"
                @click="selectAllSignin('signin_login_sites')"
              >
                全选
              </button>
              <button
                type="button"
                :disabled="form.signin_login_sites.includes('all')"
                @click="invertSignin('signin_login_sites')"
              >
                反选
              </button>
            </div>
            <span class="si-signin-all-label">全部站点（自动包含后续新增站点）</span>
          </div>
          <div
            class="si-signin-site-grid"
            :class="{ 'si-signin-site-disabled': form.signin_login_sites.includes('all') }"
          >
            <label v-for="id in sorted" :key="id" :title="byId.get(id)?.name || id"
              ><input
                type="checkbox"
                :checked="
                  form.signin_login_sites.includes('all') || form.signin_login_sites.includes(id)
                "
                :disabled="form.signin_login_sites.includes('all')"
                @change="toggleSigninSite('signin_login_sites', id, $event)"
              />{{ byId.get(id)?.name || id }}</label
            >
          </div>
        </section>
        <section class="si-card si-bcard si-span-12 si-bcard--teal si-bcard-note">
          <p class="si-muted">若同时启用旧版 AutoSignIn 插件，请关闭其中一个，避免重复签到。</p>
        </section>
      </div>

      <div
        v-show="tab === '统计报告'"
        data-settings-tab="reports"
        class="si-bento si-bento--split si-report-sections"
      >
        <section class="si-card si-bcard si-bento-main si-bcard--green">
          <div class="si-card-head">
            <div class="si-icon-tile">
              <svg viewBox="0 0 24 24"><path d="M5 20V10M12 20V4M19 20v-7" /></svg>
            </div>
            <div>
              <h2>定时报告</h2>
              <p>
                按报告发送时间推送日报、周报、月报与异常提醒；以下开关仅作用于定时报告，不影响保号提醒与站庆提醒。
              </p>
            </div>
          </div>
          <label v-for="(label, k) in options" :key="k" class="si-line"
            >{{ label }}<input v-model="form[k]" type="checkbox"
          /></label>
          <label class="si-line"
            >报告发送时间（定时表达式）<input
              v-model="form.cron"
              type="text"
              name="cron"
              autocomplete="off"
              maxlength="160"
              placeholder="0 */12 * * *"
              :required="form.enabled && form.notify"
              :aria-invalid="!!cronError"
              @input="cronError = ''"
          /></label>
          <p class="si-muted">
            分 时 日 月 星期 · 默认每 12
            小时发送一次（00:00、12:00），控制日报/周报/月报与异常提醒的发送时间。
          </p>
          <p v-if="form.weekly || form.monthly" class="si-muted">
            周报仅在周一触发，月报仅在每月首日触发。请让表达式覆盖对应日期。
          </p>
          <p v-if="cronError" role="alert" class="si-neg">{{ cronError }}</p>
          <label class="si-line"
            >排行数量<input v-model.number="form.top_n" required type="number" min="1" max="20"
          /></label>
          <p class="si-muted">通知渠道跟随 MoviePilot 的「插件」消息设置。</p>
        </section>
        <section class="si-card si-bcard si-bento-side1 si-anniversary-config si-bcard--purple">
          <div class="si-card-head">
            <div class="si-icon-tile si-tile-purple">
              <svg viewBox="0 0 24 24">
                <path d="M4 8h16v11a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V8Z" />
                <path
                  d="M2 8h20v-2a2 2 0 0 0-2-2H4a2 2 0 0 0-2 2v2ZM12 4v17M12 8c-1.5-3-5-3-5-1s3 2 5 1Zm0 0c1.5-3 5-3 5-1s-3 2-5 1Z"
                />
              </svg>
            </div>
            <div>
              <h2>站庆倒计时提醒</h2>
              <p>
                独立于定时报告：按下方站庆提醒时间检查站点监护中的开站日期，站庆剩余天数不超过设定值时发送通知。
              </p>
            </div>
          </div>
          <label class="si-line"
            >发送站庆提醒<input
              v-model="form.anniversary_notify"
              name="anniversary_notify"
              type="checkbox"
          /></label>
          <label class="si-line"
            >提前天数<input
              v-model.number="form.anniversary_days"
              name="anniversary_days"
              type="number"
              min="1"
              max="365"
              step="1"
              required
              :disabled="!form.anniversary_notify"
              @input="anniversaryError = ''"
          /></label>
          <label class="si-line"
            >站庆提醒时间（定时表达式）<input
              v-model.trim="form.anniversary_cron"
              name="anniversary_cron"
              type="text"
              autocomplete="off"
              maxlength="160"
              placeholder="0 9 * * *"
              :disabled="!form.anniversary_notify"
              :required="form.anniversary_notify"
              :aria-invalid="!!anniversaryCronError"
              @input="anniversaryCronError = ''"
          /></label>
          <p class="si-muted">
            分 时 日 月 星期 · 默认每天 09:00（0 9 * * *
            ）；站庆剩余天数不超过设定值（含当天）时发送，默认提前 7 天，可手动填写 1 至 365
            天；同一天只发送一次，需启用站点监护。
          </p>
          <p v-if="anniversaryError" role="alert" class="si-neg">{{ anniversaryError }}</p>
          <p v-if="anniversaryCronError" role="alert" class="si-neg">
            {{ anniversaryCronError }}
          </p>
        </section>
        <section class="si-card si-bcard si-bento-side2 si-diagnose-config si-bcard--teal">
          <div class="si-card-head">
            <div class="si-icon-tile si-tile-teal">
              <svg viewBox="0 0 24 24">
                <path d="M3 12h4l2.5-7 5 14 2.5-7H21" />
              </svg>
            </div>
            <div>
              <h2>系统健康检查</h2>
              <p>定期检查宿主模块与常用网络服务连通性，仅在发现异常时发送通知。</p>
            </div>
          </div>
          <label class="si-line"
            >自动健康检查<input
              v-model="form.diagnose_enabled"
              name="diagnose_enabled"
              type="checkbox"
          /></label>
          <label class="si-line"
            >检查间隔（分钟）<input
              v-model.number="form.diagnose_interval_minutes"
              name="diagnose_interval_minutes"
              type="number"
              min="1"
              max="1440"
              step="1"
              required
              :disabled="!form.diagnose_enabled"
              @input="diagnoseError = ''"
          /></label>
          <label class="si-line"
            >异常时发送通知<input
              v-model="form.diagnose_notify"
              name="diagnose_notify"
              type="checkbox"
              :disabled="!form.diagnose_enabled"
          /></label>
          <p class="si-muted">
            启用后默认每 60 分钟自动检查宿主模块与常用网络服务连通性，可手动填写 1 至 1440
            分钟；仅在发现异常时发送通知。
          </p>
          <p v-if="diagnoseError" role="alert" class="si-neg">{{ diagnoseError }}</p>
        </section>
      </div>

      <div v-show="tab === '异常阈值'" data-settings-tab="thresholds" class="si-bento">
        <section class="si-card si-bcard si-span-12 si-bcard--green">
          <div class="si-card-head">
            <div class="si-icon-tile">
              <svg viewBox="0 0 24 24">
                <path d="M4 7h10M18 7h2M4 17h2M10 17h10" />
                <circle cx="16" cy="7" r="2" />
                <circle cx="8" cy="17" r="2" />
              </svg>
            </div>
            <div>
              <h2>异常阈值</h2>
              <p>设为 0 关闭对应检查。</p>
            </div>
          </div>
          <div class="si-threshold-grid">
            <label v-for="(label, k) in thresholds" :key="k" class="si-line"
              >{{ label
              }}<input
                v-model.number="form[k]"
                required
                type="number"
                min="0"
                :max="k === 'drop_percent' ? 100 : undefined"
                :step="k === 'min_ratio' ? 0.01 : 1"
            /></label>
          </div>
        </section>
      </div>

      <footer class="si-save-dock">
        <span class="si-dock-dirty" :class="{ active: dirtyCount > 0 }"
          ><i></i>{{ dirtyLabel }}</span
        >
        <span class="si-dock-sep"></span>
        <button
          type="button"
          class="si-btn si-btn-ghost"
          :disabled="!dirtyCount || saving"
          @click="resetForm"
        >
          撤销
        </button>
        <button
          type="submit"
          class="si-btn si-btn-primary si-save"
          :disabled="saving || validating"
        >
          {{ validating ? '正在校验…' : saving ? '正在保存…' : '保存设置' }}
        </button>
      </footer>
    </form>
  </div>
</template>
<style scoped>
.si-main.si-settings {
  max-width: 1180px;
  display: grid;
  gap: 12px;
  padding-bottom: 92px;
}
.si-settings-head {
  position: sticky;
  top: var(--si-top);
  z-index: 6;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 12px 10px 16px;
  border-radius: 22px;
}
.si-settings .si-settings-head {
  background: linear-gradient(135deg, var(--glass-hi, transparent), transparent 60%),
    var(--glass-strong, var(--card));
}
.si-brand {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 14.5px;
  font-weight: 760;
  letter-spacing: -0.03em;
  flex: none;
  line-height: 1.2;
}
.si-brand img {
  width: 28px;
  height: 28px;
  border-radius: 8px;
  box-shadow: 0 5px 14px #003c3329;
}
.si-brand small {
  display: block;
  font-size: 9px;
  font-weight: 600;
  letter-spacing: 0.14em;
  color: var(--muted);
  text-transform: uppercase;
}
.si-head-divider {
  width: 1px;
  height: 22px;
  background: var(--sep);
  flex: none;
}
.si-settings-head .si-settings-tabs {
  flex: 1;
  min-width: 0;
  display: flex;
  gap: 3px;
  padding: 3px;
  border-radius: 999px;
  background: color-mix(in srgb, var(--track) 82%, transparent);
  overflow-x: auto;
  scrollbar-width: none;
}
.si-settings-head .si-settings-tabs::-webkit-scrollbar {
  display: none;
}
.si-settings-head .si-settings-tabs button {
  flex: none;
  height: 30px;
  padding: 0 11px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 600;
  color: var(--muted);
  white-space: nowrap;
}
.si-settings-head .si-settings-tabs button[aria-pressed='true'] {
  background: linear-gradient(135deg, var(--blue), var(--teal));
  color: #fff;
  box-shadow: 0 5px 14px #006d6024;
}
html[data-theme='dark'] .si-settings-head .si-settings-tabs button[aria-pressed='true'] {
  color: #082018;
}
.si-settings-actions {
  display: flex;
  align-items: center;
  gap: 7px;
  flex: none;
  margin-left: auto;
}
.si-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  height: 32px;
  padding: 0 13px;
  border-radius: 999px;
  border: 0;
  font-size: 12px;
  font-weight: 650;
  cursor: pointer;
  white-space: nowrap;
}
.si-btn-primary {
  background: linear-gradient(135deg, var(--blue), var(--teal));
  color: #fff;
  box-shadow: 0 7px 18px #006d6026;
}
html[data-theme='dark'] .si-btn-primary {
  color: #082018;
}
.si-btn-ghost {
  background: color-mix(in srgb, var(--card) 72%, transparent);
  color: var(--text);
  border: 1px solid var(--glass-line, var(--sep));
  box-shadow: inset 0 1px 0 var(--glass-glint, transparent);
}
.si-btn:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}
.si-hero {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 16px;
  padding: 4px 2px 0;
}
.si-eyebrow {
  font-size: 10px;
  font-weight: 700;
  letter-spacing: 0.18em;
  text-transform: uppercase;
  color: var(--blue);
}
.si-hero h1 {
  margin: 1px 0 2px;
  font-size: 24px;
  line-height: 1.15;
  font-weight: 760;
  letter-spacing: -0.04em;
}
.si-hero p {
  margin: 0;
  color: var(--muted);
  font-size: 12px;
  max-width: 620px;
}
.si-hero-step {
  display: flex;
  align-items: center;
  gap: 7px;
  color: var(--muted);
  font-size: 11.5px;
  font-variant-numeric: tabular-nums;
  flex: none;
  padding-bottom: 2px;
}
.si-hero-step b {
  font-size: 22px;
  font-weight: 760;
  letter-spacing: -0.04em;
  color: var(--text);
  line-height: 1;
}
.si-hero-bars {
  display: flex;
  gap: 3px;
  margin-left: 5px;
}
.si-hero-bars i {
  width: 9px;
  height: 4px;
  border-radius: 4px;
  background: color-mix(in srgb, var(--track) 85%, var(--muted));
}
.si-hero-bars i.on {
  width: 20px;
  background: linear-gradient(135deg, var(--blue), var(--teal));
}
.si-bento {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
  min-width: 0;
  align-items: stretch;
}
.si-bento--split {
  grid-template-columns: minmax(0, 1.1fr) minmax(0, 1fr);
}
.si-bento-main {
  grid-column: 1;
  grid-row: 1 / span 2;
}
.si-bento-side1 {
  grid-column: 2;
  grid-row: 1;
}
.si-bento-side2 {
  grid-column: 2;
  grid-row: 2;
}
.si-bento-wide,
.si-span-12 {
  grid-column: 1/-1;
}
.si-signin-task-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0 24px;
  align-items: start;
}
.si-signin-col .si-line:first-of-type {
  border-top: 0;
}
.si-bcard {
  position: relative;
  overflow: hidden;
  border-radius: 20px;
  padding: 14px 16px;
  display: grid;
  gap: 7px;
  align-content: start;
  min-width: 0;
}
.si-bcard::before {
  content: '';
  position: absolute;
  right: -70px;
  top: -90px;
  width: 200px;
  height: 200px;
  border-radius: 50%;
  background: radial-gradient(circle, var(--orb, #23b69d33), transparent 68%);
  pointer-events: none;
}
.si-bcard > * {
  position: relative;
  z-index: 1;
}
.si-bcard--green {
  --orb: #23b69d40;
}
.si-bcard--purple {
  --orb: #7850b340;
}
.si-bcard--teal {
  --orb: #46cedc3d;
}
.si-bcard-note {
  padding: 9px 14px;
}
.si-bcard-note p {
  margin: 0;
}
.si-bcard .si-line {
  min-height: 0;
  padding: 7px 0;
  gap: 10px;
  font-size: 13px;
  border-top-color: color-mix(in srgb, var(--sep) 66%, transparent);
}
.si-bcard .si-line:first-of-type {
  border-top: 0;
}
.si-bcard .si-muted {
  font-size: 11.5px;
  line-height: 1.45;
  margin: 2px 0;
}
.si-card-head {
  display: flex;
  align-items: flex-start;
  gap: 9px;
}
.si-card-head--split {
  justify-content: space-between;
  gap: 12px;
}
.si-card-head-main {
  display: flex;
  align-items: flex-start;
  gap: 9px;
  min-width: 0;
}
.si-icon-tile {
  display: grid;
  place-items: center;
  width: 30px;
  height: 30px;
  border-radius: 10px;
  background: var(--tint);
  color: var(--blue);
  flex: none;
}
.si-icon-tile svg {
  width: 15px;
  height: 15px;
  fill: none;
  stroke: currentColor;
  stroke-width: 1.8;
  stroke-linecap: round;
  stroke-linejoin: round;
}
.si-tile-green {
  background: color-mix(in srgb, var(--green) 14%, transparent);
  color: var(--green);
}
.si-tile-purple {
  background: color-mix(in srgb, var(--purple) 14%, transparent);
  color: var(--purple);
}
.si-tile-teal {
  background: color-mix(in srgb, var(--teal) 14%, transparent);
  color: var(--teal);
}
.si-card-head h2 {
  margin: 0 0 1px;
  font-size: 14px;
  font-weight: 700;
  letter-spacing: -0.02em;
}
.si-card-head p {
  margin: 0;
  font-size: 11px;
  line-height: 1.4;
  color: var(--muted);
}
.si-theme-options {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 7px;
}
.si-option-tile {
  display: grid;
  justify-items: center;
  gap: 3px;
  padding: 11px 8px 9px;
  border-radius: 14px;
  border: 1px solid color-mix(in srgb, var(--sep) 72%, transparent);
  background: color-mix(in srgb, var(--card) 42%, transparent);
  color: var(--muted);
  font: inherit;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
}
.si-option-tile svg {
  width: 20px;
  height: 20px;
  fill: none;
  stroke: currentColor;
  stroke-width: 1.7;
  stroke-linecap: round;
  stroke-linejoin: round;
}
.si-option-tile small {
  font-size: 10px;
  font-weight: 500;
  opacity: 0.85;
}
.si-option-tile.active {
  color: var(--blue);
  border-color: color-mix(in srgb, var(--blue) 40%, transparent);
  background: linear-gradient(
    150deg,
    color-mix(in srgb, var(--tint) 92%, transparent),
    color-mix(in srgb, var(--tint) 26%, transparent)
  );
  box-shadow:
    inset 0 0 0 1px color-mix(in srgb, var(--blue) 14%, transparent),
    0 6px 16px #006d6014;
}
.si-period-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 6px;
}
.si-period {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  padding: 8px 10px;
  border-radius: 12px;
  border: 1px solid color-mix(in srgb, var(--sep) 72%, transparent);
  background: color-mix(in srgb, var(--card) 42%, transparent);
  color: var(--text);
  font: inherit;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
}
.si-period small {
  font-size: 10px;
  font-weight: 500;
  color: var(--muted);
}
.si-period.active {
  background: linear-gradient(116deg, #8ee1c5ed 0%, #b0edabf2 53%, #e1f5a8e8);
  color: #101d20;
  border-color: transparent;
  box-shadow: 0 6px 16px #4d8b6a26;
}
.si-period.active small {
  color: #2d5145;
}
html[data-theme='dark'] .si-period.active {
  background: linear-gradient(116deg, #234b42, #2f5a44 55%, #3d5a37);
  color: #e7fff2;
}
html[data-theme='dark'] .si-period.active small {
  color: #b9dccb;
}
.si-privacy-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0 24px;
}
.si-privacy-grid .si-line:first-of-type {
  border-top: 0;
}
.si-row-rich {
  gap: 12px;
}
.si-row-text {
  display: grid;
  gap: 1px;
  min-width: 0;
}
.si-row-text b {
  font-size: 12.5px;
  font-weight: 640;
}
.si-row-text small {
  font-size: 11px;
  color: var(--muted);
}
.si-row-rich input[type='checkbox'] {
  flex: none;
}
.si-metrics-card {
  padding-bottom: 12px;
}
.si-metrics-toggle {
  height: 28px;
  padding: 0 11px;
  font-size: 11.5px;
}
.si-metric-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.si-metric-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 30px;
  padding: 0 5px 0 10px;
  border-radius: 10px;
  background: color-mix(in srgb, var(--card) 72%, transparent);
  border: 1px solid var(--glass-line, var(--sep));
  box-shadow: inset 0 1px 0 var(--glass-glint, transparent);
  font-size: 12px;
  font-weight: 600;
}
.si-metric-chip i {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: linear-gradient(135deg, #23b69d, #8ee1c5);
}
.si-metric-chip i.d1 {
  background: linear-gradient(135deg, #6f8ff0, #b0a4e8);
}
.si-metric-chip i.d2 {
  background: linear-gradient(135deg, #008995, #46cedc);
}
.si-metric-chip i.d3 {
  background: linear-gradient(135deg, #7850b3, #c1a5fc);
}
.si-chip-move,
.si-chip-remove {
  display: grid;
  place-items: center;
  width: 19px;
  height: 19px;
  border-radius: 50%;
  background: color-mix(in srgb, var(--track) 70%, transparent);
  color: var(--muted);
  font-size: 11px;
  line-height: 1;
}
.si-chip-remove:disabled {
  opacity: 0.35;
}
.si-metric-add,
.si-metric-option {
  display: inline-flex;
  align-items: center;
  height: 30px;
  padding: 0 11px;
  border-radius: 10px;
  border: 1px dashed color-mix(in srgb, var(--sep) 80%, var(--muted));
  background: transparent;
  color: var(--muted);
  font: inherit;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
}
.si-metric-picker-panel {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  padding-top: 7px;
  border-top: 1px dashed color-mix(in srgb, var(--sep) 78%, transparent);
}
.si-metric-option:hover {
  color: var(--blue);
  border-color: color-mix(in srgb, var(--blue) 42%, transparent);
  background: color-mix(in srgb, var(--tint) 55%, transparent);
}
.si-link-btn {
  color: var(--blue);
  font: inherit;
  font-size: 12px;
  font-weight: 600;
}
.si-scope-list {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(230px, 1fr));
  gap: 7px;
  max-height: 360px;
  overflow: auto;
  padding-right: 2px;
}
.si-scope-list details {
  border: 1px solid color-mix(in srgb, var(--sep) 72%, transparent);
  border-radius: 12px;
  padding: 8px 10px;
  background: color-mix(in srgb, var(--card) 42%, transparent);
}
.si-scope-list summary {
  color: var(--text);
  font-size: 12px;
  font-weight: 600;
  display: flex;
  align-items: center;
  gap: 6px;
}
.si-scope-list details[open] summary {
  margin-bottom: 2px;
}
.si-scope-list .si-line {
  padding: 5px 0;
  font-size: 12px;
}
.si-monitor-status {
  display: grid;
  gap: 8px;
  justify-items: start;
}
.si-monitor-status p {
  margin: 0;
}
.si-stat-list {
  display: grid;
  gap: 0;
  width: 100%;
}
.si-stat-list > div {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 8px 0;
  border-top: 1px solid color-mix(in srgb, var(--sep) 66%, transparent);
  font-size: 12.5px;
}
.si-stat-list > div:first-child {
  border-top: 0;
}
.si-stat-list span {
  color: var(--muted);
}
.si-stat-list b {
  font-weight: 650;
  font-variant-numeric: tabular-nums;
}
.si-stat-list b.ok {
  color: var(--green);
}
.si-stat-list b.warn {
  color: var(--orange);
}
.si-stat-list b.muted {
  color: var(--muted);
}
.si-monitor-refresh {
  margin-top: 2px;
}
.si-threshold-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0 20px;
}
.si-signin-config {
  margin-top: 0;
}
.si-signin-config h3 {
  display: none;
}
.si-signin-all {
  flex-wrap: wrap;
  row-gap: 5px;
  padding: 6px 0 !important;
}
.si-signin-all > input[type='checkbox'] {
  flex: none;
}
.si-signin-bulk {
  display: flex;
  align-items: center;
  gap: 5px;
  margin-right: auto;
}
.si-signin-bulk button {
  padding: 3px 9px;
  border-radius: 999px;
  border: 1px solid var(--sep);
  background: var(--track);
  color: var(--text);
  font-size: 11px;
  line-height: 1.4;
  cursor: pointer;
}
.si-signin-bulk button:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}
.si-signin-all-label {
  margin-left: auto;
  font-size: 11px;
  color: var(--muted);
}
.si-signin-site-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(108px, 1fr));
  grid-auto-rows: 24px;
  align-content: start;
  gap: 5px 8px;
  max-height: 288px;
  overflow: auto;
  margin-top: 2px;
  padding: 10px;
  border: 1px solid var(--sep);
  border-radius: 12px;
  background: color-mix(in srgb, var(--track) 62%, transparent);
}
.si-signin-site-grid label {
  display: flex;
  align-items: center;
  gap: 6px;
  height: 24px;
  line-height: 24px;
  font-size: 13px;
  min-width: 0;
  cursor: pointer;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.si-signin-site-grid input[type='checkbox'] {
  flex: none;
  appearance: auto;
  width: 14px;
  height: 14px;
  margin: 0;
  border-radius: 3px;
  background: transparent;
  accent-color: var(--blue);
  cursor: pointer;
}
.si-signin-site-grid input[type='checkbox']::before {
  display: none;
}
.si-signin-site-grid input[type='checkbox']:checked {
  background: transparent;
}
.si-signin-site-disabled {
  opacity: 0.55;
}
.si-report-sections {
  grid-template-columns: minmax(0, 1.1fr) minmax(0, 1fr);
}
.si-save-dock {
  position: sticky;
  bottom: calc(10px + var(--mp-safe-bottom, 0px));
  z-index: 8;
  justify-self: center;
  width: max-content;
  max-width: 100%;
  margin-top: 2px;
  display: flex;
  align-items: center;
  gap: 9px;
  padding: 6px 7px 6px 14px;
  border-radius: 999px;
  background: var(--glass-strong, var(--card));
  border: 1px solid var(--glass-line, var(--sep));
  box-shadow:
    inset 0 1px 0 var(--glass-glint, transparent),
    0 16px 38px #08091922;
  -webkit-backdrop-filter: blur(24px) saturate(150%);
  backdrop-filter: blur(24px) saturate(150%);
  white-space: nowrap;
}
.si-dock-dirty {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 11.5px;
  color: var(--muted);
}
.si-dock-dirty i {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--green);
  box-shadow: 0 0 0 4px color-mix(in srgb, var(--green) 16%, transparent);
}
.si-dock-dirty.active i {
  background: var(--orange);
  box-shadow: 0 0 0 4px color-mix(in srgb, var(--orange) 16%, transparent);
}
.si-dock-sep {
  width: 1px;
  height: 18px;
  background: var(--sep);
}
.si-save-dock .si-btn {
  height: 30px;
  padding: 0 12px;
  font-size: 11.5px;
}
.si-save.si-save {
  position: static;
  padding: 0 14px;
  border-radius: 999px;
  font-size: 11.5px;
  box-shadow: 0 7px 18px #006d6026;
}
.si-bcard input:not([type='checkbox']),
.si-bcard select {
  width: min(50%, 220px);
  height: 32px;
  padding: 0 10px;
  border-radius: 9px;
  font-size: 12.5px;
  background: color-mix(in srgb, var(--track) 82%, transparent);
  border: 1px solid color-mix(in srgb, var(--sep) 70%, transparent);
}
.si-bcard .si-card-head + .si-line,
.si-bcard .si-card-head + .si-muted,
.si-bcard .si-card-head + p {
  margin-top: 0;
}
[data-settings-tab='retention'] > .si-card {
  border-radius: 20px;
  padding: 14px 16px;
}
[data-settings-tab='retention'] > .si-card > h2.si-heading {
  display: none;
}
@container insights (max-width: 900px) {
  .si-main.si-settings {
    padding-bottom: 86px;
  }
  .si-settings-head {
    flex-wrap: wrap;
    gap: 8px;
    padding: 10px;
  }
  .si-head-divider {
    display: none;
  }
  .si-settings-head .si-settings-tabs {
    order: 3;
    flex-basis: 100%;
  }
  .si-settings-actions {
    margin-left: auto;
  }
  .si-hero {
    padding: 4px 2px 0;
  }
  .si-hero h1 {
    font-size: 22px;
  }
  .si-hero-step {
    display: none;
  }
  .si-bento,
  .si-bento--split,
  .si-report-sections {
    grid-template-columns: minmax(0, 1fr);
  }
  .si-bento-main,
  .si-bento-side1,
  .si-bento-side2,
  .si-bento-wide,
  .si-span-12 {
    grid-column: 1/-1;
    grid-row: auto;
  }
  .si-signin-task-grid {
    grid-template-columns: minmax(0, 1fr);
    gap: 0;
  }
  .si-threshold-grid,
  .si-privacy-grid {
    grid-template-columns: minmax(0, 1fr);
  }
  .si-save-dock {
    bottom: calc(8px + var(--mp-safe-bottom, 0px));
    max-width: 100%;
  }
  .si-dock-dirty,
  .si-dock-sep {
    display: none;
  }
}
@container insights (max-width: 770px) {
  .si-signin-site-grid {
    grid-template-columns: repeat(auto-fill, minmax(82px, 1fr));
    grid-auto-rows: 22px;
    gap: 4px 6px;
    max-height: 240px;
    padding: 8px;
  }
  .si-signin-site-grid label {
    height: 22px;
    line-height: 22px;
    font-size: 12px;
  }
}
@container insights (max-width: 500px) {
  .si-settings-head .si-settings-tabs {
    flex-wrap: nowrap;
    overflow-x: auto;
  }
  .si-settings-head .si-settings-tabs button {
    flex: none;
    padding: 0 10px;
  }
  .si-theme-options {
    gap: 5px;
  }
  .si-option-tile {
    padding: 9px 4px 8px;
    font-size: 11px;
  }
  .si-option-tile small {
    display: none;
  }
  .si-bcard {
    padding: 13px 13px;
  }
}
</style>
