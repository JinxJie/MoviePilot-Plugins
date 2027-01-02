import { onBeforeUnmount, onMounted, ref } from 'vue';
import { errorMessage, pluginPath, requestHost, snapshotFromResponse } from '../lib/api';
import type { HostApi, WorkbenchSnapshot } from '../types';

const emptySnapshot: WorkbenchSnapshot = {
  state: 'idle',
  running: false,
  pending: false,
  error: null,
  balance: { value: null, time: null },
  today: { rounds: 0, count: 0, cost: 0, earned: 0, pnl: 0, wins: 0 },
  retained: { rounds: 0, count: 0, cost: 0, earned: 0, pnl: 0, wins: 0 },
  total: { rounds: 0, count: 0, cost: 0, earned: 0, pnl: 0, wins: 0 },
  daily: [],
  prizes: [],
  records: [],
  scope: { limit: 200, rounds: 0, from: null, to: null },
  next_run: null,
  cost_per_draw: 2500,
  rules: {
    vip_conversion_bonus: 250_000,
    badge_conversion_bonus: 100_000,
    rename_stacks: false,
    rainbow_stacks: true,
  },
  site_records: {
    records: [],
    total: 0,
    page: 1,
    limit: 50,
    refreshed_at: null,
    error: null,
  },
  outcome_unknown: null,
  unknown_history: [],
};

/** 轮询当前插件实例的只读工作台，并提供显式启动/停止动作。 */
export function useWorkbench(api: HostApi | undefined, pluginId: string, pollIntervalMs = 6000) {
  const snapshot = ref<WorkbenchSnapshot>({ ...emptySnapshot });
  const loading = ref(true);
  const actionPending = ref(false);
  const requestError = ref('');
  const lastUpdated = ref<string | null>(null);
  let alive = true;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let inFlight: Promise<void> | null = null;
  let generation = 0;
  let activeController: AbortController | undefined;

  const cancelTimer = () => {
    if (timer !== undefined) clearTimeout(timer);
    timer = undefined;
  };

  const schedule = () => {
    cancelTimer();
    if (alive) timer = setTimeout(() => void poll(), pollIntervalMs);
  };

  const poll = (): Promise<void> => {
    if (!alive || actionPending.value) {
      schedule();
      return Promise.resolve();
    }
    if (inFlight) return inFlight;
    const requestGeneration = ++generation;
    const controller = new AbortController();
    activeController = controller;
    const request = Promise.resolve().then(async () => {
      try {
        const result = await requestHost(
          api,
          'get',
          pluginPath(pluginId, '/workbench'),
          undefined,
          controller.signal,
        );
        if (!alive || requestGeneration !== generation) return;
        snapshot.value = snapshotFromResponse(result);
        requestError.value = '';
        lastUpdated.value = new Date().toISOString();
      } catch (error) {
        if (!alive || controller.signal.aborted || requestGeneration !== generation) return;
        requestError.value = errorMessage(error);
      } finally {
        if (activeController === controller) activeController = undefined;
        if (inFlight === request) inFlight = null;
        if (alive) {
          loading.value = false;
          schedule();
        }
      }
    });
    inFlight = request;
    return request;
  };

  const refresh = async (page = 1, limit = 50) => {
    cancelTimer();
    if (inFlight) await inFlight;
    if (!alive || actionPending.value) return;
    const controller = new AbortController();
    activeController?.abort();
    activeController = controller;
    actionPending.value = true;
    try {
      await requestHost(
        api,
        'post',
        pluginPath(pluginId, '/workbench/refresh'),
        { page, limit },
        controller.signal,
      );
      if (!alive || controller.signal.aborted) return;
      actionPending.value = false;
      await poll();
    } catch (error) {
      if (alive && !controller.signal.aborted) requestError.value = errorMessage(error);
    } finally {
      if (activeController === controller) activeController = undefined;
      if (alive) {
        actionPending.value = false;
        schedule();
      }
    }
  };

  const performAction = async (action: 'start' | 'stop') => {
    if (actionPending.value || !alive) return;
    actionPending.value = true;
    requestError.value = '';
    const requestGeneration = ++generation;
    const controller = new AbortController();
    activeController?.abort();
    activeController = controller;
    cancelTimer();
    try {
      const result = await requestHost(
        api,
        'post',
        pluginPath(pluginId, `/workbench/${action}`),
        {},
        controller.signal,
      );
      if (!alive || requestGeneration !== generation) return;
      if (typeof result === 'object' && result !== null && 'message' in result) {
        requestError.value = '';
      }
      if (activeController === controller) activeController = undefined;
      actionPending.value = false;
      cancelTimer();
      if (inFlight) await inFlight;
      cancelTimer();
      if (alive) await poll();
    } catch (error) {
      if (alive && !controller.signal.aborted && requestGeneration === generation)
        requestError.value = errorMessage(error);
    } finally {
      if (activeController === controller) activeController = undefined;
      if (alive) {
        actionPending.value = false;
        schedule();
      }
    }
  };

  onMounted(() => void poll());
  onBeforeUnmount(() => {
    alive = false;
    generation += 1;
    cancelTimer();
    activeController?.abort();
    activeController = undefined;
  });

  return { snapshot, loading, actionPending, requestError, lastUpdated, refresh, performAction };
}
