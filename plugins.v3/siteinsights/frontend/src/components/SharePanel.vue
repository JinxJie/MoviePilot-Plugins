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
  let offset = 0;
  const slices = groups.map((item) => {
    const percent = total ? (item.amount / total) * 100 : 0;
    const slice = { ...item, percent, offset };
    offset += percent;
    return slice;
  });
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
          <circle cx="60" cy="60" r="50" fill="none" stroke="var(--track)" stroke-width="13" />
          <circle
            v-for="slice in share.slices"
            :key="slice.id"
            cx="60"
            cy="60"
            r="50"
            fill="none"
            :stroke="slice.color"
            stroke-width="13"
            pathLength="100"
            transform="rotate(-90 60 60)"
            :stroke-dasharray="`${slice.percent} 100`"
            :stroke-dashoffset="-slice.offset"
          />
        </svg>
        <div class="si-center">
          <span>{{ labels[share.metric] }}合计</span
          ><strong>{{ fmt(share.total, share.metric) }}</strong>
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
          <SiteIcon v-if="slice.id" :site="slice" small /><span
            class="si-name"
            :title="compact ? slice.name : undefined"
            >{{ slice.name }}</span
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
}
.si-donut svg {
  width: 100%;
  display: block;
}
.si-center {
  position: absolute;
  inset: 18%;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  text-align: center;
  overflow-wrap: anywhere;
}
.si-center strong {
  font-size: clamp(16px, 3cqi, 21px);
  max-width: 100%;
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
    gap: 12px;
  }
  .si-panel.si-embedded .si-donut {
    position: relative;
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
  font-size: clamp(14px, 4.8cqi, 18px);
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
    width: 130px;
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
  align-items: start;
  margin-top: 10px;
}
.si-embedded .si-donut {
  position: sticky;
  top: 0;
}
</style>
