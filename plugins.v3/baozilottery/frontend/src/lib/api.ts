import type {
  HostApi,
  PluginConfig,
  RoundRecord,
  Summary,
  WorkbenchSnapshot,
  WorkbenchState,
} from '../types';

export const REQUEST_TIMEOUT_MS = 10_000;

export const DEFAULT_CONFIG: PluginConfig = {
  enabled: false,
  cron: '0 10 * * *',
  cookie_source: 'manual',
  cookie: '',
  mode: 'auto',
  count: 50,
  maximum: false,
  continuous: false,
  reserve: 0,
  interval: 8,
  notify: true,
  notify_interval: 100,
  grand_stop: false,
  big_prize_keywords: '1000000,勋章',
  clean_mail: false,
  auto_reclaim: false,
  confirm_unknown: false,
  use_system_proxy: false,
  proxy: '',
  onlyonce: false,
  stop_current: false,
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
    const finish = (callback: (value: never) => void, value: unknown) => {
      if (settled) return;
      settled = true;
      cleanup();
      callback(value as never);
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

function earnings(source: Record<string, unknown>, combinedMagic: unknown) {
  return {
    // 旧响应只提供抽奖魔力；不从奖品或余额变化猜测回收收入。
    draw_magic: numeric(source.draw_magic ?? combinedMagic),
    reclaim_count: numeric(source.reclaim_count),
    reclaim_magic: numeric(source.reclaim_magic),
    invite_conversion_count: numeric(source.invite_conversion_count),
    invite_conversion_magic: numeric(source.invite_conversion_magic),
    reclaim_unconfirmed: numeric(source.reclaim_unconfirmed),
  };
}

function summary(value: unknown): Summary {
  const source = isRecord(value) ? value : {};
  return {
    rounds: numeric(source.rounds),
    count: numeric(source.count),
    cost: numeric(source.cost),
    magic: numeric(source.magic),
    ...earnings(source, source.magic),
    pnl: numeric(source.pnl),
    wins: numeric(source.wins),
    thankyou: numeric(source.thankyou),
  };
}

const validStates: WorkbenchState[] = ['idle', 'running', 'stopping'];

function prizeTuple(value: unknown): [string, number] | null {
  if (!Array.isArray(value) || value.length < 2) return null;
  const name = text(value[0]);
  const count = numeric(value[1]);
  return name && count > 0 ? [name, count] : null;
}

function record(value: Record<string, unknown>): RoundRecord {
  return {
    number: typeof value.number === 'number' ? value.number : undefined,
    id: typeof value.id === 'number' ? value.id : undefined,
    type: value.type === 'reclaim' ? 'reclaim' : undefined,
    time: text(value.time),
    count: numeric(value.count),
    cost: numeric(value.cost),
    earned: numeric(value.earned),
    draw_magic: numeric(value.draw_magic ?? value.earned),
    reclaim_count: numeric(value.reclaim_count),
    reclaim_magic: numeric(value.reclaim_magic),
    pnl: numeric(value.pnl),
    balance: nullableNumeric(value.balance),
    prizes: Array.isArray(value.prizes)
      ? value.prizes.map(prizeTuple).filter((item): item is [string, number] => item !== null)
      : [],
  };
}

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
    starting: Boolean(value.starting),
    pending: Boolean(value.pending),
    pending_detail: typeof value.pending_detail === 'string' ? value.pending_detail : null,
    unknown_guard: Boolean(value.unknown_guard),
    enabled: Boolean(value.enabled),
    error: value.error == null ? null : String(value.error),
    last_stop_reason: text(value.last_stop_reason) || null,
    balance: {
      value: nullableNumeric(balance.value),
      time: typeof balance.time === 'string' ? balance.time : null,
    },
    today: summary(value.today),
    total: summary(value.total),
    daily: daily
      .filter(isRecord)
      .map((item) => ({
        date: text(item.date),
        count: numeric(item.count),
        cost: numeric(item.cost),
        magic: numeric(item.magic),
        ...earnings(item, item.magic),
        pnl: numeric(item.pnl),
      }))
      .filter((item) => item.date),
    prizes: prizes
      .filter(isRecord)
      .map((item) => ({
        name: text(item.name),
        type: text(item.type),
        count: numeric(item.count),
      }))
      .filter((item) => item.name && item.count > 0),
    records: records.filter(isRecord).map(record),
    scope: {
      limit: numeric(scope.limit),
      rounds: numeric(scope.rounds),
      from: typeof scope.from === 'string' ? scope.from : null,
      to: typeof scope.to === 'string' ? scope.to : null,
    },
    next_run: typeof value.next_run === 'string' ? value.next_run : null,
    interval: numeric(value.interval) || 8,
    mode: text(value.mode) || 'auto',
  };
}

export function cloneConfig(value: PluginConfig | undefined): PluginConfig {
  return { ...DEFAULT_CONFIG, ...(value ?? {}) };
}

export function pluginPath(pluginId: string | undefined, suffix = ''): string {
  if (!pluginId) throw new Error('缺少当前插件实例 ID');
  return `plugin/${encodeURIComponent(pluginId)}${suffix}`;
}
