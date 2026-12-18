import { describe, expect, it, vi } from 'vitest';
import { load, type Host } from './model';

function host(days = 7): Host {
  const get = vi.fn(async (path: string) => {
    if (path.endsWith('/preferences')) return { success: true, data: { days } };
    return {
      success: true,
      data: { today: '2026-12-18', sites: [], next_day_at: '', revision: 'r1' },
    };
  });
  return { api: { get, put: vi.fn() }, pluginId: 'SiteInsights' };
}

describe('snapshot loading', () => {
  it('uses the configured default period on first paint', async () => {
    const h = host(30);
    const result = await load(h);
    expect(h.api.get).toHaveBeenNthCalledWith(1, 'plugin/SiteInsights/preferences');
    expect(h.api.get).toHaveBeenNthCalledWith(2, 'plugin/SiteInsights/snapshot?days=30');
    expect(result.data.revision).toBe('r1');
  });

  it('honors an explicit longer period', async () => {
    const h = host(7);
    await load(h, 365);
    expect(h.api.get).toHaveBeenLastCalledWith('plugin/SiteInsights/snapshot?days=365');
  });
});

it('reuses the current config when loading more history', async () => {
  const h = host(7);
  const config = (await load(h)).config;
  (h.api.get as ReturnType<typeof vi.fn>).mockClear();
  await load(h, 365, config);
  expect(h.api.get).toHaveBeenCalledTimes(1);
  expect(h.api.get).toHaveBeenCalledWith('plugin/SiteInsights/snapshot?days=365');
});
