<script setup lang="ts">
import SiteIcon from './SiteIcon.vue';
import { computed, provide, reactive, ref, watch } from 'vue';
import {
  type Host,
  type Config,
  type Tile,
  type Entry,
  type MonitorMeta,
  type ReportItem,
  type ReportKind,
  alertItemIds,
  anniversaryItemIds,
  diagnoseItemIds,
  reportItems,
  reportKinds,
  signinNotifyItemIds,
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
  const emptyReports = reportKinds.filter(
    (kind) => current[kind] && current.report_items[kind].length === 0,
  );
  if (emptyReports.length) {
    openReports.value[emptyReports[0]] = true;
    return;
  }
  if (current.warn && current.alert_items.length === 0) {
    openBlocks.value.alert = true;
    return;
  }
  if (current.anniversary_notify && current.anniversary_items.length === 0) {
    openBlocks.value.anniversary = true;
    return;
  }
  if (current.diagnose_notify && current.diagnose_items.length === 0) {
    openBlocks.value.diagnose = true;
    return;
  }
  if (current.signin_notify && current.signin_notify_items.length === 0) {
    openBlocks.value.signinNotify = true;
    return;
  }
  if (
    current.signin_enabled &&
    !current.signin_sites.includes('all') &&
    !current.signin_sites.some((id) => sorted.value.includes(id))
  ) {
    openBlocks.value.signinSites = true;
    return;
  }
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
const topOptions = {
  enabled: '启用定时任务',
  notify: '发送通知',
};
const reportItemMeta: Record<ReportItem, { name: string; short: string }> = {
  summary: { name: '累计概览', short: '概览' },
  traffic: { name: '流量明细', short: '流量' },
  signin: { name: '签到状态', short: '签到' },
  online: { name: '站点在线', short: '在线' },
  bonus: { name: '魔力排行', short: '魔力' },
};
const reportKindMeta: Record<
  ReportKind,
  {
    label: string;
    badge: string;
    sub: string;
    menu: string;
    error: string;
    desc: Record<ReportItem, string>;
  }
> = {
  daily: {
    label: '每日统计',
    badge: '日报',
    sub: '每天触发 · 汇总当日数据',
    menu: '日报汇报项目',
    error: '至少保留 1 项，否则日报不会发送',
    desc: {
      summary: '总上传、总下载、做种数与体积',
      traffic: '各站今日上传 / 下载，按上传量排序',
      signin: '当日签到成功、未确认与未签到站点',
      online: '当日站点在线率、未知与访问失败站点',
      bonus: '今日魔力增减排行，数量跟随「排行数量」',
    },
  },
  weekly: {
    label: '每周一汇报上周',
    badge: '周报',
    sub: '每周一触发 · 汇总上周数据',
    menu: '周报汇报项目',
    error: '至少保留 1 项，否则周报不会发送',
    desc: {
      summary: '截至上周末的总上传、总下载、做种数与体积',
      traffic: '各站上周上传 / 下载，按上传量排序',
      signin: '发送当天的签到成功、未确认与未签到站点',
      online: '发送当天的在线率、未知与访问失败站点',
      bonus: '上周魔力增减排行，数量跟随「排行数量」',
    },
  },
  monthly: {
    label: '每月首日汇报上月',
    badge: '月报',
    sub: '每月首日触发 · 汇总上月数据',
    menu: '月报汇报项目',
    error: '至少保留 1 项，否则月报不会发送',
    desc: {
      summary: '截至上月末的总上传、总下载、做种数与体积',
      traffic: '各站上月上传 / 下载，按上传量排序',
      signin: '发送当天的签到成功、未确认与未签到站点',
      online: '发送当天的在线率、未知与访问失败站点',
      bonus: '上月魔力增减排行，数量跟随「排行数量」',
    },
  },
};
const alertItemMeta = [
  { id: 'ratio', name: '分享率偏低', short: '分享率', desc: '站点综合分享率低于全局或单站阈值' },
  { id: 'idle', name: '上传无增长', short: '上传停滞', desc: '连续达到设定天数上传无增长' },
  {
    id: 'seed_drop',
    name: '做种下降',
    short: '做种下降',
    desc: '做种数或做种体积下降达到百分比阈值',
  },
  { id: 'stale', name: '数据过期', short: '数据过期', desc: '快照超过设定小时数未更新' },
  {
    id: 'unread',
    name: '未读消息',
    short: '未读',
    desc: '存在未读站内信时提醒；同时沿用原「关注未读消息」的页面告警展示',
  },
  {
    id: 'collect',
    name: '采集失败与无快照',
    short: '采集失败',
    desc: '站点数据读取失败或还没有有效快照',
  },
] as const;
const anniversaryItemMeta = [
  { id: 'countdown', name: '倒计时提示', short: '倒计时', desc: '今天站庆 / 明天站庆 / 还有 N 天' },
  { id: 'date_years', name: '站庆日期与周年数', short: '日期周年', desc: '例如 01-02 · 第 3 周年' },
  { id: 'opened', name: '开站日期', short: '开站日期', desc: '例如 开站 2024-01-02' },
] as const;
const diagnoseItemMeta = [
  { id: 'modules', name: '宿主模块', short: '宿主模块', desc: '检查宿主模块加载与版本兼容' },
  {
    id: 'network',
    name: '网络连通性',
    short: '网络连通性',
    desc: '检查常用服务 HTTP 可达性（含代理）',
  },
] as const;
const signinNotifyItemMeta = [
  { id: 'summary', name: '汇总统计', short: '汇总统计', desc: '签到 / 登录的成功与失败站数' },
  {
    id: 'login_retry',
    name: '仅登录与待重试',
    short: '仅登录待重试',
    desc: '仅确认登录、待重试的站数',
  },
  {
    id: 'failures',
    name: '失败站点明细',
    short: '失败明细',
    desc: '最多列出 8 个失败站点，其余合并为「另有 N 站失败」',
  },
  {
    id: 'unconfirmed',
    name: '未确认提示',
    short: '未确认提示',
    desc: '没有失败但有未确认登录时的提示行',
  },
  { id: 'done', name: '完成状态', short: '完成状态', desc: '全部完成时的收尾行' },
] as const;
type ItemListKey =
  | 'alert_items'
  | 'anniversary_items'
  | 'diagnose_items'
  | 'retention_notify_items'
  | 'signin_notify_items';
type SiteKey = 'signin_sites' | 'signin_login_sites';
type PickerBlockKey = 'signinSites' | 'loginSites';
type PickerMeta = { id: string; name: string; short: string; desc?: string };

const openBlocks = ref<Record<string, boolean>>({
  metrics: false,
  scope: false,
  alert: false,
  anniversary: false,
  diagnose: false,
  signinNotify: false,
  signinSites: false,
  loginSites: false,
});
function toggleBlock(key: string) {
  openBlocks.value[key] = !openBlocks.value[key];
}
function itemList(key: ItemListKey): string[] {
  return (form.value as unknown as Record<ItemListKey, string[]>)[key];
}
function setItemListValue(key: ItemListKey, value: string[]) {
  (form.value as unknown as Record<ItemListKey, string[]>)[key] = value;
}
function toggleItem(key: ItemListKey, allowed: readonly string[], id: string, event: Event) {
  const checked = (event.target as HTMLInputElement).checked;
  const selected = new Set(itemList(key));
  if (checked) selected.add(id);
  else selected.delete(id);
  setItemListValue(
    key,
    allowed.filter((item) => selected.has(item)),
  );
}
function setItems(key: ItemListKey, allowed: readonly string[], all: boolean) {
  setItemListValue(key, all ? [...allowed] : []);
}
function itemSummary(list: readonly string[], meta: readonly PickerMeta[]) {
  return list.length
    ? list.map((id) => meta.find((item) => item.id === id)?.short || id).join(' · ')
    : '未选择项目';
}
function setTopN(event: Event) {
  const input = event.target as HTMLInputElement;
  const value = Math.round(Number(input.value));
  form.value.top_n = Number.isFinite(value) ? Math.min(20, Math.max(1, value)) : 3;
  input.value = String(form.value.top_n);
}

const openReports = ref<Record<ReportKind, boolean>>({
  daily: false,
  weekly: false,
  monthly: false,
});
function reportSummary(kind: ReportKind) {
  const items = form.value.report_items[kind];
  return items.length ? items.map((item) => reportItemMeta[item].short).join(' · ') : '未选择项目';
}
function toggleReportItem(kind: ReportKind, item: ReportItem, event: Event) {
  const checked = (event.target as HTMLInputElement).checked;
  const selected = new Set(form.value.report_items[kind]);
  if (checked) selected.add(item);
  else selected.delete(item);
  form.value.report_items[kind] = reportItems.filter((key) => selected.has(key));
}
function setReportItems(kind: ReportKind, all: boolean) {
  form.value.report_items[kind] = all ? [...reportItems] : [];
}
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
const availableMetrics = computed(() => tiles.filter((t) => !form.value.metrics.includes(t)));
const metricSummary = computed(
  () => form.value.metrics.map((k) => labels[k]).join(' · ') || '未选择指标',
);
function addMetric(k: Tile) {
  if (!form.value.metrics.includes(k)) form.value.metrics.push(k);
}
function removeMetric(k: Tile) {
  if (form.value.metrics.length <= 1) return;
  form.value.metrics = form.value.metrics.filter((t) => t !== k);
}
function resetMetrics() {
  form.value.metrics = [...tiles.slice(0, 4)];
}

const scopeFilters = [
  { value: 'all', label: '全部' },
  { value: 'excluded', label: '已排除' },
  { value: 'grouped', label: '已分组' },
  { value: 'ratio', label: '自定义分享率' },
] as const;
const scopeFilter = ref<(typeof scopeFilters)[number]['value']>('all');
const scopeSearch = ref('');
const scopeOpen = ref('');
function siteIndex(id: string) {
  return sorted.value.indexOf(id);
}
function siteName(id: string) {
  if (form.value.privacy) return `站点 ${siteIndex(id) + 1}`;
  return byId.value.get(id)?.name || id;
}
function scopeMeta(id: string) {
  const parts = [form.value.excluded.includes(id) ? '已排除' : '统计中'];
  const group = String(form.value.groups[id] || '').trim();
  if (group) parts.push(`分组 ${group}`);
  const ratio = form.value.ratios[id];
  if (typeof ratio === 'number' && Number.isFinite(ratio)) parts.push(`分享率 ${ratio}`);
  return parts.join(' · ');
}
const scopeSites = computed(() => {
  const q = scopeSearch.value.trim().toLowerCase();
  return sorted.value.filter((id) => {
    if (q && !siteName(id).toLowerCase().includes(q) && !id.toLowerCase().includes(q)) return false;
    if (scopeFilter.value === 'excluded') return form.value.excluded.includes(id);
    if (scopeFilter.value === 'grouped') return !!String(form.value.groups[id] || '').trim();
    if (scopeFilter.value === 'ratio') {
      const ratio = form.value.ratios[id];
      return typeof ratio === 'number' && Number.isFinite(ratio);
    }
    return true;
  });
});
const scopeSummary = computed(() => {
  const excluded = form.value.excluded.length;
  const grouped = Object.values(form.value.groups).filter((v) => String(v || '').trim()).length;
  const ratio = Object.values(form.value.ratios).filter(
    (v) => typeof v === 'number' && Number.isFinite(v),
  ).length;
  return `已排除 ${excluded} · 已分组 ${grouped} · 自定义分享率 ${ratio}`;
});
function toggleScopeOpen(id: string) {
  scopeOpen.value = scopeOpen.value === id ? '' : id;
}
function moveSiteUp(id: string) {
  const index = siteIndex(id);
  if (index > 0) form.value.order = move(sorted.value, index);
}
function toggleExcluded(id: string, event: Event) {
  const checked = (event.target as HTMLInputElement).checked;
  form.value.excluded = checked
    ? [...new Set([...form.value.excluded, id])]
    : form.value.excluded.filter((item) => item !== id);
}
function setScopeGroup(id: string, event: Event) {
  const value = (event.target as HTMLInputElement).value.trim();
  if (value) form.value.groups[id] = value;
  else delete form.value.groups[id];
}
function setScopeRatio(id: string, event: Event) {
  const raw = (event.target as HTMLInputElement).value;
  if (raw === '') {
    delete form.value.ratios[id];
    return;
  }
  const value = Number(raw);
  if (Number.isFinite(value)) form.value.ratios[id] = value;
}
function resetScope() {
  form.value.excluded = [];
  form.value.groups = {};
  form.value.ratios = {};
  form.value.order = [];
  scopeOpen.value = '';
  scopeSearch.value = '';
  scopeFilter.value = 'all';
}

const pickerSearch = reactive<Record<SiteKey, string>>({
  signin_sites: '',
  signin_login_sites: '',
});
const pickerConfigs: {
  kind: SiteKey;
  block: PickerBlockKey;
  title: string;
  desc: string;
  menu: string;
  placeholder: string;
  searchLabel: string;
  cardClass: string;
  tone: string;
}[] = [
  {
    kind: 'signin_sites',
    block: 'signinSites',
    title: '签到站点',
    desc: '选择需要执行签到的站点，全部站点自动包含后续新增',
    menu: '签到站点选择',
    placeholder: '搜索签到站点',
    searchLabel: '搜索签到站点',
    cardClass: 'si-bcard--teal',
    tone: 'si-tile-teal',
  },
  {
    kind: 'signin_login_sites',
    block: 'loginSites',
    title: '模拟登录站点',
    desc: '选择仅模拟登录、不执行签到的站点',
    menu: '模拟登录站点选择',
    placeholder: '搜索模拟登录站点',
    searchLabel: '搜索模拟登录站点',
    cardClass: 'si-bcard--purple',
    tone: 'si-tile-purple',
  },
];
function pickerAll(kind: SiteKey) {
  return form.value[kind].includes('all');
}
function pickerCount(kind: SiteKey) {
  return sorted.value.filter((id) => form.value[kind].includes(id)).length;
}
function pickerInvalid(kind: SiteKey) {
  return (
    kind === 'signin_sites' &&
    form.value.signin_enabled &&
    !pickerAll(kind) &&
    pickerCount(kind) === 0
  );
}
function pickerSummary(kind: SiteKey) {
  if (pickerAll(kind)) return '全部站点（自动包含新增）';
  const picked = sorted.value.filter((id) => form.value[kind].includes(id));
  if (!picked.length) return '未选择站点';
  const names = picked.slice(0, 4).map((id) => siteName(id));
  return `${names.join(' · ')}${picked.length > 4 ? ` 等 ${picked.length} 站` : ''}`;
}
function pickerRows(kind: SiteKey) {
  const q = pickerSearch[kind].trim().toLowerCase();
  return sorted.value.filter(
    (id) => !q || siteName(id).toLowerCase().includes(q) || id.toLowerCase().includes(q),
  );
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

        <section class="si-card si-bcard si-span-12 si-bcard--purple">
          <div class="si-card-head">
            <div class="si-icon-tile si-tile-purple">
              <svg viewBox="0 0 24 24"><path d="M4 19V5M4 19h16M8 15l4-5 3 3 4-6" /></svg>
            </div>
            <div>
              <h2>首页指标</h2>
              <p>
                勾选展示指标并用 ↑
                调整顺序；摘要行常驻显示已选指标与数量，顺序同步到总览顶部指标卡。
              </p>
            </div>
          </div>
          <div class="si-rkind" :class="{ 'is-open': openBlocks.metrics }">
            <div class="si-rkind-head">
              <div class="si-rkind-id">
                <span class="si-rkind-ico" aria-hidden="true">
                  <svg viewBox="0 0 24 24"><path d="M4 19V5M4 19h16M8 15l4-5 3 3 4-6" /></svg>
                </span>
                <div class="si-rkind-title">
                  <div class="si-rkind-title-row">
                    <b>首页指标</b><span class="si-rkind-badge">总览顶部</span>
                  </div>
                  <small>勾选展示指标，并用 ↑ 调整展示顺序</small>
                </div>
              </div>
            </div>
            <button
              type="button"
              class="si-rkind-trigger"
              :aria-expanded="openBlocks.metrics"
              @click="toggleBlock('metrics')"
            >
              <span class="si-rkind-trigger-key">展示指标</span>
              <span class="si-rkind-trigger-sum">{{ metricSummary }}</span>
              <span class="si-rkind-trigger-count"
                >{{ form.metrics.length }}/{{ tiles.length }}</span
              >
              <svg class="si-rkind-chev" viewBox="0 0 24 24" aria-hidden="true">
                <path d="m6 9 6 6 6-6" />
              </svg>
            </button>
            <div class="si-rkind-panel">
              <div class="si-rkind-panel-in">
                <div class="si-ir-menu" role="group" aria-label="选择首页指标">
                  <div class="si-ir-head">
                    <span class="si-ir-title">选择首页指标</span>
                    <span class="si-ir-tools">
                      <button type="button" @click="resetMetrics">恢复默认</button>
                    </span>
                  </div>
                  <div class="si-metric-chips">
                    <span v-for="(k, i) in form.metrics" :key="k" class="si-mchipp">
                      {{ labels[k] }}
                      <button
                        type="button"
                        :disabled="i === 0"
                        :aria-label="`上移 ${labels[k]}`"
                        @click="form.metrics = move(form.metrics, i)"
                      >
                        ↑
                      </button>
                      <button
                        type="button"
                        :disabled="form.metrics.length === 1"
                        :aria-label="`移除 ${labels[k]}`"
                        @click="removeMetric(k)"
                      >
                        ×
                      </button>
                    </span>
                  </div>
                  <div class="si-metric-add-grid">
                    <button
                      v-for="k in availableMetrics"
                      :key="k"
                      type="button"
                      class="si-madd"
                      @click="addMetric(k)"
                    >
                      ＋ {{ labels[k] }}
                    </button>
                    <span v-if="!availableMetrics.length" class="si-ir-foot">已选全部指标</span>
                  </div>
                  <p v-if="form.metrics.length === 1" class="si-ir-err" role="alert">
                    至少保留 1 个指标，再移除会被拦截
                  </p>
                  <p class="si-ir-foot">
                    {{
                      form.metrics.length > 1
                        ? '顺序同步到总览顶部指标卡；点击 × 移除，↑ 上移。'
                        : '至少保留 1 项；可点击「恢复默认」回到 4 项。'
                    }}
                  </p>
                </div>
              </div>
            </div>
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
          <div class="si-rkind" :class="{ 'is-open': openBlocks.scope }">
            <div class="si-rkind-head">
              <div class="si-rkind-id">
                <span class="si-rkind-ico" aria-hidden="true">
                  <svg viewBox="0 0 24 24"><path d="M4 6h16M7 12h10M10 18h4" /></svg>
                </span>
                <div class="si-rkind-title">
                  <div class="si-rkind-title-row">
                    <b>逐站设置</b><span class="si-rkind-badge">{{ sorted.length }} 站</span>
                  </div>
                  <small>排除、分组、最低分享率与显示顺序</small>
                </div>
              </div>
            </div>
            <button
              type="button"
              class="si-rkind-trigger"
              :aria-expanded="openBlocks.scope"
              @click="toggleBlock('scope')"
            >
              <span class="si-rkind-trigger-key">站点范围</span>
              <span class="si-rkind-trigger-sum">{{ scopeSummary }}</span>
              <span class="si-rkind-trigger-count">{{ sorted.length }} 站</span>
              <svg class="si-rkind-chev" viewBox="0 0 24 24" aria-hidden="true">
                <path d="m6 9 6 6 6-6" />
              </svg>
            </button>
            <div class="si-rkind-panel">
              <div class="si-rkind-panel-in">
                <div class="si-ir-menu" role="group" aria-label="逐站设置">
                  <div class="si-ir-head">
                    <span class="si-ir-title">逐站设置</span>
                    <span class="si-ir-tools">
                      <button type="button" @click="resetScope">恢复默认</button>
                    </span>
                  </div>
                  <div class="si-picker-tools">
                    <input
                      v-model="scopeSearch"
                      class="si-picker-search"
                      placeholder="搜索站点"
                      aria-label="搜索站点范围"
                    />
                    <div class="si-filter-chips">
                      <button
                        v-for="item in scopeFilters"
                        :key="item.value"
                        type="button"
                        class="si-chip-btn"
                        :class="{ 'is-on': scopeFilter === item.value }"
                        @click="scopeFilter = item.value"
                      >
                        {{ item.label }}
                      </button>
                    </div>
                  </div>
                  <div class="si-rule-list">
                    <div
                      v-for="id in scopeSites"
                      :key="id"
                      class="si-rule-row"
                      :class="{ 'is-open': scopeOpen === id }"
                    >
                      <button
                        type="button"
                        class="si-rule-head"
                        :aria-expanded="scopeOpen === id"
                        @click="toggleScopeOpen(id)"
                      >
                        <SiteIcon
                          v-if="!form.privacy && byId.has(id)"
                          :site="byId.get(id)!"
                          small
                        />
                        <span v-else class="si-site-ico">{{ siteIndex(id) + 1 }}</span>
                        <span class="si-rule-name">{{ siteName(id) }}</span>
                        <span class="si-rule-meta">{{ scopeMeta(id) }}</span>
                        <svg class="si-rkind-chev" viewBox="0 0 24 24" aria-hidden="true">
                          <path d="m6 9 6 6 6-6" />
                        </svg>
                      </button>
                      <div v-if="scopeOpen === id" class="si-rule-body">
                        <label class="si-rule-check">
                          <input
                            type="checkbox"
                            :checked="form.excluded.includes(id)"
                            @change="toggleExcluded(id, $event)"
                          />
                          排除该站
                        </label>
                        <label v-if="!form.privacy" class="si-rule-field">
                          分组
                          <input
                            type="text"
                            maxlength="24"
                            :value="form.groups[id] || ''"
                            placeholder="未分组"
                            @change="setScopeGroup(id, $event)"
                          />
                        </label>
                        <label class="si-rule-field">
                          最低分享率
                          <input
                            type="number"
                            step="0.01"
                            min="0"
                            :value="form.ratios[id] ?? ''"
                            placeholder="默认"
                            @change="setScopeRatio(id, $event)"
                          />
                        </label>
                        <button
                          v-if="siteIndex(id) > 0"
                          type="button"
                          class="si-link-review"
                          @click="moveSiteUp(id)"
                        >
                          上移一位
                        </button>
                      </div>
                    </div>
                    <p v-if="!scopeSites.length" class="si-empty">没有符合条件的站点</p>
                  </div>
                  <p class="si-ir-foot">搜索与筛选只影响列表显示，不会修改已保存的逐站设置。</p>
                </div>
              </div>
            </div>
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
                  placeholder="留空随机，如 2.3/9-23"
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
          <div
            class="si-rkind"
            :class="{
              'is-open': openBlocks.signinNotify,
              'is-off': !form.signin_notify,
              'is-invalid': form.signin_notify && !form.signin_notify_items.length,
            }"
          >
            <div class="si-rkind-head">
              <div class="si-rkind-id">
                <span class="si-rkind-ico" aria-hidden="true">
                  <svg viewBox="0 0 24 24">
                    <path d="M21 3 10 14M21 3l-7 18-4-7-7-4 18-7Z" />
                  </svg>
                </span>
                <div class="si-rkind-title">
                  <div class="si-rkind-title-row">
                    <b>发送签到通知</b><span class="si-rkind-badge">自动签到</span>
                  </div>
                  <small>本轮签到或模拟登录结束后推送执行结果</small>
                </div>
              </div>
              <input
                v-model="form.signin_notify"
                name="signin_notify"
                type="checkbox"
                aria-label="发送签到通知"
              />
            </div>
            <button
              type="button"
              class="si-rkind-trigger"
              :aria-expanded="openBlocks.signinNotify"
              @click="toggleBlock('signinNotify')"
            >
              <span class="si-rkind-trigger-key">通知内容</span>
              <span class="si-rkind-trigger-sum">{{
                itemSummary(form.signin_notify_items, signinNotifyItemMeta)
              }}</span>
              <span
                class="si-rkind-trigger-count"
                :class="{ 'is-zero': !form.signin_notify_items.length }"
                >{{ form.signin_notify_items.length }}/{{ signinNotifyItemIds.length }}</span
              >
              <svg class="si-rkind-chev" viewBox="0 0 24 24" aria-hidden="true">
                <path d="m6 9 6 6 6-6" />
              </svg>
            </button>
            <div class="si-rkind-panel">
              <div class="si-rkind-panel-in">
                <div class="si-ir-menu" role="group" aria-label="签到通知内容">
                  <div class="si-ir-head">
                    <span class="si-ir-title">签到通知内容</span>
                    <span class="si-ir-tools">
                      <button
                        type="button"
                        :disabled="form.signin_notify_items.length === signinNotifyItemIds.length"
                        @click="setItems('signin_notify_items', signinNotifyItemIds, true)"
                      >
                        全选
                      </button>
                      <button
                        type="button"
                        :disabled="!form.signin_notify_items.length"
                        @click="setItems('signin_notify_items', signinNotifyItemIds, false)"
                      >
                        清空
                      </button>
                    </span>
                  </div>
                  <label
                    v-for="item in signinNotifyItemMeta"
                    :key="item.id"
                    class="si-ir-item"
                    :class="{ 'is-picked': form.signin_notify_items.includes(item.id) }"
                  >
                    <input
                      type="checkbox"
                      :checked="form.signin_notify_items.includes(item.id)"
                      @change="
                        toggleItem('signin_notify_items', signinNotifyItemIds, item.id, $event)
                      "
                    />
                    <span class="si-ir-text">
                      <b>{{ item.name }}</b>
                      <small>{{ item.desc }}</small>
                    </span>
                  </label>
                  <p
                    v-if="form.signin_notify && !form.signin_notify_items.length"
                    class="si-ir-err"
                    role="alert"
                  >
                    至少保留 1 项，否则签到通知不会发送
                  </p>
                  <p
                    class="si-ir-foot"
                    :class="{
                      'is-off': !form.signin_notify,
                      'is-warn': form.signin_notify && !form.signin_notify_items.length,
                    }"
                  >
                    {{
                      !form.signin_notify
                        ? '通知已关闭，仍会正常执行签到。'
                        : !form.signin_notify_items.length
                          ? '至少勾选 1 项后才能保存；也可关闭此项。'
                          : '未勾选的内容不会写入通知；旧版固定内容默认全选。'
                    }}
                  </p>
                </div>
              </div>
            </div>
          </div>
        </section>

        <section
          v-for="cfg in pickerConfigs"
          :key="cfg.kind"
          class="si-card si-bcard si-signin-config"
          :class="cfg.cardClass"
        >
          <div
            class="si-rkind"
            :class="{ 'is-open': openBlocks[cfg.block], 'is-invalid': pickerInvalid(cfg.kind) }"
            :data-kind="cfg.block"
          >
            <div class="si-rkind-head">
              <div class="si-rkind-id">
                <span class="si-rkind-ico" aria-hidden="true">
                  <svg v-if="cfg.kind === 'signin_sites'" viewBox="0 0 24 24">
                    <rect x="4" y="5" width="16" height="15" rx="3" />
                    <path d="M8 3v4M16 3v4M4 10h16m-11 4 2 2 4-4" />
                  </svg>
                  <svg v-else viewBox="0 0 24 24">
                    <rect x="4" y="5" width="16" height="15" rx="3" />
                    <path d="M8 3v4M16 3v4M4 10h16M9 15h6" />
                  </svg>
                </span>
                <div class="si-rkind-title">
                  <div class="si-rkind-title-row">
                    <b>{{ cfg.title }}</b>
                    <span v-if="pickerAll(cfg.kind)" class="si-rkind-badge">全部站点</span>
                  </div>
                  <small>{{ cfg.desc }}</small>
                </div>
              </div>
            </div>
            <button
              type="button"
              class="si-rkind-trigger"
              :aria-expanded="openBlocks[cfg.block]"
              @click="toggleBlock(cfg.block)"
            >
              <span class="si-rkind-trigger-key">已选站点</span>
              <span class="si-rkind-trigger-sum">{{ pickerSummary(cfg.kind) }}</span>
              <span
                class="si-rkind-trigger-count"
                :class="{ 'is-zero': pickerInvalid(cfg.kind) }"
                >{{
                  pickerAll(cfg.kind) ? '全部' : `${pickerCount(cfg.kind)}/${sorted.length}`
                }}</span
              >
              <svg class="si-rkind-chev" viewBox="0 0 24 24" aria-hidden="true">
                <path d="m6 9 6 6 6-6" />
              </svg>
            </button>
            <div class="si-rkind-panel">
              <div class="si-rkind-panel-in">
                <div class="si-ir-menu" role="group" :aria-label="cfg.menu">
                  <div class="si-ir-head">
                    <span class="si-ir-title">{{ cfg.menu }}</span>
                    <span class="si-ir-tools">
                      <button
                        type="button"
                        :disabled="pickerAll(cfg.kind)"
                        @click="selectAllSignin(cfg.kind)"
                      >
                        全选
                      </button>
                      <button
                        type="button"
                        :disabled="pickerAll(cfg.kind)"
                        @click="invertSignin(cfg.kind)"
                      >
                        反选
                      </button>
                    </span>
                  </div>
                  <label class="si-ir-all">
                    <input
                      type="checkbox"
                      :checked="pickerAll(cfg.kind)"
                      :aria-label="`全部${cfg.title}（自动包含后续新增站点）`"
                      @change="toggleSigninAll(cfg.kind, $event)"
                    />
                    <span><b>全部站点</b><small>自动包含后续新增站点</small></span>
                  </label>
                  <div class="si-picker-tools">
                    <input
                      v-model="pickerSearch[cfg.kind]"
                      class="si-picker-search"
                      :placeholder="cfg.placeholder"
                      :aria-label="cfg.searchLabel"
                    />
                  </div>
                  <div class="si-site-grid" :class="{ 'is-disabled': pickerAll(cfg.kind) }">
                    <label
                      v-for="id in pickerRows(cfg.kind)"
                      :key="id"
                      class="si-site-opt"
                      :class="{
                        'is-picked': pickerAll(cfg.kind) || form[cfg.kind].includes(id),
                      }"
                      :title="siteName(id)"
                    >
                      <input
                        type="checkbox"
                        :checked="pickerAll(cfg.kind) || form[cfg.kind].includes(id)"
                        :disabled="pickerAll(cfg.kind)"
                        @change="toggleSigninSite(cfg.kind, id, $event)"
                      />
                      <span>{{ siteName(id) }}</span>
                    </label>
                    <p v-if="!pickerRows(cfg.kind).length" class="si-empty">没有匹配的站点</p>
                  </div>
                  <p v-if="pickerInvalid(cfg.kind)" class="si-ir-err" role="alert">
                    至少保留 1 个站点，否则不会执行；也可以开启全部站点。
                  </p>
                  <p class="si-ir-foot" :class="{ 'is-warn': pickerInvalid(cfg.kind) }">
                    {{
                      pickerAll(cfg.kind)
                        ? '当前包含全部站点（含以后新增）；关闭「全部站点」可改为逐站勾选。'
                        : pickerCount(cfg.kind)
                          ? '逐站勾选：仅选中的站点会执行；搜索只过滤列表，不改变已选站点。'
                          : pickerInvalid(cfg.kind)
                            ? '尚未选择站点，请勾选或开启「全部站点」。'
                            : '未选择站点时不会执行；可逐站勾选或开启「全部站点」。'
                    }}
                  </p>
                </div>
              </div>
            </div>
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
          <label v-for="(label, k) in topOptions" :key="k" class="si-line"
            >{{ label }}<input v-model="form[k]" type="checkbox"
          /></label>

          <div class="si-report-group-head">
            <span>报告类型与汇报项目</span>
            <em>每类报告独立勾选推送内容</em>
          </div>
          <div class="si-report-kinds">
            <div
              v-for="kind in reportKinds"
              :key="kind"
              class="si-rkind"
              :class="{
                'is-open': openReports[kind],
                'is-off': !form[kind],
                'is-invalid': form[kind] && !form.report_items[kind].length,
              }"
            >
              <div class="si-rkind-head">
                <div class="si-rkind-id">
                  <span class="si-rkind-ico" aria-hidden="true">
                    <svg v-if="kind === 'daily'" viewBox="0 0 24 24">
                      <circle cx="12" cy="12" r="4" />
                      <path
                        d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"
                      />
                    </svg>
                    <svg v-else-if="kind === 'weekly'" viewBox="0 0 24 24">
                      <rect x="3" y="5" width="18" height="16" rx="3" />
                      <path d="M8 3v4M16 3v4M3 10h18M8 14h8M8 17.5h5" />
                    </svg>
                    <svg v-else viewBox="0 0 24 24">
                      <rect x="3" y="5" width="18" height="16" rx="3" />
                      <path
                        d="M8 3v4M16 3v4M3 10h18M8 14h.01M12 14h.01M16 14h.01M8 17.5h.01M12 17.5h.01M16 17.5h.01"
                      />
                    </svg>
                  </span>
                  <div class="si-rkind-title">
                    <div class="si-rkind-title-row">
                      <b>{{ reportKindMeta[kind].label }}</b>
                      <span class="si-rkind-badge">{{ reportKindMeta[kind].badge }}</span>
                    </div>
                    <small>{{ reportKindMeta[kind].sub }}</small>
                  </div>
                </div>
                <input
                  v-model="form[kind]"
                  type="checkbox"
                  :aria-label="reportKindMeta[kind].label"
                />
              </div>
              <button
                type="button"
                class="si-rkind-trigger"
                :aria-expanded="openReports[kind]"
                :aria-controls="`report-menu-${kind}`"
                @click="openReports[kind] = !openReports[kind]"
              >
                <span class="si-rkind-trigger-key">汇报项目</span>
                <span class="si-rkind-trigger-sum">{{ reportSummary(kind) }}</span>
                <span
                  class="si-rkind-trigger-count"
                  :class="{ 'is-zero': !form.report_items[kind].length }"
                  >{{ form.report_items[kind].length }}/{{ reportItems.length }}</span
                >
                <svg class="si-rkind-chev" viewBox="0 0 24 24" aria-hidden="true">
                  <path d="m6 9 6 6 6-6" />
                </svg>
              </button>
              <div :id="`report-menu-${kind}`" class="si-rkind-panel">
                <div class="si-rkind-panel-in">
                  <div class="si-ir-menu" role="group" :aria-label="reportKindMeta[kind].menu">
                    <div class="si-ir-head">
                      <span class="si-ir-title">{{ reportKindMeta[kind].menu }}</span>
                      <span class="si-ir-tools">
                        <button
                          type="button"
                          :disabled="form.report_items[kind].length === reportItems.length"
                          @click="setReportItems(kind, true)"
                        >
                          全选
                        </button>
                        <button
                          type="button"
                          :disabled="!form.report_items[kind].length"
                          @click="setReportItems(kind, false)"
                        >
                          清空
                        </button>
                      </span>
                    </div>
                    <template v-for="item in reportItems" :key="item">
                      <div
                        v-if="item === 'bonus'"
                        class="si-ir-item"
                        :class="{ 'is-picked': form.report_items[kind].includes(item) }"
                      >
                        <label class="si-ir-item-main">
                          <input
                            type="checkbox"
                            :checked="form.report_items[kind].includes(item)"
                            @change="toggleReportItem(kind, item, $event)"
                          />
                          <span class="si-ir-text">
                            <b>{{ reportItemMeta[item].name }}</b>
                            <small>{{ reportKindMeta[kind].desc[item] }}</small>
                          </span>
                        </label>
                        <span class="si-ir-topn" title="三类报告共用排行数量">
                          条数
                          <input
                            type="number"
                            min="1"
                            max="20"
                            :value="form.top_n"
                            aria-label="排行数量"
                            @change="setTopN"
                          />
                        </span>
                      </div>
                      <label
                        v-else
                        class="si-ir-item"
                        :class="{ 'is-picked': form.report_items[kind].includes(item) }"
                      >
                        <input
                          type="checkbox"
                          :checked="form.report_items[kind].includes(item)"
                          @change="toggleReportItem(kind, item, $event)"
                        />
                        <span class="si-ir-text">
                          <b>{{ reportItemMeta[item].name }}</b>
                          <small>{{ reportKindMeta[kind].desc[item] }}</small>
                        </span>
                      </label>
                    </template>
                    <p
                      v-if="form[kind] && !form.report_items[kind].length"
                      role="alert"
                      class="si-ir-err"
                    >
                      {{ reportKindMeta[kind].error }}
                    </p>
                    <p
                      class="si-ir-foot"
                      :class="{
                        'is-off': !form[kind],
                        'is-warn': form[kind] && !form.report_items[kind].length,
                      }"
                    >
                      <template v-if="!form[kind]">报告已关闭，开启后将按所选项目发送。</template>
                      <template v-else-if="!form.report_items[kind].length"
                        >至少勾选 1 项后才能保存；也可关闭该报告。</template
                      >
                      <template v-else>未勾选的项目不会写入通知；「条数」三类报告共用。</template>
                    </p>
                  </div>
                </div>
              </div>
            </div>
          </div>

          <div
            class="si-rkind"
            :class="{
              'is-open': openBlocks.alert,
              'is-off': !form.warn,
              'is-invalid': form.warn && !form.alert_items.length,
            }"
          >
            <div class="si-rkind-head">
              <div class="si-rkind-id">
                <span class="si-rkind-ico" aria-hidden="true">
                  <svg viewBox="0 0 24 24">
                    <path d="M12 3 2.8 19h18.4L12 3Z" />
                    <path d="M12 9v5M12 17h.01" />
                  </svg>
                </span>
                <div class="si-rkind-title">
                  <div class="si-rkind-title-row">
                    <b>异常提醒</b><span class="si-rkind-badge">独立通知</span>
                  </div>
                  <small>有异常站点时单独发送「站点异常」通知</small>
                </div>
              </div>
              <input v-model="form.warn" name="warn" type="checkbox" aria-label="异常提醒" />
            </div>
            <button
              type="button"
              class="si-rkind-trigger"
              :aria-expanded="openBlocks.alert"
              @click="toggleBlock('alert')"
            >
              <span class="si-rkind-trigger-key">提醒项目</span>
              <span class="si-rkind-trigger-sum">{{
                itemSummary(form.alert_items, alertItemMeta)
              }}</span>
              <span class="si-rkind-trigger-count" :class="{ 'is-zero': !form.alert_items.length }"
                >{{ form.alert_items.length }}/{{ alertItemIds.length }}</span
              >
              <svg class="si-rkind-chev" viewBox="0 0 24 24" aria-hidden="true">
                <path d="m6 9 6 6 6-6" />
              </svg>
            </button>
            <div class="si-rkind-panel">
              <div class="si-rkind-panel-in">
                <div class="si-ir-menu" role="group" aria-label="异常提醒项目">
                  <div class="si-ir-head">
                    <span class="si-ir-title">异常提醒项目</span>
                    <span class="si-ir-tools">
                      <button
                        type="button"
                        :disabled="form.alert_items.length === alertItemIds.length"
                        @click="setItems('alert_items', alertItemIds, true)"
                      >
                        全选
                      </button>
                      <button
                        type="button"
                        :disabled="!form.alert_items.length"
                        @click="setItems('alert_items', alertItemIds, false)"
                      >
                        清空
                      </button>
                    </span>
                  </div>
                  <label
                    v-for="item in alertItemMeta"
                    :key="item.id"
                    class="si-ir-item"
                    :class="{ 'is-picked': form.alert_items.includes(item.id) }"
                  >
                    <input
                      type="checkbox"
                      :checked="form.alert_items.includes(item.id)"
                      @change="toggleItem('alert_items', alertItemIds, item.id, $event)"
                    />
                    <span class="si-ir-text">
                      <b>{{ item.name }}</b>
                      <small>{{ item.desc }}</small>
                    </span>
                  </label>
                  <p v-if="form.warn && !form.alert_items.length" class="si-ir-err" role="alert">
                    至少保留 1 项，否则异常提醒不会发送
                  </p>
                  <p
                    class="si-ir-foot"
                    :class="{
                      'is-off': !form.warn,
                      'is-warn': form.warn && !form.alert_items.length,
                    }"
                  >
                    {{
                      !form.warn
                        ? '提醒已关闭；「未读消息」项仍控制页面是否展示未读告警。'
                        : !form.alert_items.length
                          ? '至少勾选 1 项后才能保存；也可关闭异常提醒。'
                          : '未勾选的项目不会写入站点异常通知；「未读消息」沿用原「关注未读消息」的页面告警展示。'
                    }}
                  </p>
                </div>
              </div>
            </div>
          </div>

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
          <p class="si-muted">
            通知渠道跟随 MoviePilot
            的「插件」消息设置。「排行数量」已移入各报告二级菜单的「魔力排行」项内，三类报告共用。
          </p>
        </section>
        <div class="si-report-side">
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
            <div
              class="si-rkind"
              :class="{
                'is-open': openBlocks.anniversary,
                'is-off': !form.anniversary_notify,
                'is-invalid': form.anniversary_notify && !form.anniversary_items.length,
              }"
            >
              <div class="si-rkind-head">
                <div class="si-rkind-id">
                  <span class="si-rkind-ico" aria-hidden="true">
                    <svg viewBox="0 0 24 24">
                      <path d="M4 8h16v11a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V8Z" />
                      <path
                        d="M2 8h20v-2a2 2 0 0 0-2-2H4a2 2 0 0 0-2 2v2ZM12 4v17M12 8c-1.5-3-5-3-5-1s3 2 5 1Zm0 0c1.5-3 5-3 5-1s-3 2-5 1Z"
                      />
                    </svg>
                  </span>
                  <div class="si-rkind-title">
                    <div class="si-rkind-title-row">
                      <b>发送站庆提醒</b><span class="si-rkind-badge">站庆</span>
                    </div>
                    <small>按下方提前天数检查并推送</small>
                  </div>
                </div>
                <input
                  v-model="form.anniversary_notify"
                  name="anniversary_notify"
                  type="checkbox"
                  aria-label="发送站庆提醒"
                />
              </div>
              <button
                type="button"
                class="si-rkind-trigger"
                :aria-expanded="openBlocks.anniversary"
                @click="toggleBlock('anniversary')"
              >
                <span class="si-rkind-trigger-key">提醒内容</span>
                <span class="si-rkind-trigger-sum">{{
                  itemSummary(form.anniversary_items, anniversaryItemMeta)
                }}</span>
                <span
                  class="si-rkind-trigger-count"
                  :class="{ 'is-zero': !form.anniversary_items.length }"
                  >{{ form.anniversary_items.length }}/{{ anniversaryItemIds.length }}</span
                >
                <svg class="si-rkind-chev" viewBox="0 0 24 24" aria-hidden="true">
                  <path d="m6 9 6 6 6-6" />
                </svg>
              </button>
              <div class="si-rkind-panel">
                <div class="si-rkind-panel-in">
                  <div class="si-ir-menu" role="group" aria-label="站庆提醒内容">
                    <div class="si-ir-head">
                      <span class="si-ir-title">站庆提醒内容</span>
                      <span class="si-ir-tools">
                        <button
                          type="button"
                          :disabled="form.anniversary_items.length === anniversaryItemIds.length"
                          @click="setItems('anniversary_items', anniversaryItemIds, true)"
                        >
                          全选
                        </button>
                        <button
                          type="button"
                          :disabled="!form.anniversary_items.length"
                          @click="setItems('anniversary_items', anniversaryItemIds, false)"
                        >
                          清空
                        </button>
                      </span>
                    </div>
                    <label
                      v-for="item in anniversaryItemMeta"
                      :key="item.id"
                      class="si-ir-item"
                      :class="{ 'is-picked': form.anniversary_items.includes(item.id) }"
                    >
                      <input
                        type="checkbox"
                        :checked="form.anniversary_items.includes(item.id)"
                        @change="
                          toggleItem('anniversary_items', anniversaryItemIds, item.id, $event)
                        "
                      />
                      <span class="si-ir-text">
                        <b>{{ item.name }}</b>
                        <small>{{ item.desc }}</small>
                      </span>
                    </label>
                    <p
                      v-if="form.anniversary_notify && !form.anniversary_items.length"
                      class="si-ir-err"
                      role="alert"
                    >
                      至少保留 1 项，否则站庆提醒不会发送
                    </p>
                    <p
                      class="si-ir-foot"
                      :class="{
                        'is-off': !form.anniversary_notify,
                        'is-warn': form.anniversary_notify && !form.anniversary_items.length,
                      }"
                    >
                      {{
                        !form.anniversary_notify
                          ? '提醒已关闭，开启后将按所选内容发送。'
                          : !form.anniversary_items.length
                            ? '至少勾选 1 项后才能保存；也可关闭此提醒。'
                            : '站点名称与版头始终显示；未勾选的内容不会写入通知。'
                      }}
                    </p>
                  </div>
                </div>
              </div>
            </div>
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
                <p>定期检查宿主模块与常用网络服务连通性，仅在选中的检查项发现异常时发送通知。</p>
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
            <div
              class="si-rkind"
              :class="{
                'is-open': openBlocks.diagnose,
                'is-off': !form.diagnose_enabled || !form.diagnose_notify,
                'is-invalid': form.diagnose_notify && !form.diagnose_items.length,
              }"
            >
              <div class="si-rkind-head">
                <div class="si-rkind-id">
                  <span class="si-rkind-ico" aria-hidden="true">
                    <svg viewBox="0 0 24 24">
                      <path d="M3 12h4l2.5-7 5 14 2.5-7H21" />
                    </svg>
                  </span>
                  <div class="si-rkind-title">
                    <div class="si-rkind-title-row">
                      <b>异常时发送通知</b><span class="si-rkind-badge">健康检查</span>
                    </div>
                    <small>
                      {{
                        form.diagnose_enabled
                          ? '仅在选中的检查项发现异常时通知'
                          : '开启自动健康检查后可配置'
                      }}
                    </small>
                  </div>
                </div>
                <input
                  v-model="form.diagnose_notify"
                  name="diagnose_notify"
                  type="checkbox"
                  :disabled="!form.diagnose_enabled"
                  aria-label="异常时发送通知"
                />
              </div>
              <button
                type="button"
                class="si-rkind-trigger"
                :aria-expanded="openBlocks.diagnose"
                @click="toggleBlock('diagnose')"
              >
                <span class="si-rkind-trigger-key">检查项目</span>
                <span class="si-rkind-trigger-sum">{{
                  itemSummary(form.diagnose_items, diagnoseItemMeta)
                }}</span>
                <span
                  class="si-rkind-trigger-count"
                  :class="{ 'is-zero': !form.diagnose_items.length }"
                  >{{ form.diagnose_items.length }}/{{ diagnoseItemIds.length }}</span
                >
                <svg class="si-rkind-chev" viewBox="0 0 24 24" aria-hidden="true">
                  <path d="m6 9 6 6 6-6" />
                </svg>
              </button>
              <div class="si-rkind-panel">
                <div class="si-rkind-panel-in">
                  <div class="si-ir-menu" role="group" aria-label="检查项目">
                    <div class="si-ir-head">
                      <span class="si-ir-title">检查项目</span>
                      <span class="si-ir-tools">
                        <button
                          type="button"
                          :disabled="form.diagnose_items.length === diagnoseItemIds.length"
                          @click="setItems('diagnose_items', diagnoseItemIds, true)"
                        >
                          全选
                        </button>
                        <button
                          type="button"
                          :disabled="!form.diagnose_items.length"
                          @click="setItems('diagnose_items', diagnoseItemIds, false)"
                        >
                          清空
                        </button>
                      </span>
                    </div>
                    <label
                      v-for="item in diagnoseItemMeta"
                      :key="item.id"
                      class="si-ir-item"
                      :class="{ 'is-picked': form.diagnose_items.includes(item.id) }"
                    >
                      <input
                        type="checkbox"
                        :checked="form.diagnose_items.includes(item.id)"
                        @change="toggleItem('diagnose_items', diagnoseItemIds, item.id, $event)"
                      />
                      <span class="si-ir-text">
                        <b>{{ item.name }}</b>
                        <small>{{ item.desc }}</small>
                      </span>
                    </label>
                    <p
                      v-if="form.diagnose_notify && !form.diagnose_items.length"
                      class="si-ir-err"
                      role="alert"
                    >
                      至少保留 1 项，否则健康检查不会发送异常通知
                    </p>
                    <p
                      class="si-ir-foot"
                      :class="{
                        'is-off': !form.diagnose_enabled || !form.diagnose_notify,
                        'is-warn': form.diagnose_notify && !form.diagnose_items.length,
                      }"
                    >
                      {{
                        !form.diagnose_enabled
                          ? '自动健康检查已关闭，开启后才能发送异常通知。'
                          : !form.diagnose_notify
                            ? '通知已关闭；仍会后台检查并记录日志。'
                            : !form.diagnose_items.length
                              ? '至少勾选 1 项后才能保存；也可关闭通知。'
                              : '未勾选的检查项不参与异常判定，也不写入诊断通知。'
                      }}
                    </p>
                  </div>
                </div>
              </div>
            </div>
            <p class="si-muted">
              启用后默认每 60 分钟自动检查宿主模块与常用网络服务连通性，可手动填写 1 至 1440
              分钟；仅在选中的检查项发现异常时发送通知。
            </p>
            <p v-if="diagnoseError" role="alert" class="si-neg">{{ diagnoseError }}</p>
          </section>
        </div>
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
              <h2>判定条件</h2>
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
  top: 0;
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
[data-settings-tab='signin'] {
  align-items: start;
}
[data-settings-tab='signin'] .si-signin-config {
  padding: 10px;
  align-content: start;
}
[data-settings-tab='signin'] .si-signin-config > .si-rkind {
  margin: 0;
}
.si-signin-config h3 {
  display: none;
}
.si-report-sections {
  grid-template-columns: minmax(0, 1.1fr) minmax(0, 1fr);
  align-items: start;
}
.si-report-sections .si-bento-main {
  grid-column: 1;
  grid-row: auto;
}
.si-report-side {
  grid-column: 2;
  min-width: 0;
  display: grid;
  gap: 12px;
  align-content: start;
}
.si-report-sections .si-bento-side1,
.si-report-sections .si-bento-side2 {
  grid-column: auto;
  grid-row: auto;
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
  .si-span-12,
  .si-report-side {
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
@container insights (max-width: 500px) {
  .si-settings-head .si-settings-tabs {
    flex-wrap: nowrap;
    overflow-x: auto;
  }
  .si-settings-head .si-settings-tabs button {
    flex: none;
    padding: 0 10px;
  }
  .si-report-group-head em {
    display: none;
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
