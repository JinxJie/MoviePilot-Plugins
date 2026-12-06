import { describe, expect, it } from 'vitest';
import { cloneConfig, snapshotFromResponse } from './api';
import { previewSnapshot } from '../dev/fixtures';

describe('QingWa workbench projection', () => {
  it('uses the same safe defaults as the backend and preserves explicit zero values', () => {
    expect(cloneConfig(undefined)).toMatchObject({
      enabled: false,
      onlyonce: false,
      batch_size: 1,
      max_count: 1,
      reserve_beans: 2500,
    });
    expect(cloneConfig({ reserve_beans: 0, max_count: 0 })).toMatchObject({
      reserve_beans: 0,
      max_count: 0,
    });
  });

  it('uses the default fee only when absent and preserves a dynamic or unknown fee', () => {
    expect(snapshotFromResponse({}).cost_per_draw).toBe(2500);
    expect(snapshotFromResponse({ cost_per_draw: 3100 }).cost_per_draw).toBe(3100);
    expect(snapshotFromResponse({ cost_per_draw: null }).cost_per_draw).toBeNull();
  });

  it('projects badge rules and prize types without adding theoretical currency income', () => {
    const input = structuredClone(previewSnapshot);
    input.rules.badge_conversion_bonus = 120000;
    input.today.earned = 0;
    input.prizes = [{ name: '徽章', type: 'badge', count: 1, total: 1, value: 100000 }];
    const snapshot = snapshotFromResponse(input);
    expect(snapshot.rules.badge_conversion_bonus).toBe(120000);
    expect(snapshot.rules.vip_conversion_bonus).toBe(250000);
    expect(snapshot.prizes[0].type).toBe('badge');
    expect(snapshot.today.earned).toBe(0);
    expect(snapshotFromResponse({ rules: {} }).rules).toMatchObject({
      badge_conversion_bonus: 100000,
      vip_conversion_bonus: 250000,
    });
  });

  it('keeps the local ledger while independently projecting site errors and omitting unknown data', () => {
    const snapshot = snapshotFromResponse({ ...previewSnapshot, cookie: 'private-cookie' });
    expect(snapshot.records).toHaveLength(3);
    expect(snapshot.site_records.error).toContain('HTTP 500');
    expect(snapshot).not.toHaveProperty('cookie');
  });
});
