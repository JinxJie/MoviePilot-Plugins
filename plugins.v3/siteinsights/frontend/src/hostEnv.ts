import {
  computed,
  inject,
  onActivated,
  onBeforeUnmount,
  onDeactivated,
  readonly,
  ref,
  watch,
} from 'vue';
import type { HostSdk } from './model';

/** App 本地联邦壳在 `<html>` 上写入的标记属性。 */
const SHELL_ATTRIBUTES = [
  'data-mp-shell-platform',
  'data-mp-shell-surface',
  'data-mp-shell-theme',
  'data-mp-shell-viewport',
] as const;

export type HostPlatform = 'ios' | 'android' | 'harmony' | 'web';

export interface HostEnvironment {
  /** 是否运行在 MoviePilot App（本地联邦壳或兼容网页容器）中。 */
  isApp: boolean;
  /** 是否 App 本地联邦壳：只有这一层可以按系统弹窗做满幅布局。 */
  isShell: boolean;
  platform: HostPlatform;
  /** App 当前主题；浏览器宿主为 null，由插件自己决定。 */
  theme: 'light' | 'dark' | null;
  /** 窄屏竖屏布局，等价于 App 的 mobile-portrait 视口。 */
  isMobileViewport: boolean;
}

function nativeBridgePresent(): boolean {
  if (typeof window === 'undefined') return false;
  return 'MoviePilotNative' in window;
}

function readTheme(root: HTMLElement): 'light' | 'dark' | null {
  const value = root.dataset.mpShellTheme;
  if (value === 'dark' || value === 'light') return value;
  // 兼容旧容器：未同步主题属性时退回系统外观。
  if (typeof window !== 'undefined' && typeof window.matchMedia === 'function') {
    return window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
  }
  return null;
}

function readEnvironment(): HostEnvironment {
  if (typeof document === 'undefined') {
    return {
      isApp: false,
      isShell: false,
      platform: 'web',
      theme: null,
      isMobileViewport: false,
    };
  }
  const root = document.documentElement;
  const rawPlatform = root.dataset.mpShellPlatform ?? '';
  const isShell = Boolean(
    rawPlatform || root.dataset.mpShellSurface || root.dataset.mpShellViewport,
  );
  const isApp = isShell || nativeBridgePresent();
  return {
    isApp,
    isShell,
    platform:
      rawPlatform === 'ios' || rawPlatform === 'android' || rawPlatform === 'harmony'
        ? rawPlatform
        : 'web',
    theme: isApp ? readTheme(root) : null,
    isMobileViewport: root.dataset.mpShellViewport === 'mobile-portrait',
  };
}

const environment = ref<HostEnvironment>(readEnvironment());

if (typeof window !== 'undefined' && typeof MutationObserver === 'function' && document) {
  new MutationObserver(() => {
    environment.value = readEnvironment();
  }).observe(document.documentElement, {
    attributes: true,
    attributeFilter: [...SHELL_ATTRIBUTES],
  });

  // 兼容容器可能只切换系统外观、不更新主题属性。
  if (typeof window.matchMedia === 'function') {
    window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => {
      environment.value = readEnvironment();
    });
  }
}

/** 当前宿主环境；App 端为响应式，浏览器端固定 `isApp: false`。 */
export const hostEnvironment = readonly(environment);

export function useHostEnvironment(getSdk: () => HostSdk | undefined = () => undefined) {
  const injected = inject<HostSdk | undefined>('moviepilot:sdk', undefined);
  const sdkTheme = ref<'light' | 'dark' | null>(null);
  let unsubscribe: (() => void) | undefined;
  let active = true;
  let generation = 0;
  function stop() {
    generation += 1;
    unsubscribe?.();
    unsubscribe = undefined;
  }
  function bind() {
    stop();
    sdkTheme.value = null;
    if (!active) return;
    const sdk = getSdk() ?? injected;
    const current = generation;
    try {
      if (sdk?.apiVersion !== 1 || !sdk.supports('environment') || !sdk.environment) return;
      sdkTheme.value = sdk.environment.getSnapshot().theme;
      unsubscribe = sdk.environment.subscribe((state) => {
        if (active && current === generation) sdkTheme.value = state.theme;
      });
    } catch {
      // 旧宿主或已释放的 SDK 退回壳标记，不影响页面和配置。
      sdkTheme.value = null;
    }
  }
  watch(getSdk, bind, { immediate: true });
  onActivated(() => {
    active = true;
    bind();
  });
  onDeactivated(() => {
    active = false;
    stop();
  });
  onBeforeUnmount(() => {
    active = false;
    stop();
  });
  const host = computed(() => ({
    ...hostEnvironment.value,
    theme: sdkTheme.value ?? hostEnvironment.value.theme,
  }));
  return { host };
}
