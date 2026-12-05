import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  accountFromResponse,
  configFromResponse,
  DEFAULT_CONFIG,
  readFullConfig,
  requestHost,
  workbenchFromResponse,
} from '../api';
import { previewWorkbench } from '../dev/fixtures';

afterEach(() => vi.useRealTimers());
describe('host request contract', () => {
  it('unwraps host and plugin envelopes while preserving zero balance', async () => {
    const api = {
      get: vi.fn(async () => ({
        status: 200,
        data: {
          success: true,
          data: { code: 0, msg: '', data: { nickname: '测试', points: 0, consecutive: 0 } },
        },
      })),
    };
    expect(accountFromResponse(await requestHost(api, 'get', 'plugin/test/account'))).toMatchObject(
      { points: 0, consecutive: 0, nickname: '测试' },
    );
    expect(api.get).toHaveBeenCalledTimes(1);
  });
  it('reports inner code errors and host failure messages', async () => {
    const get = vi
      .fn()
      .mockResolvedValueOnce({ success: true, data: { code: 1, msg: 'Token 已过期' } })
      .mockResolvedValueOnce({ success: false, message: '无权限' });
    await expect(requestHost({ get }, 'get', 'plugin/id/account')).rejects.toThrow('Token 已过期');
    await expect(requestHost({ get }, 'get', 'plugin/id')).rejects.toThrow('无权限');
    expect(get).toHaveBeenCalledTimes(2);
  });
  it('does not retry rejected or timed out writes', async () => {
    vi.useFakeTimers();
    const post = vi
      .fn()
      .mockRejectedValueOnce(new Error('网络错误'))
      .mockImplementationOnce(() => new Promise(() => {}));
    await expect(requestHost({ post }, 'post', 'plugin/id/signin')).rejects.toThrow('网络错误');
    const pending = requestHost({ post }, 'post', 'plugin/id/signin');
    const assertion = expect(pending).rejects.toThrow('结果可能仍在处理中');
    await vi.advanceTimersByTimeAsync(30_001);
    await assertion;
    expect(post).toHaveBeenCalledTimes(2);
  });
  it('merges form defaults, model and current config including unknown fields and zero retries', async () => {
    const get = vi.fn(async (path: string) =>
      path.startsWith('plugin/form/')
        ? {
            success: true,
            data: {
              default_config: { ...DEFAULT_CONFIG, future_default: 'kept' },
              model: { retry: 5, retry_interval: 30, hidden: { state: 4 } },
            },
          }
        : { success: true, data: { retry: 0, future_current: 'also-kept' } },
    );
    const config = await readFullConfig({ get }, 'Dian/id');
    expect(get.mock.calls.map(([path]) => path)).toEqual([
      'plugin/form/Dian%2Fid',
      'plugin/Dian%2Fid',
    ]);
    expect(config).toMatchObject({
      retry: 0,
      retry_interval: 30,
      notify: true,
      use_system_proxy: true,
      future_default: 'kept',
      hidden: { state: 4 },
      future_current: 'also-kept',
    });
    expect(configFromResponse({ data: { config: { retry: 0 } } })).toEqual({ retry: 0 });
  });
  it('projects the local workbench into one site card and a record table', () => {
    const workbench = workbenchFromResponse(structuredClone(previewWorkbench));
    expect(workbench.enabled).toBe(true);
    expect(workbench.forums).toHaveLength(1);
    const site = workbench.forums[0];
    expect(site).toMatchObject({
      key: 'dian',
      title: '癫影',
      ready: true,
      running: false,
      today: '已签到',
      tone: 'success',
      cron: '30 9 * * *',
    });
    expect(site.overview.map((item) => item.label)).toEqual([
      '账号',
      '积分',
      '连续签到',
      '最近签到',
      '最近奖励',
      '失败重试',
    ]);
    expect(site.overview[1].value).toBe('125');
    expect(site.overview[5].value).toBe('2 次 · 间隔 10 分钟');
    expect(site.recent.rows[0]).toEqual([
      '2026-12-05',
      '09:30:08',
      '普通签',
      '+5',
      '125',
      '签到成功',
    ]);
    expect(workbench.records.map((record) => record.status)).toEqual([
      'success',
      'success',
      'failed',
    ]);
    expect(workbench.records[0]).toMatchObject({
      forum: '癫影',
      time: '2026-12-05 09:30:08',
      reward: '+5',
      points: '125',
      streak: '7 天',
    });
    expect(workbench.retry).toEqual({
      count: 2,
      interval: 10,
      budget: 3,
      attempts: 1,
      next_at: null,
    });
  });
  it('keeps zero retry, falls back on out-of-range retry fields and rejects invalid workbenches', () => {
    const raw = structuredClone(previewWorkbench) as unknown as Record<string, unknown>;
    raw.retry = { count: 0, interval: 0, attempts: -1 };
    expect(workbenchFromResponse(raw).retry).toEqual({
      count: 0,
      interval: 10,
      budget: 1,
      attempts: 0,
      next_at: null,
    });
    delete raw.retry;
    expect(workbenchFromResponse(raw).retry).toBeUndefined();
    expect(() => workbenchFromResponse({ enabled: true })).toThrow('工作台数据格式无效');
  });
  it('marks an unconfigured site and a failed latest attempt in the status card', () => {
    const raw = structuredClone(previewWorkbench) as unknown as Record<string, unknown>;
    raw.configured = false;
    raw.records = [
      {
        date: '2026-12-05',
        time: '09:30:00',
        mode: 'normal',
        success: false,
        already: false,
      },
    ];
    const site = workbenchFromResponse(raw).forums[0];
    expect(site.ready).toBe(false);
    expect(site.today).toBe('未知（签到失败）');
    expect(site.status).toBe('❌ 最近签到失败');
    expect(site.tone).toBe('error');
    expect(site.overview[0].value).toBe('—');
  });
});
