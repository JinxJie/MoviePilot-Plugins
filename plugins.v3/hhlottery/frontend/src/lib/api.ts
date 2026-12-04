import type { HostApi, PluginConfig, Summary, WorkbenchSnapshot, WorkbenchState } from '../types';

export const REQUEST_TIMEOUT_MS = 10_000;

export const DEFAULT_CONFIG: PluginConfig = {
  enabled: false,
  cron: '5 0 * * *',
  cookie_source: 'site',
  host: 'hhanclub.net',
  cookie: '',
  site_url: 'https://hhanclub.net',
  interval: 8,
  max_count: 0,
  reserve_beans: 0,
  notify: true,
  notify_interval: 100,
  clean_mail: true,
  onlyonce: false,
  stop_current: false,
  save_epoch: 0,
  save_id: '',
  current_save_version: '',
  grand_stop: true,
  gambler_mode: false,
  big_prize_keywords: 'VIP,邀请,780000',
};

export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

export function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error || '未知错误');
}

function apiFunction(
  api: HostApi | undefined,
  method: 'get' | 'post' | 'put',
): (path: string, payload?: Record<string, unknown>) => Promise<unknown> {
  if (method === 'get') {
    const get = api?.get;
    if (typeof get !== 'function') throw new Error('宿主未提供 GET API');
    return (path) => get.call(api, path);
  }
  const write = api?.[method];
  if (typeof write !== 'function') throw new Error(`宿主未提供 ${method.toUpperCase()} API`);
  return (path, payload = {}) => write.call(api, path, payload);
}

/** 带可取消超时的宿主 API 请求，组件卸载时可清理计时器。 */
export async function requestHost(
  api: HostApi | undefined,
  method: 'get' | 'post' | 'put',
  path: string,
  payload?: Record<string, unknown>,
  signal?: AbortSignal,
  timeoutMs = REQUEST_TIMEOUT_MS,
): Promise<unknown> {
  const invoke = apiFunction(api, method);
  const request = Promise.resolve().then(() => invoke(path, payload));
  const response = await new Promise<unknown>((resolve, reject) => {
    let settled = false;
    const cleanup = () => {
      clearTimeout(timeout);
      signal?.removeEventListener('abort', abort);
    };
    const finish = (callback: (value: any) => void, value: unknown) => {
      if (settled) return;
      settled = true;
      cleanup();
      callback(value);
    };
    const abort = () => finish(reject, new Error('请求已取消'));
    const timeout = setTimeout(() => finish(reject, new Error('请求超时，请稍后重试')), timeoutMs);
    if (signal?.aborted) {
      abort();
      return;
    }
    signal?.addEventListener('abort', abort, { once: true });
    request.then(
      (value) => finish(resolve, value),
      (error) => finish(reject, error),
    );
  });

  const envelope =
    isRecord(response) && isRecord(response.data) && 'status' in response
      ? response.data
      : response;
  if (isRecord(envelope) && envelope.success === false) {
    throw new Error(String(envelope.message || '请求失败'));
  }
  if (isRecord(envelope) && envelope.success === true && envelope.data !== undefined) {
    return envelope.data;
  }
  return envelope;
}

export function configFromResponse(value: unknown): PluginConfig {
  if (!isRecord(value)) throw new Error('宿主返回的配置格式无效');
  for (const key of ['config', 'model', 'data']) {
    const nested = value[key];
    if (isRecord(nested) && Object.keys(nested).some((item) => item !== 'success')) {
      return cloneConfig(nested as PluginConfig);
    }
  }
  return cloneConfig(value as PluginConfig);
}

function numeric(value: unknown): number {
  const result = Number(value);
  return Number.isFinite(result) ? result : 0;
}

function nullableNumeric(value: unknown): number | null {
  if (value === null || value === undefined || value === '') return null;
  const result = Number(value);
  return Number.isFinite(result) ? result : null;
}

function text(value: unknown): string {
  return typeof value === 'string' ? value : '';
}

function summary(value: unknown): Summary {
  const source = isRecord(value) ? value : {};
  return {
    rounds: numeric(source.rounds),
    count: numeric(source.count),
    cost: numeric(source.cost),
    earned: numeric(source.earned),
    pnl: numeric(source.pnl),
    wins: numeric(source.wins),
  };
}

const validStates: WorkbenchState[] = ['idle', 'queued', 'running', 'stopping'];

/** 校验并投影插件只读工作台快照，未识别字段不会进入视图。 */
export function snapshotFromResponse(value: unknown): WorkbenchSnapshot {
  if (!isRecord(value)) throw new Error('工作台接口返回的数据格式无效');
  const state = validStates.includes(value.state as WorkbenchState)
    ? (value.state as WorkbenchState)
    : 'idle';
  const balance = isRecord(value.balance) ? value.balance : {};
  const scope = isRecord(value.scope) ? value.scope : {};
  const daily = Array.isArray(value.daily) ? value.daily : [];
  const prizes = Array.isArray(value.prizes) ? value.prizes : [];
  const records = Array.isArray(value.records) ? value.records : [];

  return {
    state,
    running: Boolean(value.running),
    pending: Boolean(value.pending),
    error: value.error == null ? null : String(value.error),
    balance: {
      value: nullableNumeric(balance.value),
      time: typeof balance.time === 'string' ? balance.time : null,
    },
    today: summary(value.today),
    retained: summary(value.retained),
    // 旧后端没有 total 字段时退回保留轮次，避免整块面板空白。
    total: summary(value.total ?? value.retained),
    daily: daily.filter(isRecord).map((item) => ({
      date: text(item.date),
      count: numeric(item.count),
      cost: numeric(item.cost),
      earned: numeric(item.earned),
      pnl: numeric(item.pnl),
    })),
    prizes: prizes.filter(isRecord).map((item) => ({
      name: text(item.name),
      type: text(item.type),
      count: numeric(item.count),
      total: numeric(item.total),
      value: numeric(item.value),
    })),
    records: records.filter(isRecord).map((item) => ({
      number: typeof item.number === 'number' ? item.number : undefined,
      time: text(item.time),
      count: numeric(item.count),
      cost: numeric(item.cost),
      earned: numeric(item.earned),
      pnl: numeric(item.pnl),
      balance: nullableNumeric(item.balance),
      stop_reason: text(item.stop_reason),
      status: text(item.status),
      wins: numeric(item.wins),
      prizes: isRecord(item.prizes) ? item.prizes : {},
    })),
    scope: {
      limit: numeric(scope.limit),
      rounds: numeric(scope.rounds),
      from: typeof scope.from === 'string' ? scope.from : null,
      to: typeof scope.to === 'string' ? scope.to : null,
    },
    next_run: typeof value.next_run === 'string' ? value.next_run : null,
  };
}

export function cloneConfig(value: PluginConfig | undefined): PluginConfig {
  return { ...DEFAULT_CONFIG, ...(value ?? {}) };
}

export function pluginPath(pluginId: string | undefined, suffix = ''): string {
  if (!pluginId) throw new Error('缺少当前插件实例 ID');
  return `plugin/${encodeURIComponent(pluginId)}${suffix}`;
}

export function pluginFormPath(pluginId: string | undefined): string {
  if (!pluginId) throw new Error('缺少当前插件实例 ID');
  return `plugin/form/${encodeURIComponent(pluginId)}`;
}
