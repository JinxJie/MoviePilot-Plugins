<script setup lang="ts">
import SiteIcon from './SiteIcon.vue';
import SiteRow from './SiteRow.vue';
import { computed, ref } from 'vue';
import { type Site, fmt, series, sum } from '../model';
import { colors, isFlow, labels, summarize } from './trend';

const props = defineProps<{
  sites: Site[];
  days: string[];
  compact?: boolean;
  full?: boolean;
  embedded?: boolean;
}>();
const emit = defineEmits<{ open: [id: string]; more: [] }>();
const flows = ['up', 'down'] as const;
const shares = [...flows, 'size', 'seeding'] as const;
const shareMetric = ref<(typeof shares)[number]>('up');
function colorAt(index: number, other = false) {
  if (other && !props.compact) return 'var(--muted)';
  if (index < colors.length) return colors[index];
  return `hsl(${(index * 137.508 + 24) % 360} 62% 56%)`;
}
// 分段圆角环：所有分段共用同一环宽，按占比分配弧长，段间留空，端部圆角。
const DONUT = { cx: 60, cy: 60, outer: 54, inner: 34, corner: 6 };
function donutPoint(radius: number, deg: number) {
  const rad = ((deg - 90) * Math.PI) / 180;
  return `${(DONUT.cx + radius * Math.cos(rad)).toFixed(2)} ${(DONUT.cy + radius * Math.sin(rad)).toFixed(2)}`;
}
function donutSegment(startDeg: number, endDeg: number) {
  const { outer: ro, inner: ri, corner } = DONUT;
  const spanDeg = Math.max(0.05, endDeg - startDeg);
  const span = (spanDeg * Math.PI) / 180;
  const half = Math.sin(Math.min(Math.PI / 2 - 0.001, span / 2));
  const maxBySpan = (ri * half) / Math.max(0.001, 1 - half);
  const c = Math.min(corner, (ro - ri) * 0.45, maxBySpan * 0.88);
  if (c < 0.15) {
    const large = spanDeg > 180 ? 1 : 0;
    return `M${donutPoint(ro, startDeg)} A${ro} ${ro} 0 ${large} 1 ${donutPoint(ro, endDeg)} L${donutPoint(ri, endDeg)} A${ri} ${ri} 0 ${large} 0 ${donutPoint(ri, startDeg)} Z`;
  }
  const deltaO = Math.asin(Math.min(0.999, c / (ro - c)));
  const deltaI = Math.asin(Math.min(0.999, c / (ri + c)));
  const sO = (deltaO * 180) / Math.PI;
  const sI = (deltaI * 180) / Math.PI;
  const outerStart = donutPoint(ro, startDeg + sO);
  const outerEnd = donutPoint(ro, endDeg - sO);
  const endOuterEdge = donutPoint((ro - c) * Math.cos(deltaO), endDeg);
  const endInnerEdge = donutPoint((ri + c) * Math.cos(deltaI), endDeg);
  const innerEnd = donutPoint(ri, endDeg - sI);
  const innerStart = donutPoint(ri, startDeg + sI);
  const startInnerEdge = donutPoint((ri + c) * Math.cos(deltaI), startDeg);
  const startOuterEdge = donutPoint((ro - c) * Math.cos(deltaO), startDeg);
  const outerLarge = spanDeg - 2 * sO > 180 ? 1 : 0;
  const innerLarge = spanDeg - 2 * sI > 180 ? 1 : 0;
  return [
    `M${outerStart}`,
    `A${ro} ${ro} 0 ${outerLarge} 1 ${outerEnd}`,
    `A${c.toFixed(2)} ${c.toFixed(2)} 0 0 1 ${endOuterEdge}`,
    `L${endInnerEdge}`,
    `A${c.toFixed(2)} ${c.toFixed(2)} 0 0 1 ${innerEnd}`,
    `A${ri} ${ri} 0 ${innerLarge} 0 ${innerStart}`,
    `A${c.toFixed(2)} ${c.toFixed(2)} 0 0 1 ${startInnerEdge}`,
    `L${startOuterEdge}`,
    `A${c.toFixed(2)} ${c.toFixed(2)} 0 0 1 ${outerStart}`,
    'Z',
  ].join(' ');
}
function donutPaths(percents: number[]) {
  const n = percents.length;
  if (!n) return [];
  const gapTotal = n > 1 ? Math.min(360 * 0.09, n * 2.8) : 0;
  const gap = n > 1 ? gapTotal / n : 0;
  const available = 360 - gapTotal;
  const minSpan = n > 1 ? Math.min(n > 16 ? 1.2 : 2.2, (available / n) * 0.65) : 0;
  const totalPercent = percents.reduce((acc, value) => acc + value, 0) || 1;
  const spans = percents.map((percent) => (percent / totalPercent) * available);
  const locked = new Array(n).fill(false);
  for (let round = 0; round < n; round++) {
    let deficit = 0;
    const flexible: number[] = [];
    spans.forEach((span, index) => {
      if (locked[index]) return;
      if (span < minSpan) {
        deficit += minSpan - span;
        spans[index] = minSpan;
        locked[index] = true;
      } else {
        flexible.push(index);
      }
    });
    if (!deficit || !flexible.length) break;
    const flexTotal = flexible.reduce((acc, index) => acc + spans[index], 0);
    if (!flexTotal) break;
    flexible.forEach((index) => {
      spans[index] = Math.max(minSpan, spans[index] - (deficit * spans[index]) / flexTotal);
    });
  }
  let cursor = 0;
  return percents.map((_, index) => {
    const start = cursor + gap / 2;
    const end = start + spans[index];
    cursor += spans[index] + gap;
    return donutSegment(start, end);
  });
}
const COMPACT_LIMIT = 8;
const share = computed(() => {
  const metric =
    (props.compact || props.embedded) && !isFlow(shareMetric.value) ? 'up' : shareMetric.value;
  const limit = props.compact ? COMPACT_LIMIT : props.full ? Number.POSITIVE_INFINITY : 5;
  const days = isFlow(metric) ? props.days : props.days.slice(-1);
  const entries = props.sites.map((site) => ({
    site,
    ...summarize(series([site], days, metric), metric),
  }));
  const positive = entries
    .filter((entry) => entry.total !== null && entry.total > 0)
    .sort((a, b) => Number(b.total) - Number(a.total));
  const total = sum(entries.map((entry) => entry.total));
  const shown = positive.slice(0, limit);
  const groups = shown.map((entry, index) => ({
    id: entry.site.id,
    icon: entry.site.icon,
    url: entry.site.url,
    name: entry.site.name,
    amount: Number(entry.total),
    color: colorAt(index),
  }));
  if (!props.full && positive.length > limit)
    groups.push({
      id: '',
      icon: '',
      url: '',
      name: `其他 ${positive.length - limit} 站`,
      amount: positive.slice(limit).reduce((acc, e) => acc + Number(e.total), 0),
      color: colorAt(groups.length, true),
    });
  const base = groups.map((item) => ({
    ...item,
    percent: total ? (item.amount / total) * 100 : 0,
  }));
  const paths = donutPaths(base.map((item) => item.percent));
  const slices = base.map((item, index) => ({ ...item, path: paths[index] ?? '' }));
  return {
    metric,
    total,
    slices,
    positiveCount: positive.length,
    incomplete: entries.filter((e) => e.count < days.length).length,
  };
});
</script>

<template>
  <section class="si-card si-panel" :class="{ 'si-compact': compact, 'si-embedded': embedded }">
    <div v-if="!embedded" class="si-head">
      <h3 class="si-heading">{{ compact ? '流量占比' : full ? '全部站点占比' : '站点占比' }}</h3>
      <div v-if="compact" class="si-switch" role="group" aria-label="占比指标">
        <button
          v-for="m in flows"
          :key="m"
          type="button"
          :aria-pressed="share.metric === m"
          @click="shareMetric = m"
        >
          {{ labels[m] }}
        </button>
      </div>
      <select v-else v-model="shareMetric" class="si-select" aria-label="占比指标">
        <option v-for="m in shares" :key="m" :value="m">
          {{ isFlow(m) ? '累计' : '期末' }}{{ labels[m] }}
        </option>
      </select>
    </div>
    <div v-else class="si-head si-embedded-head">
      <div class="si-switch" role="group" aria-label="占比指标">
        <button
          v-for="m in flows"
          :key="m"
          type="button"
          :aria-pressed="share.metric === m"
          @click="shareMetric = m"
        >
          {{ labels[m] }}
        </button>
      </div>
    </div>
    <div class="si-allocation">
      <div class="si-donut">
        <svg viewBox="0 0 120 120" aria-hidden="true">
          <path
            v-for="(slice, index) in share.slices"
            :key="slice.id || `other-${index}`"
            :d="slice.path"
            :fill="slice.color"
          />
        </svg>
        <div class="si-center">
          <strong>{{ fmt(share.total, share.metric) }}</strong>
          <span>{{ labels[share.metric] }}合计</span>
        </div>
      </div>
      <div class="si-legend">
        <SiteRow
          v-for="slice in share.slices"
          :key="slice.id"
          :name="slice.name"
          class="si-analysis-row"
          :disabled="!slice.id"
          @open="emit('open', slice.id)"
        >
          <i class="si-dot" :style="{ background: slice.color }" />
          <SiteIcon v-if="slice.id" :site="slice" small />
          <span v-else class="si-icon si-icon-small si-icon-blank" aria-hidden="true"></span
          ><span class="si-name" :title="compact ? slice.name : undefined">{{ slice.name }}</span
          ><b class="si-amount">{{ fmt(slice.amount, share.metric) }}</b
          ><span class="si-percent"
            >{{ slice.percent < 0.1 ? '<0.1' : slice.percent.toFixed(1) }}%</span
          >
        </SiteRow>
        <p v-if="!share.slices.length" class="si-hint">
          {{ share.total === null ? '暂无记录' : '暂无正值可计算占比' }}
        </p>
      </div>
    </div>
    <p v-if="share.incomplete && !compact" class="si-hint">
      {{ share.incomplete }} 个站点数据不完整，仅统计已有记录。
    </p>
    <button
      v-if="compact && props.sites.length > 4"
      type="button"
      class="si-more"
      @click="emit('more')"
    >
      全部站点
    </button>
  </section>
</template>

<style scoped>
.si-panel {
  min-width: 0;
  container-type: inline-size;
}
.si-head {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  justify-content: space-between;
}
.si-head .si-select {
  max-width: 60%;
  text-overflow: ellipsis;
}
.si-hint,
.si-center span {
  color: var(--muted);
  font-size: 12px;
}
.si-hint {
  margin: 9px 0 0;
}
.si-allocation {
  display: grid;
  grid-template-columns: minmax(150px, 30%) minmax(0, 1fr);
  gap: 24px;
  align-items: center;
  margin-top: 14px;
}
.si-donut {
  width: min(100%, 200px);
  position: relative;
  justify-self: center;
  container-type: inline-size;
}
.si-donut svg {
  width: 100%;
  display: block;
}
.si-center {
  position: absolute;
  inset: 22%;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 2px;
  text-align: center;
  overflow-wrap: anywhere;
}
.si-center strong {
  max-width: 100%;
  font-size: clamp(10px, 6.5cqi, 18px);
  line-height: 1.15;
  white-space: nowrap;
}
.si-panel:not(.si-compact) .si-center strong {
  font-size: clamp(13px, 7.5cqi, 20px);
}
.si-analysis-row {
  background: none;
  cursor: pointer;
  border: none;
  border-bottom: 1px solid var(--sep);
  width: 100%;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 12px 0;
  text-align: left;
  font: inherit;
  font-size: 14px;
  color: inherit;
  overflow-wrap: anywhere;
}
.si-analysis-row:last-child {
  border-bottom: 0;
}
.si-analysis-row:not(:has(button)) {
  cursor: default;
}
.si-analysis-row:has(button):hover .si-name {
  color: var(--blue);
}
.si-dot {
  display: inline-block;
  width: 9px;
  height: 9px;
  border-radius: 50%;
  flex: none;
}
.si-name {
  flex: 1;
  min-width: 0;
}
.si-analysis-row .si-name {
  font-size: inherit;
  font-weight: 500;
}
.si-amount {
  flex: none;
  font-size: 13px;
  font-weight: 550;
  white-space: nowrap;
}
.si-percent {
  min-width: 52px;
  text-align: right;
  color: var(--muted);
}
@container (max-width: 480px) {
  .si-allocation {
    grid-template-columns: minmax(0, 1fr);
    gap: 4px;
  }
  .si-donut {
    width: 164px;
  }
  .si-analysis-row {
    font-size: 13px;
    gap: 7px;
  }
  .si-panel.si-embedded .si-allocation {
    grid-template-columns: minmax(0, 1fr);
    gap: 12px;
  }
  .si-panel.si-embedded .si-donut {
    position: relative;
    width: min(100%, 190px);
  }
  .si-panel.si-embedded .si-analysis-row {
    grid-template-columns: 9px 18px minmax(0, 1fr) 78px 44px;
    gap: 6px;
  }
}

.si-compact {
  display: flex;
  flex-direction: column;
  min-height: 310px;
  padding: 18px;
  font-variant-numeric: tabular-nums;
}
.si-switch {
  display: flex;
  padding: 3px;
  border-radius: 12px;
  background: var(--track);
}
.si-switch button {
  padding: 6px 12px;
  border-radius: 9px;
  font-size: 13px;
  font-weight: 600;
  color: var(--muted);
}
.si-switch button[aria-pressed='true'] {
  color: var(--text);
  background: color-mix(in srgb, var(--blue) 24%, var(--card));
}
.si-compact .si-allocation {
  flex: 1;
  grid-template-columns: 42% minmax(0, 1fr);
  gap: 8px;
  margin-top: 8px;
}
.si-compact .si-donut {
  width: min(100%, 176px);
}
.si-compact .si-center strong {
  font-size: clamp(11px, 8cqi, 16px);
  line-height: 1.25;
  letter-spacing: 0;
}
.si-compact .si-analysis-row {
  min-height: 32px;
  padding: 4px 0;
  gap: 4px;
  font-size: 12.5px;
}
.si-compact .si-analysis-row .si-name {
  font-size: 12.5px;
}
@container (max-width:300px) {
  .si-compact .si-allocation {
    grid-template-columns: minmax(0, 1fr);
  }
  .si-compact .si-donut {
    width: 154px;
    margin: auto;
  }
}
.si-compact .si-name {
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.si-compact .si-dot {
  width: 8px;
  height: 8px;
}
.si-compact .si-amount {
  font-size: 11px;
  color: var(--muted);
  font-weight: 500;
}
.si-compact .si-percent {
  min-width: 0;
  color: var(--text);
  font-size: 11.5px;
  font-weight: 600;
  white-space: nowrap;
}
.si-compact .si-hint {
  margin: 0;
}
.si-compact .si-more {
  margin-top: 8px;
  font-size: 13px;
}
.si-root.si-root .si-panel.si-embedded {
  padding: 0;
  border: 0;
  border-radius: 0;
  background: none;
  background-image: none;
  box-shadow: none;
}
.si-embedded-head {
  justify-content: flex-start;
}
.si-embedded .si-allocation {
  grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  gap: 16px;
  align-items: start;
  margin-top: 10px;
}
.si-embedded .si-donut {
  width: min(100%, 300px);
  position: sticky;
  top: 0;
}
.si-embedded .si-legend {
  width: 100%;
  max-width: 300px;
  justify-self: center;
}
.si-embedded .si-analysis-row {
  display: grid;
  grid-template-columns: 9px 20px minmax(0, 1fr) 84px 48px;
  gap: 8px;
  align-items: center;
}
.si-embedded .si-amount {
  text-align: right;
}
.si-embedded .si-percent {
  min-width: 0;
  text-align: right;
}
.si-icon-blank {
  visibility: hidden;
}
</style>
