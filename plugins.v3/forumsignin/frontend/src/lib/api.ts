import type { Config, HostApi, Workbench, ForumSnapshot, SigninRecord } from '../types';

export const DEFAULT_CONFIG: Config = {
  enabled: false,
  notify_mode: 'failure',
  onlyonce: false,
  refresh_now: false,
  retry_count: 2,
  retry_interval: 10,
  jitter_minutes: 30,
  history_days: 30,
  use_proxy: false,
  inv_enabled: false,
  inv_cookie: '',
  inv_username: '',
  inv_password: '',
  inv_cron: '0 9 * * *',
  inv_use_browser: false,
  fc_enabled: false,
  fc_api_key: '',
  fc_cron: '30 8 * * *',
  hb_enabled: false,
  hb_api_key: '',
  hb_cron: '30 8 * * *',
};

export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

export function unwrap(value: unknown): unknown {
  const response =
    isRecord(value) && isRecord(value.data) && 'status' in value ? value.data : value;
  if (isRecord(response) && response.success === false) {
    throw new Error(String(response.message || '请求失败'));
  }
  if (isRecord(response) && response.success === true && response.data !== undefined) {
    return response.data;
  }
  return response;
}

export function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error || '未知错误');
}

export function pluginPath(pluginId: string): string {
  if (!pluginId) throw new Error('缺少当前插件实例 ID');
  return `plugin/${encodeURIComponent(pluginId)}`;
}

export function configFromResponse(value: unknown): Config {
  const payload = unwrap(value);
  if (!isRecord(payload)) throw new Error('宿主返回的配置格式无效');
  for (const key of ['config', 'model', 'data']) {
    if (isRecord(payload[key])) return payload[key] as Config;
  }
  return payload;
}

export async function requestHost(
  api: HostApi | undefined,
  method: 'get' | 'put',
  path: string,
  payload?: Record<string, unknown>,
): Promise<unknown> {
  let timer: ReturnType<typeof setTimeout> | undefined;
  try {
    const request = method === 'get' ? api?.get?.(path) : api?.put?.(path, payload ?? {});
    if (!request) throw new Error(`宿主未提供 ${method.toUpperCase()} API`);
    return unwrap(
      await Promise.race([
        request,
        new Promise<never>((_, reject) => {
          timer = setTimeout(() => reject(new Error('请求超时，请重试')), 10000);
        }),
      ]),
    );
  } finally {
    clearTimeout(timer);
  }
}

function text(value: unknown): string {
  return value === null || value === undefined ? '' : String(value);
}

function normalizeForum(value: unknown): ForumSnapshot {
  const source = isRecord(value) ? value : {};
  const recent = isRecord(source.recent) ? source.recent : {};
  const overview = Array.isArray(source.overview) ? source.overview : [];
  return {
    key: text(source.key),
    title: text(source.title) || text(source.key),
    icon: text(source.icon),
    enabled: Boolean(source.enabled),
    ready: Boolean(source.ready),
    running: Boolean(source.running),
    cron: text(source.cron),
    today: (typeof source.today === 'number' ? source.today : text(source.today)) as
      | string
      | number,
    status: text(source.status),
    tone: text(source.tone),
    updated_at: text(source.updated_at),
    overview: overview.filter(isRecord).map((item) => ({
      label: text(item.label),
      value: typeof item.value === 'number' ? item.value : text(item.value),
    })),
    recent: {
      headers: Array.isArray(recent.headers) ? recent.headers.map(text) : [],
      rows: Array.isArray(recent.rows)
        ? recent.rows.map((row) => (Array.isArray(row) ? row.map(text) : []))
        : [],
    },
  };
}

function normalizeRecord(value: unknown): SigninRecord {
  const source = isRecord(value) ? value : {};
  return {
    forum: text(source.forum),
    time: text(source.time),
    status: text(source.status),
    message: text(source.message),
    reward: text(source.reward),
    points: text(source.points),
    streak: text(source.streak),
  };
}

export function workbenchFromResponse(value: unknown): Workbench {
  const payload = unwrap(value);
  if (!isRecord(payload)) throw new Error('工作台接口返回的数据格式无效');
  return {
    enabled: Boolean(payload.enabled),
    updated_at: text(payload.updated_at),
    forums: Array.isArray(payload.forums) ? payload.forums.map(normalizeForum) : [],
    records: Array.isArray(payload.records) ? payload.records.map(normalizeRecord) : [],
  };
}
