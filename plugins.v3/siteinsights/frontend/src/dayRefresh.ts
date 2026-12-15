import { onActivated, onBeforeUnmount, onDeactivated, ref, watch, type Ref } from 'vue';
import type { Snapshot } from './model';

export function useForeground() {
  const foreground = ref(false);
  function sync() {
    foreground.value = !document.hidden && document.visibilityState !== 'hidden';
  }
  function resume() {
    document.addEventListener('visibilitychange', sync);
    sync();
  }
  function pause() {
    document.removeEventListener('visibilitychange', sync);
    foreground.value = false;
  }
  resume();
  onActivated(resume);
  onDeactivated(pause);
  onBeforeUnmount(pause);
  return foreground;
}

/** 首次加载、回读和跨日共用一个入口。忙碌或隐藏时保留需求，恢复后重新判断。 */
export function useDayRefresh(snapshot: Ref<Snapshot>, busy: () => boolean, refresh: () => void) {
  const foreground = useForeground();
  const requested = ref(false);
  const wake = ref(0);
  let attempted: number | undefined;
  watch(
    [foreground, busy, () => snapshot.value.next_day_at, requested, wake],
    ([visible, blocked, next, pending], old, cleanup) => {
      // 跨日请求失败后，下次回到前台可再尝试一次。
      if (!visible || next !== old[2]) attempted = undefined;
      if (!visible || blocked) return;
      // 不用浏览器本地午夜猜测 MoviePilot 的时区，兼容没有此字段的快照。
      const deadline = next && /(?:Z|[+-]\d{2}:?\d{2})$/.test(next) ? Date.parse(next) : NaN;
      const remaining = deadline - Date.now();
      if (pending || (remaining <= 0 && attempted !== deadline)) {
        requested.value = false;
        // 失败或仍返回旧快照时，不因 loading 复位而循环回读。
        if (remaining <= 0) attempted = deadline;
        refresh();
      } else if (remaining > 0) {
        const timer = window.setTimeout(
          () => {
            wake.value++;
          },
          Math.min(remaining, 2_147_483_647),
        );
        cleanup(() => window.clearTimeout(timer));
      }
    },
  );
  return () => {
    requested.value = true;
  };
}
