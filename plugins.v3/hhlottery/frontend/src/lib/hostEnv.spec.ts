import { beforeEach, describe, expect, it, vi } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

// hostEnv 在模块加载时读取一次宿主标记，因此每个场景都要重置模块缓存后重新导入。
const modulePath = '../lib/hostEnv';

async function loadEnvironment(attributes: Record<string, string>, bridge = false) {
  const root = document.documentElement;
  for (const key of Object.keys(root.dataset)) {
    if (key.startsWith('mpShell')) delete root.dataset[key];
  }
  for (const [key, value] of Object.entries(attributes)) root.dataset[key] = value;
  if (bridge) {
    (window as unknown as Record<string, unknown>).MoviePilotNative = { postMessage: () => {} };
  } else {
    delete (window as unknown as Record<string, unknown>).MoviePilotNative;
  }
  vi.resetModules();
  const module = await import(modulePath);
  return module.hostEnvironment.value;
}

beforeEach(() => {
  vi.resetModules();
});

describe('hostEnv', () => {
  it('识别 App 本地联邦壳与 iOS 平台', async () => {
    const env = await loadEnvironment({
      mpShellPlatform: 'ios',
      mpShellTheme: 'dark',
      mpShellViewport: 'mobile-portrait',
    });
    expect(env.isApp).toBe(true);
    expect(env.isShell).toBe(true);
    expect(env.platform).toBe('ios');
    expect(env.theme).toBe('dark');
    expect(env.isMobileViewport).toBe(true);
  });

  it('只有原生桥、没有壳标记时按兼容容器处理', async () => {
    const env = await loadEnvironment({}, true);
    expect(env.isApp).toBe(true);
    expect(env.isShell).toBe(false);
    expect(env.platform).toBe('web');
  });

  it('浏览器宿主不带 App 标记时保持网页模式', async () => {
    const env = await loadEnvironment({});
    expect(env.isApp).toBe(false);
    expect(env.isShell).toBe(false);
    expect(env.theme).toBeNull();
  });

  it('App 端样式用 data-host 接管满幅布局与安全区', () => {
    const css = readFileSync(resolve(__dirname, '../styles.css'), 'utf8');
    expect(css).toContain("[data-host='app']");
    expect(css).toContain('position: fixed');
    expect(css).toContain('var(--mp-safe-top');
    expect(css).toContain('border-radius: 0');
  });
});
