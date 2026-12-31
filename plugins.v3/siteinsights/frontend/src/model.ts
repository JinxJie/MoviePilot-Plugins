export type Metric = 'up' | 'down' | 'net' | 'both' | 'size' | 'seeding' | 'ratio' | 'bonus';
export const labels = {
  upload: '累计上传',
  download: '累计下载',
  size: '做种体积',
  seeding: '做种数量',
  up: '今日上传',
  down: '今日下载',
  net: '今日净上传',
  ratio: '综合分享率',
  leeching: '下载中',
  unread: '未读消息',
  count: '站点数量',
};
export type Tile = keyof typeof labels;
export type Point = {
  day: string;
  issue: string;
  up_approx?: boolean;
  down_approx?: boolean;
} & Record<
  | 'upload'
  | 'download'
  | 'ratio'
  | 'seeding'
  | 'size'
  | 'bonus'
  | 'leeching'
  | 'unread'
  | 'up'
  | 'down'
  | 'seed_delta'
  | 'size_delta'
  | 'bonus_delta',
  number | null
>;
export interface RetentionRule {
  enabled: boolean;
  exempt: string[];
  no_community?: boolean;
}
export interface Retention {
  state: 'unconfigured' | 'disabled' | 'pending' | 'exempt' | 'ok' | 'overdue';
  elapsed: number | null;
  threshold: number;
  last: string;
  last_at?: string;
  source: string;
  reason: string;
  revision: string;
  label: string;
  policy_source?: string;
  verified_at?: string;
  profile_checked_at?: string;
  policy_note?: string;
  zero_warning?: string;
  zero_due?: string;
  official?: {
    normal_days: number | null;
    exempt_min_level: string;
    levels: string[];
    zero_days: number | null;
    action: string;
    browser_only: boolean;
    conflict: boolean;
    sources: { title: string; url: string; quotes: string[] }[];
  } | null;
}
export interface Entry {
  id: string;
  name: string;
  icon?: string;
  url?: string;
  suggestion?: { definition: string; levels: string[] } | null;
}
export type MonitorStatus = 'healthy' | 'critical' | 'closed' | 'unknown';
export type MonitorSite = {
  name: string;
  domain: string;
  aliases: string[];
  status: MonitorStatus;
  status_text: string;
  site_type: string;
  year: string;
  open_time: string;
  close_time: string;
  duration_text: string;
  anniversary_text: string;
};
export type MonitorMeta = {
  enabled: boolean;
  source_url: string;
  fetched_at: string;
  total: number;
  matched: number;
  warning: string;
};
export interface Site {
  retention?: Retention | null;
  monitor?: MonitorSite | null;
  id: string;
  name: string;
  icon: string;
  url?: string;
  signed_today?: boolean | null;
  username: string;
  level: string;
  joined: string;
  updated: string;
  reachable?: boolean | null;
  checked_at?: string;
  alerts: string[];
  scarcity: { label: string; count: number; size: number }[];
  history: Point[];
}
export const ENGINES = ['', 'nexusphp', 'unit3d', 'gazelle_json', 'custom'] as const;
export type EngineOption = (typeof ENGINES)[number];
export const ENGINE_LABELS: Record<EngineOption, string> = {
  '': '自动识别',
  nexusphp: 'NexusPHP',
  unit3d: 'Unit3D',
  gazelle_json: 'Gazelle JSON API',
  custom: '通用（不套引擎预设）',
};
export type SiteAdapter = {
  engine: string;
  profile_url: string;
  rules_url: string;
  levels_url: string;
  level_name_xpath: string;
  last_login_xpath: string;
  seed_points_xpath: string;
  join_time_xpath: string;
  bonus_per_hour_xpath: string;
};

export interface LevelEntry {
  name: string;
  weeks: number | null;
  upload: number | null;
  download: number | null;
  ratio: number | null;
  seed_points: number | null;
  downgrade_ratio: number | null;
  privileges: string[];
  requirement: string;
}
export type LevelProgress = {
  next_level: string;
  met: boolean;
  unmet: Record<string, number | string | null>;
  alternative_unmet: Record<string, number | string | null>[];
  estimated_days: number | null;
  message: string;
};
export interface LevelInfo {
  site_id: string;
  site_name: string;
  current_level: string;
  current_index: number | null;
  levels: LevelEntry[];
  parsed: boolean;
  source_title: string;
  source_url: string;
  fetched_at: string;
  seed_points: number | null;
  seed_points_at: string;
  message: string;
  join_time: string;
  bonus_per_hour: number | null;
  seeding_bonus_per_hour: number | null;
  progress: LevelProgress | null;
}
export type Profile = { name: string; avatar: string };
export type Snapshot = {
  revision?: string;
  today: string;
  next_day_at?: string;
  sites: Site[];
  profile?: Profile | null;
  monitor?: MonitorMeta | null;
};
export interface HostSdk {
  readonly apiVersion: number;
  supports(capability: string): boolean;
  readonly environment?: {
    getSnapshot(): { theme: 'light' | 'dark' };
    subscribe(listener: (state: { theme: 'light' | 'dark' }) => void): () => void;
  };
}
export type RefreshRequest = { site_id?: string; force?: boolean };
export type LimitRuleRefreshRequest = { site_id?: string; site?: string };
export type RefreshStatus = {
  revision?: string;
  started: boolean;
  running: boolean;
  total: number;
  done: number;
  failed: number;
  site_id: string;
  current?: string;
  started_at: string;
  finished_at: string;
  message: string;
};
export type SigninStatus = {
  started: boolean;
  running: boolean;
  total: number;
  done: number;
  failed: number;
  current: string;
  mode: string;
  started_at: string;
  finished_at: string;
  message: string;
};
export type SigninRunRequest = {
  mode?: 'signin' | 'login' | 'both';
  sites?: string[];
  clean?: boolean;
};
export type SigninDayRecord = {
  site_id: string;
  site: string;
  date: string;
  label: string;
  type: string;
  status: string;
  success: boolean;
  logged_in: boolean;
};
export type SigninSiteHistory = {
  site_id: string;
  site: string;
  signin: SigninDayRecord[];
  login: SigninDayRecord[];
};
export type SigninRowView = Omit<SigninSiteHistory, 'signin' | 'login'> & {
  state: 'ok' | 'login' | 'fail' | 'idle';
  message: string;
  signin?: SigninDayRecord;
  login?: SigninDayRecord;
};

export type SigninHistory = {
  today: string;
  dates: { date: string; label: string }[];
  sites: SigninSiteHistory[];
  summary: Record<string, number>;
  status: SigninStatus;
  signin_sites: string[];
  login_sites: string[];
};
export interface Host {
  api: {
    get(path: string): Promise<unknown>;
    put(path: string, data: Config): Promise<unknown>;
    post?(
      path: string,
      data:
        | { site_id: string; automatic?: boolean }
        | RefreshRequest
        | SigninRunRequest
        | LimitRuleRefreshRequest
        | Record<string, never>,
    ): Promise<unknown>;
  };
  pluginId: string;
  hostSdk?: HostSdk;
}
export const defaults = {
  enabled: false,
  diagnose_enabled: false,
  diagnose_notify: false,
  diagnose_interval_minutes: 60,
  monitor_enabled: true,
  monitor_url: 'https://savept.icu/',
  monitor_interval_hours: 12,
  retention: false,
  retention_notify: false,
  retention_notify_days: 20,
  refresh_interval_minutes: 60,
  use_system_proxy: false,
  retention_community: false,
  retention_time: '09:00',
  retention_rules: {} as Record<string, RetentionRule>,
  excluded: [] as string[],
  privacy: false,
  hide_username: false,
  stale_hours: 24,
  min_ratio: 1,
  ratios: {} as Record<string, number>,
  drop_percent: 30,
  idle_days: 7,
  warn_unread: false,
  daily: true,
  weekly: false,
  monthly: false,
  anniversary_notify: false,
  anniversary_days: 7,
  anniversary_cron: '0 9 * * *',
  cron: '0 */12 * * *',
  notify: true,
  top_n: 3,
  warn: false,
  theme: 'auto',
  days: 7,
  view: 'cards',
  favorites: [] as string[],
  groups: {} as Record<string, string>,
  site_adapters: {} as Record<string, SiteAdapter>,
  metrics: ['upload', 'download', 'ratio', 'seeding'] as Tile[],
  order: [] as string[],
  signin_enabled: false,
  signin_notify: true,
  signin_cron: '',
  signin_sites: [] as string[],
  signin_login_sites: [] as string[],
  signin_retry_keyword: '错误|失败',
  signin_queue_cnt: 5,
  signin_auto_cf: 0,
};
export type Config = typeof defaults;
export function settings(input?: Partial<Config>): Config {
  const cfg = JSON.parse(JSON.stringify({ ...defaults, ...input })) as Config;
  for (const [id, rule] of Object.entries(cfg.retention_rules)) {
    cfg.retention_rules[id] = {
      enabled: rule.enabled ?? true,
      exempt: rule.exempt ?? [],
      no_community: rule.no_community ?? false,
    };
  }
  cfg.metrics = cfg.metrics.filter((k) => Object.hasOwn(labels, k));
  if (!cfg.metrics.length) cfg.metrics = [...defaults.metrics];
  const adapters: Record<string, SiteAdapter> = {};
  const rawAdapters = (cfg as unknown as { site_adapters?: unknown }).site_adapters;
  if (rawAdapters && typeof rawAdapters === 'object') {
    for (const [id, value] of Object.entries(rawAdapters)) {
      if (!value || typeof value !== 'object') continue;
      const source = value as Record<string, unknown>;
      const text = (key: keyof SiteAdapter) =>
        typeof source[key] === 'string' ? (source[key] as string).trim() : '';
      const engineValue = text('engine');
      const engine = (ENGINES as readonly string[]).includes(engineValue) ? engineValue : '';
      const adapter: SiteAdapter = {
        engine,
        profile_url: text('profile_url'),
        rules_url: text('rules_url'),
        levels_url: text('levels_url'),
        level_name_xpath: text('level_name_xpath'),
        last_login_xpath: text('last_login_xpath'),
        seed_points_xpath: text('seed_points_xpath'),
        join_time_xpath: text('join_time_xpath'),
        bonus_per_hour_xpath: text('bonus_per_hour_xpath'),
      };
      if (Object.values(adapter).some((item) => item !== '')) adapters[id] = adapter;
    }
  }
  cfg.site_adapters = adapters;
  return cfg;
}
export function payload<T>(raw: unknown): T {
  if (raw && typeof raw === 'object' && 'success' in raw) {
    if (raw.success !== true) throw Error('操作未成功');
    return ('data' in raw ? raw.data : null) as T;
  }
  return raw as T;
}
export async function load(host: Host, days: number | null = null, current?: Config) {
  const path = `plugin/${host.pluginId}`;
  let config: Config;
  if (current) {
    config = settings(current);
  } else {
    const [pref] = await Promise.allSettled([host.api.get(`${path}/preferences`)]);
    let rawConfig: unknown = null;
    if (pref.status === 'fulfilled') {
      try {
        rawConfig = payload<Config>(pref.value);
      } catch {
        rawConfig = null;
      }
    }
    config = settings(
      rawConfig && typeof rawConfig === 'object' ? (rawConfig as Partial<Config>) : {},
    );
  }
  const wanted = Math.max(1, Math.min(365, days ?? config.days));
  const snap = await host.api.get(`${path}/snapshot?days=${wanted}`);
  const data = payload<Snapshot>(snap);
  if (!data?.today || !Array.isArray(data.sites)) throw Error('数据不可用');
  if (config.privacy) {
    data.sites = data.sites.map((s) => ({
      ...s,
      level: '',
      username: '',
      icon: '',
      url: '',
      joined: '',
      retention: s.retention && {
        ...s.retention,
        label: '',
        reason: '',
        source: '',
        last: '',
        last_at: '',
        elapsed: null,
        policy_source: '',
        policy_note: '',
        zero_warning: '',
        zero_due: '',
        official: null,
      },
    }));
  }
  return { data, config: settings(config) };
}
export function homepage(raw?: string) {
  if (!raw) return;
  try {
    const url = new URL(raw);
    if (['https:', 'http:'].includes(url.protocol) && !url.username && !url.password)
      return `${url.origin}/`;
  } catch {
    return undefined;
  }
}
export type ProfileInfo = {
  site_id: string;
  today: string;
  ok: boolean;
  updated?: boolean;
  last_login: string;
  last_at: string;
  checked_at: string;
  message: string;
};
export function activityLabel(at: string, today: string) {
  if (!at) return '';
  const day = at.slice(0, 10);
  const time = at.length >= 16 ? at.slice(11, 16) : '';
  let prefix = day.slice(5);
  if (day === today) prefix = '今天';
  else if (day && today) {
    const diff = Math.round((Date.parse(today) - Date.parse(day)) / 86400000);
    if (diff === 1) prefix = '昨天';
  }
  return time ? `${prefix} ${time}` : prefix;
}
export function periodLabel(days: number) {
  return days === 1 ? '当天' : days === 365 ? '一年' : `${days} 天`;
}
export function range(end: string, count: number) {
  const t = Date.parse(end);
  if (!Number.isFinite(t)) return [];
  return Array.from({ length: count }, (_, i) =>
    new Date(t - (count - 1 - i) * 86400000).toISOString().slice(0, 10),
  );
}
export function fmt(n: number | null, metric: Metric = 'up', signed = false) {
  if (n == null || !Number.isFinite(n)) return '—';
  const sign = signed && n > 0 ? '+' : '';
  if (metric === 'ratio') return sign + n.toFixed(2);
  if (metric === 'seeding' || metric === 'bonus')
    return sign + n.toLocaleString('zh-CN', { maximumFractionDigits: 2 });
  const units = ['B', 'KiB', 'MiB', 'GiB', 'TiB', 'PiB', 'EiB'];
  let i = 0;
  while (Math.abs(n) >= 1024 && i < units.length - 1) {
    i++;
    n /= 1024;
  }
  return `${sign}${Number(n.toFixed(i ? 2 : 0))} ${units[i]}`;
}
export function approx(n: number | null, flagged?: boolean) {
  if (n == null) return '—';
  if (!flagged) return fmt(n);
  return n === 0 ? '≈ 读数未变' : `≈ ${fmt(n)}`;
}
export function sum(values: (number | null)[]) {
  const valid = values.filter((x): x is number => x != null && Number.isFinite(x));
  return valid.length ? valid.reduce((a, b) => a + b, 0) : null;
}
export function flowDay(day: string | undefined, today: string) {
  if (!day) return '';
  return day === today ? '今日' : day.slice(5);
}
export function latestFlow(sites: Site[], today: string) {
  const points = sites.map((s) => s.history.at(-1)).filter((p): p is Point => !!p);
  const days = [...new Set(points.map((p) => p.day))].sort();
  const label = !days.length
    ? '今日'
    : days.length > 1
      ? '各站最近更新日'
      : days[0] === today
        ? '今日'
        : days[0];
  return {
    label,
    up: sum(points.map((p) => p.up)),
    down: sum(points.map((p) => p.down)),
    net: sum(points.map((p) => (p.up != null && p.down != null ? p.up - p.down : null))),
  };
}
export function value(p: Point | undefined, m: Metric): number | null {
  if (!p) return null;
  if (m === 'net') return p.up != null && p.down != null ? p.up - p.down : null;
  return p[m === 'both' ? 'up' : m];
}
function aggregate(points: Point[], m: Metric) {
  if (m !== 'ratio') return sum(points.map((p) => value(p, m)));
  const valid = points.filter((p) => p.download != null && p.upload != null);
  const d = sum(valid.map((p) => p.download));
  return d ? (sum(valid.map((p) => p.upload)) ?? 0) / d : null;
}
export function series(sites: Site[], days: string[], m: Metric) {
  const byDay = new Map<string, Point[]>();
  for (const s of sites)
    for (const p of s.history) {
      let group = byDay.get(p.day);
      if (!group) {
        group = [];
        byDay.set(p.day, group);
      }
      group.push(p);
    }
  return days.map((day) => aggregate(byDay.get(day) ?? [], m));
}
export function daily(site: Site, day: string) {
  return site.history.find((p) => p.day === day);
}
export function score(site: Site, days: string[], m: Metric) {
  if (!days.length) return null;
  if (['size', 'seeding', 'ratio', 'bonus'].includes(m))
    return value(daily(site, days[days.length - 1]), m);
  return sum(
    site.history
      .filter((p) => p.day >= days[0] && p.day <= days[days.length - 1])
      .map((p) => value(p, m)),
  );
}
export function tile(sites: Site[], day: string, k: Tile, latest = false) {
  const metric: Metric =
    k === 'download'
      ? 'down'
      : k === 'upload'
        ? 'up'
        : ['count', 'leeching', 'unread'].includes(k)
          ? 'seeding'
          : (k as Metric);
  const points = sites
    .map((s) => (latest ? s.history.at(-1) : daily(s, day)))
    .filter((p): p is Point => !!p);
  const current = points.filter((p) => p.day === day);
  const n =
    k === 'count'
      ? sites.length
      : ['net', 'up', 'down'].includes(k)
        ? aggregate(current, metric)
        : k === 'ratio'
          ? aggregate(points, k)
          : sum(
              points.map(
                (p) => p[k as keyof Omit<Point, 'day' | 'issue' | 'up_approx' | 'down_approx'>],
              ),
            );
  const diff = DIFF_FIELDS[k as keyof typeof DIFF_FIELDS];
  return { metric, n, diff: diff ? sum(current.map((p) => p[diff])) : null };
}
const DIFF_FIELDS = {
  upload: 'up',
  download: 'down',
  size: 'size_delta',
  seeding: 'seed_delta',
  bonus: 'bonus_delta',
} as const;
// 汇总所选周期内每天的增量，供总览指标卡展示与周期一致的净变化。
export function tilePeriodDiff(sites: Site[], days: string[], k: Tile) {
  if (!days.length || !(k in DIFF_FIELDS)) return null;
  let total: number | null = null;
  for (const day of days) {
    const d = tile(sites, day, k).diff;
    if (d == null) continue;
    total = (total ?? 0) + d;
  }
  return total;
}
export function tone(n: number | null) {
  return n == null || n === 0 ? '' : n > 0 ? 'si-pos' : 'si-neg';
}

function calendarDay(value: string) {
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec((value || '').trim());
  if (!match) return null;
  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  const time = Date.UTC(year, month - 1, day);
  const parsed = new Date(time);
  if (
    parsed.getUTCFullYear() !== year ||
    parsed.getUTCMonth() !== month - 1 ||
    parsed.getUTCDate() !== day
  )
    return null;
  return { year, month, day, time };
}
export function pageAge(joined: string, today: string) {
  const start = calendarDay(joined);
  const end = calendarDay(today);
  if (!start || !end || end.time < start.time) return '';
  let months = (end.year - start.year) * 12 + (end.month - start.month);
  if (end.day < start.day) months -= 1;
  if (months <= 0) {
    const days = Math.round((end.time - start.time) / 86400000);
    return days > 0 ? `${days} 天` : '今天';
  }
  const years = Math.floor(months / 12);
  const rest = months % 12;
  if (!years) return `${rest} 个月`;
  return rest ? `${years} 年 ${rest} 个月` : `${years} 年`;
}
function dayParts(value: string) {
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec((value || '').trim());
  if (!match) return null;
  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  const time = Date.UTC(year, month - 1, day);
  const parsed = new Date(time);
  if (
    parsed.getUTCFullYear() !== year ||
    parsed.getUTCMonth() !== month - 1 ||
    parsed.getUTCDate() !== day
  )
    return null;
  return { year, month, day, time };
}
function anniversaryDay(year: number, month: number, day: number) {
  let target = day;
  if (month === 2 && day === 29) {
    const leap = (year % 4 === 0 && year % 100 !== 0) || year % 400 === 0;
    if (!leap) target = 28;
  }
  return { year, month, day: target, time: Date.UTC(year, month - 1, target) };
}
function dayText(day: { year: number; month: number; day: number }) {
  return `${day.year}-${String(day.month).padStart(2, '0')}-${String(day.day).padStart(2, '0')}`;
}
export function monitorAge(monitor: MonitorSite | null | undefined, today: string) {
  if (!monitor) return '';
  const open = dayParts(monitor.open_time);
  const closed = monitor.status === 'closed';
  const end = (closed && dayParts(monitor.close_time)) || dayParts(today);
  if (!open || !end || end.time < open.time) return monitor.duration_text || '';
  let years = end.year - open.year;
  let anchor = anniversaryDay(open.year + years, open.month, open.day);
  if (anchor.time > end.time) {
    years -= 1;
    anchor = anniversaryDay(open.year + years, open.month, open.day);
  }
  const days = Math.round((end.time - anchor.time) / 86400000);
  return years > 0 ? `存活 ${years} 年 ${days} 天` : `存活 ${days} 天`;
}
export function monitorAnniversary(monitor: MonitorSite | null | undefined, today: string) {
  if (!monitor || monitor.status === 'closed') return null;
  const open = dayParts(monitor.open_time);
  const now = dayParts(today);
  if (!open || !now) return null;
  let target = anniversaryDay(now.year, open.month, open.day);
  if (target.time < now.time) target = anniversaryDay(now.year + 1, open.month, open.day);
  const days = Math.round((target.time - now.time) / 86400000);
  return {
    days,
    today: days === 0,
    date: dayText(target),
    text: days === 0 ? '今天站庆' : `站庆 ${days} 天`,
    long: days === 0 ? '今天站庆' : `${days} 天后`,
  };
}
export function monitorClosedDays(monitor: MonitorSite | null | undefined, today: string) {
  if (!monitor || monitor.status !== 'closed') return null;
  const close = dayParts(monitor.close_time);
  const now = dayParts(today);
  if (!close || !now || now.time < close.time) return null;
  return Math.round((now.time - close.time) / 86400000);
}
export type AnniversaryState = MonitorStatus | 'unmatched';
export type AnniversaryRow = {
  site: Site;
  status: AnniversaryState;
  statusText: string;
  siteType: string;
  days: number | null;
  date: string;
  years: number | null;
};
export type AnniversarySummary = {
  total: number;
  monitored: number;
  healthy: number;
  critical: number;
  unknown: number;
  closed: number;
  unmatched: number;
  withAnniversary: number;
};
const ANNIVERSARY_STATUS_TEXT: Record<AnniversaryState, string> = {
  healthy: '运行中',
  critical: '故障中',
  closed: '已关站',
  unknown: '状态未知',
  unmatched: '监护未收录',
};
export function anniversaryYears(monitor: MonitorSite | null | undefined, today: string) {
  const info = monitorAnniversary(monitor, today);
  if (!monitor || !info) return null;
  const open = dayParts(monitor.open_time);
  const target = dayParts(info.date);
  if (!open || !target) return null;
  return Math.max(1, target.year - open.year);
}
export function anniversaryRows(sites: Site[], today: string): AnniversaryRow[] {
  const rows = sites.map((site) => {
    const monitor = site.monitor;
    if (!monitor) {
      return {
        site,
        status: 'unmatched' as const,
        statusText: ANNIVERSARY_STATUS_TEXT.unmatched,
        siteType: '',
        days: null,
        date: '',
        years: null,
      };
    }
    const info = monitorAnniversary(monitor, today);
    return {
      site,
      status: monitor.status,
      statusText: monitor.status_text || ANNIVERSARY_STATUS_TEXT[monitor.status],
      siteType: monitor.site_type || '',
      days: info ? info.days : null,
      date: info ? info.date : '',
      years: info ? anniversaryYears(monitor, today) : null,
    };
  });
  return rows.sort((a, b) => {
    if (a.days != null && b.days != null) {
      return a.days - b.days || a.site.name.localeCompare(b.site.name, 'zh-CN');
    }
    if (a.days != null) return -1;
    if (b.days != null) return 1;
    const aUnmatched = a.status === 'unmatched' ? 1 : 0;
    const bUnmatched = b.status === 'unmatched' ? 1 : 0;
    if (aUnmatched !== bUnmatched) return aUnmatched - bUnmatched;
    return a.site.name.localeCompare(b.site.name, 'zh-CN');
  });
}
export function anniversarySummary(rows: AnniversaryRow[]): AnniversarySummary {
  const summary: AnniversarySummary = {
    total: rows.length,
    monitored: 0,
    healthy: 0,
    critical: 0,
    unknown: 0,
    closed: 0,
    unmatched: 0,
    withAnniversary: 0,
  };
  for (const row of rows) {
    if (row.status === 'unmatched') summary.unmatched += 1;
    else {
      summary.monitored += 1;
      summary[row.status] += 1;
    }
    if (row.days != null) summary.withAnniversary += 1;
  }
  return summary;
}
export function totalPageAge(sites: Site[], today: string) {
  let earliest: { site: Site; day: string; label: string } | null = null;
  for (const site of sites) {
    const day = (site.joined || '').slice(0, 10);
    const label = pageAge(day, today);
    if (!label) continue;
    if (!earliest || day < earliest.day) earliest = { site, day, label };
  }
  return earliest;
}
