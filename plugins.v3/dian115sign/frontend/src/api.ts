import type {
  Account,
  HostApi,
  OverviewItem,
  PluginConfig,
  RecordStatus,
  RetryState,
  SigninRecord,
  Workbench,
} from './types';

// 与 config_form.py 保持一致；不能用 || 回退数字，否则 retry: 0 会变回默认值。
export const DEFAULT_CONFIG: PluginConfig = {
  enabled: false,
  token: '',
  email: '',
  password: '',
  lucky_mode: false,
  maximum_wheel: false,
  cron: '30 9 * * *',
  retry: 2,
  retry_interval: 10,
  notify: true,
  proxy: '',
  use_system_proxy: true,
  onlyonce: false,
};
export const cloneConfig = (value?: PluginConfig): PluginConfig =>
  JSON.parse(JSON.stringify({ ...DEFAULT_CONFIG, ...value })) as PluginConfig;
export const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value);
export const errorMessage = (error: unknown): string =>
  error instanceof Error ? error.message : String(error || '请求失败');
export function pluginPath(id: string, suffix = ''): string {
  if (!id) throw new Error('宿主未提供插件实例 ID');
  return `plugin/${encodeURIComponent(id)}${suffix}`;
}

/** 每次调用只发送一次；超时/失败不自动重试，避免重复签到或消耗积分。 */
export async function requestHost(
  api: HostApi,
  method: 'get' | 'put' | 'post',
  path: string,
  payload?: Record<string, unknown>,
  signal?: AbortSignal,
  timeoutMs = 30_000,
): Promise<unknown> {
  if (signal?.aborted) throw new Error('请求已取消');
  const response = await new Promise<unknown>((resolve, reject) => {
    const cleanup = () => {
      clearTimeout(timer);
      signal?.removeEventListener('abort', abort);
    };
    const abort = () => {
      cleanup();
      reject(new Error('请求已取消'));
    };
    const timer = setTimeout(() => {
      cleanup();
      reject(new Error('请求超时；结果可能仍在处理中，请先刷新本地记录，勿重复执行。'));
    }, timeoutMs);
    signal?.addEventListener('abort', abort, { once: true });
    Promise.resolve()
      .then(() => {
        if (signal?.aborted) throw new Error('请求已取消');
        if (method === 'get') {
          if (!api.get) throw new Error('宿主未提供 GET API');
          return api.get(path);
        }
        const invoke = api[method];
        if (!invoke) throw new Error(`宿主未提供 ${method.toUpperCase()} API`);
        return invoke.call(api, path, payload ?? {});
      })
      .then(
        (value) => {
          cleanup();
          resolve(value);
        },
        (error) => {
          cleanup();
          reject(error);
        },
      );
  });
  // 同时兼容宿主已解包响应及 Axios 响应，不吞掉插件自身的 code/msg。
  let result = response;
  if (isRecord(result) && 'status' in result && 'data' in result) result = result.data;
  if (isRecord(result) && result.success === false)
    throw new Error(String(result.message || result.msg || '请求失败'));
  if (isRecord(result) && result.success === true && 'data' in result) result = result.data;
  if (isRecord(result) && 'code' in result) {
    if (result.code !== 0) throw new Error(String(result.msg || '操作失败'));
    return result.data ?? result;
  }
  return result;
}

export function configFromResponse(value: unknown): PluginConfig {
  if (!isRecord(value)) throw new Error('宿主配置格式无效');
  if (isRecord(value.data)) return configFromResponse(value.data);
  if ('model' in value || 'default_config' in value || 'config' in value) {
    return {
      ...(isRecord(value.default_config) ? value.default_config : {}),
      ...(isRecord(value.model) ? value.model : {}),
      ...(isRecord(value.config) ? value.config : {}),
    };
  }
  return { ...value };
}

export async function readFullConfig(
  api: HostApi,
  id: string,
  signal?: AbortSignal,
): Promise<PluginConfig> {
  pluginPath(id);
  const [form, current] = await Promise.all([
    requestHost(api, 'get', `plugin/form/${encodeURIComponent(id)}`, undefined, signal),
    requestHost(api, 'get', pluginPath(id), undefined, signal),
  ]);
  return { ...DEFAULT_CONFIG, ...configFromResponse(form), ...configFromResponse(current) };
}

export function numberOrNull(value: unknown): number | null {
  if (value === null || value === undefined || value === '' || typeof value === 'boolean')
    return null;
  const number = Number(value);
  return Number.isFinite(number) ? number : null;
}
const textOrNull = (value: unknown): string | null => (typeof value === 'string' ? value : null);
export function accountFromResponse(value: unknown): Account {
  if (!isRecord(value)) throw new Error('账号信息格式无效');
  return {
    nickname: textOrNull(value.nickname),
    email: textOrNull(value.email),
    points: numberOrNull(value.points),
    consecutive: numberOrNull(value.consecutive),
    last_signin_date: textOrNull(value.last_signin_date),
  };
}

// 后端与页面都用它表示没有数据。
export const EMPTY_TEXT = '—';
const numberFormat = new Intl.NumberFormat('zh-CN');

function display(value: unknown): string {
  if (value === null || value === undefined || value === '') return EMPTY_TEXT;
  if (typeof value === 'number') return numberFormat.format(value);
  return String(value);
}

/** 把后端保存的签到记录投影成两页结构需要的白名单字段。 */
interface StoredRecord {
  date: string;
  time: string;
  mode: string;
  tier: string;
  award: number | null;
  balance: number | null;
  streak: number | null;
  success: boolean;
  already: boolean;
}

function storedRecords(value: unknown): StoredRecord[] {
  if (!Array.isArray(value)) return [];
  return value.filter(isRecord).map((row) => ({
    date: String(row.date ?? ''),
    time: String(row.time ?? ''),
    mode: String(row.mode ?? ''),
    tier: String(row.tier ?? ''),
    award: numberOrNull(row.award),
    streak: numberOrNull(row.streak),
    balance: numberOrNull(row.balance),
    success: row.success === true,
    already: row.already === true,
  }));
}

function retryFrom(value: unknown): RetryState | undefined {
  if (!isRecord(value)) return undefined;
  const count = numberOrNull(value.count);
  const interval = numberOrNull(value.interval);
  const budget = numberOrNull(value.budget);
  const attempts = numberOrNull(value.attempts);
  // 后端已做范围校验；这里兜底旧版或异常响应，0 次重试仍然保留。
  const safeCount =
    count !== null && count >= 0 && count <= 5 ? count : (DEFAULT_CONFIG.retry ?? 2);
  return {
    count: safeCount,
    interval:
      interval !== null && interval >= 1 && interval <= 240
        ? interval
        : (DEFAULT_CONFIG.retry_interval ?? 10),
    budget: budget !== null && budget >= 1 ? budget : safeCount + 1,
    attempts: attempts !== null && attempts >= 0 ? attempts : 0,
    next_at: textOrNull(value.next_at),
  };
}

function modeLabel(mode: string): string {
  if (mode === 'lucky') return '运气签';
  if (mode === 'normal') return '普通签';
  return mode || '';
}

const TIER_LABELS: Record<string, string> = {
  jackpot: '大奖',
  normal: '平手',
  blank: '空签',
  penalty: '倒霉',
};
function tierLabel(tier: string): string {
  return TIER_LABELS[tier] ?? tier;
}

function statusOf(record: StoredRecord): RecordStatus {
  if (!record.success) return 'failed';
  return record.already ? 'already' : 'success';
}

function statusText(record: StoredRecord): string {
  if (!record.success) return '❌ 签到失败';
  return record.already ? '✅ 已签到' : '✅ 签到成功';
}

/**
 * 只读工作台：后端返回本地保存的签到记录与账号缓存，这里投影成「状态页」需要的
 * 站点卡与记录表，不含凭证。打开页面不会触发签到或访问站点。
 */
export function workbenchFromResponse(value: unknown): Workbench {
  if (!isRecord(value) || !Array.isArray(value.records) || typeof value.today !== 'string')
    throw new Error('工作台数据格式无效，请确认后端已更新。');
  const today = value.today;
  const retry = retryFrom(value.retry);
  const rows = storedRecords(value.records);
  const account = isRecord(value.account) ? accountFromResponse(value.account) : null;

  const todayRows = rows.filter((row) => row.date === today);
  const signedToday = todayRows.some((row) => row.success);
  const failedToday = todayRows.some((row) => !row.success);
  const lastRow = rows[0];
  const lastSuccess = rows.find((row) => row.success && !row.already);
  const latestBalance =
    account?.points ?? rows.find((row) => row.balance !== null)?.balance ?? null;

  const status = signedToday
    ? lastRow?.already
      ? '✅ 已签到'
      : '✅ 签到成功'
    : failedToday
      ? '❌ 最近签到失败'
      : '尚未执行';

  const overview: OverviewItem[] = [
    { label: '账号', value: account?.nickname || EMPTY_TEXT },
    { label: '积分', value: display(latestBalance) },
    {
      label: '连续签到',
      value: account?.consecutive != null ? `${display(account.consecutive)} 天` : EMPTY_TEXT,
    },
    {
      label: '最近签到',
      value: account?.last_signin_date || lastRow?.date || EMPTY_TEXT,
    },
    {
      label: '最近奖励',
      value: lastSuccess ? display(lastSuccess.award) : EMPTY_TEXT,
    },
    {
      label: '失败重试',
      value:
        retry === undefined
          ? EMPTY_TEXT
          : retry.count === 0
            ? '不重试'
            : `${retry.count} 次 · 间隔 ${retry.interval} 分钟`,
    },
  ];

  const recentRows = rows
    .slice(0, 10)
    .map((row) => [
      row.date || EMPTY_TEXT,
      row.time || EMPTY_TEXT,
      [modeLabel(row.mode), tierLabel(row.tier)].filter(Boolean).join(' · ') || EMPTY_TEXT,
      row.award === null ? EMPTY_TEXT : `${row.award > 0 ? '+' : ''}${row.award}`,
      row.balance === null ? EMPTY_TEXT : String(row.balance),
      statusText(row).replace(/^[^\s]+\s/, ''),
    ]);

  const records: SigninRecord[] = rows.map((row) => ({
    forum: '癫影',
    time: [row.date, row.time].filter(Boolean).join(' ') || EMPTY_TEXT,
    status: statusOf(row),
    message: [modeLabel(row.mode), tierLabel(row.tier)].filter(Boolean).join(' · ') || EMPTY_TEXT,
    reward: row.award === null ? '' : `${row.award > 0 ? '+' : ''}${row.award}`,
    points: row.balance === null ? '' : String(row.balance),
    streak: row.streak === null ? '' : `${row.streak} 天`,
  }));

  return {
    enabled: value.enabled === true,
    updated_at: typeof value.updated_at === 'string' ? value.updated_at : '',
    forums: [
      {
        key: 'dian',
        title: '癫影',
        icon: '癫',
        domain: 'm.dian115.com',
        enabled: value.enabled === true,
        ready: value.configured === true || account !== null,
        running: value.running === true,
        cron: String(value.cron ?? DEFAULT_CONFIG.cron),
        today: signedToday ? '已签到' : failedToday ? '未知（签到失败）' : '未签到',
        status,
        tone: signedToday ? 'success' : failedToday ? 'error' : 'grey',
        updated_at: typeof value.updated_at === 'string' ? value.updated_at : '',
        overview,
        recent: {
          headers: ['日期', '时间', '模式', '积分', '余额', '状态'],
          rows: recentRows,
        },
      },
    ],
    records,
    retry,
  };
}
