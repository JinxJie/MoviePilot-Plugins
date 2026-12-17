<script setup lang="ts">
import SiteIcon from './SiteIcon.vue';
import { computed, ref, watch, onBeforeUnmount, onDeactivated } from 'vue';
import { useDayRefresh } from '../dayRefresh';
import {
  load,
  type Host,
  type Snapshot,
  settings,
  range,
  series,
  fmt,
  tone,
  latestFlow,
} from '../model';
import { resolveTheme, useHostEnvironment } from '../hostEnv';
import '../styles.css';
const props = defineProps<Host & { dashboardKey?: string; refreshKey?: string | number }>();
const { host } = useHostEnvironment(() => props.hostSdk);
const theme = computed(() => resolveTheme(config.value.theme, host.value.theme));
const state = ref<Snapshot>({ today: '', sites: [] }),
  config = ref(settings()),
  error = ref(false);
const points = computed(() => series(state.value.sites, range(state.value.today, 7), 'up'));
const flow = computed(() => latestFlow(state.value.sites, state.value.today));
const rank = computed(() =>
  state.value.sites
    .map((s) => ({ site: s, n: s.history.at(-1)?.up ?? null }))
    .filter((r) => r.n != null)
    .sort((a, b) => b.n! - a.n!)
    .slice(0, 3),
);
let epoch = 0;
const loading = ref(false);
async function fetchData() {
  const request = ++epoch;
  loading.value = true;
  try {
    const result = await load(props, 7);
    if (request === epoch) {
      state.value = result.data;
      config.value = result.config;
      error.value = false;
    }
  } catch {
    if (request === epoch) error.value = true;
  } finally {
    if (request === epoch) loading.value = false;
  }
}
const requestRefresh = useDayRefresh(state, () => loading.value, fetchData);
watch(
  () => [props.pluginId, props.refreshKey],
  () => {
    epoch++;
    loading.value = false;
    state.value = { today: '', sites: [] };
    requestRefresh();
  },
  { immediate: true },
);
onDeactivated(() => {
  epoch++;
  if (loading.value) requestRefresh();
  loading.value = false;
});
onBeforeUnmount(() => epoch++);
</script>
<template>
  <section class="si-root si-widget" :data-theme="theme">
    <div class="si-card">
      <div class="si-row">
        <h2 class="si-heading">站点数仓</h2>
        <button :disabled="loading" @click="requestRefresh">刷新</button>
      </div>
      <p v-if="error">读取失败，请稍后重试</p>
      <p v-else-if="!state.today">读取中…</p>
      <p v-else-if="!state.sites.length">暂无站点数据</p>
      <template v-else
        ><p class="si-muted">
          {{ state.today }} · {{ state.sites.length }} 站 ·
          {{ state.sites.filter((s) => s.alerts.length).length }} 站需关注
        </p>
        <div class="si-row">
          <strong>↑ {{ fmt(flow.up) }}</strong
          ><strong>↓ {{ fmt(flow.down) }}</strong>
        </div>
        <p :class="tone(flow.net)">{{ flow.label }} · 净上传 {{ fmt(flow.net, 'net', true) }}</p>
        <div v-if="dashboardKey !== 'small'" class="si-spark">
          <span
            v-for="(n, i) in points"
            :key="i"
            :title="fmt(n)"
            :style="{
              height:
                n == null
                  ? '0'
                  : `${Math.max(3, (100 * n) / Math.max(1, ...points.map((x) => x ?? 0)))}%`,
            }"
          />
        </div>
        <div v-if="!dashboardKey || dashboardKey === 'large'" class="si-top">
          <div v-for="s in rank" :key="s.site.id" class="si-line">
            <span class="si-site-label"><SiteIcon :site="s.site" small />{{ s.site.name }}</span
            ><b>{{ fmt(s.n) }}</b>
          </div>
        </div></template
      >
    </div>
  </section>
</template>
