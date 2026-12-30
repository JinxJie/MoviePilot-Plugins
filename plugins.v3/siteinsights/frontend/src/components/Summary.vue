<script setup lang="ts">
import { computed } from 'vue';
import {
  type Site,
  type Metric,
  type Tile,
  range,
  tile,
  tilePeriodDiff,
  fmt,
  labels,
  tone,
} from '../model';
const props = defineProps<{
  sites: Site[];
  metrics: Tile[];
  today: string;
  day: string;
  days: string[];
}>();
const emit = defineEmits<{ metric: [m: Metric] }>();
// 未选具体日期时，指标卡的小字增量跟随所选周期（当天/7天/30天/一年/自定义）汇总。
const period = computed(() => {
  if (props.day) return '当日';
  const n = props.days.length;
  if (n === 1 && props.days[0] === props.today) return '今日';
  if (n === 365) return '一年';
  return `${n}天`;
});
const rows = computed(() =>
  props.metrics.map((k) => {
    const d = props.day || props.today;
    const current = tile(props.sites, d, k, !props.day);
    const { metric, n } = current;
    const diff = props.day ? current.diff : tilePeriodDiff(props.sites, props.days, k);
    const values = range(d, 7).map((day) => tile(props.sites, day, k).n);
    const nums = values.filter((x): x is number => x !== null);
    const min = Math.min(...nums),
      max = Math.max(...nums);
    const chart = values
      .map((v, i) =>
        v == null
          ? ''
          : `${!i || values[i - 1] == null ? 'M' : 'L'}${2 + i * 10} ${max === min ? 12 : 22 - (20 * (v - min)) / (max - min)}`,
      )
      .join(' ');
    const volume = k === 'seeding' ? tile(props.sites, d, 'size', !props.day).n : null;
    return {
      volume,
      k,
      metric,
      n,
      diff,
      chart: nums.length > 1 ? chart : '',
      title: props.day ? labels[k].replace('今日', '当日') : labels[k],
      clickable: !['count', 'unread', 'leeching'].includes(k),
    };
  }),
);
</script>
<template>
  <div class="si-tiles" :class="{ 'si-bento': rows.length === 4 }">
    <button
      v-for="r in rows"
      :key="r.k"
      :disabled="!r.clickable"
      class="si-card si-tile"
      :style="{
        '--accent': `var(--${r.metric === 'down' ? 'purple' : r.k === 'size' ? 'teal' : r.k === 'seeding' ? 'orange' : 'blue'})`,
      }"
      @click="emit('metric', r.metric)"
    >
      <span
        ><i aria-hidden="true">{{
          r.metric === 'up' ? '↗' : r.metric === 'down' ? '↙' : r.metric === 'ratio' ? '⇄' : '◫'
        }}</i
        >{{ r.title }}</span
      >
      <strong :key="String(r.n)" :class="r.k === 'net' ? tone(r.n) : ''">{{
        fmt(r.n, r.metric, r.k === 'net')
      }}</strong>
      <span v-if="r.volume != null" class="si-volume">做种体积 · {{ fmt(r.volume) }}</span>
      <span class="si-row"
        ><small :class="tone(r.diff)">{{
          r.diff == null ? day || '最近快照' : `${period} ${fmt(r.diff, r.metric, true)}`
        }}</small>
        <svg v-if="r.chart" viewBox="0 0 64 24" aria-hidden="true">
          <path
            :d="r.chart"
            fill="none"
            stroke="currentColor"
            stroke-width="2.4"
            stroke-linecap="round"
            stroke-linejoin="round"
          /></svg
      ></span>
    </button>
  </div>
</template>
