<script setup lang="ts">
import { computed, ref } from 'vue';
import { type Metric, type Site, fmt } from '../model';
import { daily, dateTicks, indexAt, isFlow, labels, metrics, plot } from './trend';

const props = defineProps<{
  sites: Site[];
  days: string[];
  metric: Metric;
  selected: string;
  detail?: boolean;
}>();
const emit = defineEmits<{
  'update:metric': [metric: Metric];
  'update:selected': [day: string];
}>();
const options = computed(() => metrics.filter((m) => m !== 'bonus' || props.sites.length === 1));
const active = computed(() => (options.value.includes(props.metric) ? props.metric : 'up'));
const flow = computed(() => active.value === 'both' || isFlow(active.value));
const mode = ref<'bar' | 'line'>();
const bars = computed(() => mode.value === 'bar');
const focus = computed(() => props.days.indexOf(props.selected));
const range = computed(() => {
  if (focus.value >= 0) return props.selected;
  const first = props.days[0],
    last = props.days.at(-1);
  return first === last ? first : `${first} 至 ${last}`;
});
const rows = computed(() => {
  const keys: Metric[] = active.value === 'both' ? ['up', 'down'] : [active.value];
  return keys.map((key) => ({
    key,
    color: key === 'down' ? 'var(--purple)' : key === 'bonus' ? 'var(--orange)' : 'var(--blue)',
    ...daily(props.sites, props.days, key),
  }));
});
const graph = computed(() =>
  plot(
    rows.value.map((row) => row.samples),
    bars.value,
  ),
);
const step = computed(() => 100 / Math.max(props.days.length, 1));
const barWidth = computed(() =>
  Math.min(9, (step.value * (props.days.length > 90 ? 0.88 : 0.72)) / rows.value.length),
);
const status = computed(() => {
  if (!props.detail) return '';
  return rows.value
    .map((row) => {
      const missing = props.days.length - row.count;
      const parts = [
        missing && `缺 ${missing} 天`,
        row.partial && `${row.partial} 天仅部分站点有数据`,
      ].filter(Boolean);
      if (focus.value >= 0) {
        const count = row.counts[focus.value];
        if (count === 0) return `${labels[row.key]}当日无记录`;
        return count < props.sites.length
          ? `${labels[row.key]}仅 ${count}/${props.sites.length} 站有数据`
          : '';
      }
      return parts.length ? `${labels[row.key]}${parts.join('，')}` : '';
    })
    .filter(Boolean)
    .join(' · ');
});

function pick(i: number) {
  emit('update:selected', props.days[i] ?? '');
}
function position(event: MouseEvent) {
  const box = (event.currentTarget as HTMLElement).getBoundingClientRect();
  return indexAt((event.clientX - box.left) / (box.width || 1), props.days.length);
}
let pointer: number | undefined;
let origin = 0;
let moved = false;
function begin(event: PointerEvent) {
  if (event.button !== 0 || pointer !== undefined) return;
  pointer = event.pointerId;
  origin = event.clientX;
  moved = false;
  (event.currentTarget as HTMLElement).setPointerCapture?.(pointer);
}
function drag(event: PointerEvent) {
  if (pointer !== event.pointerId || (!moved && Math.abs(event.clientX - origin) < 3)) return;
  moved = true;
  const i = position(event);
  if (focus.value !== i) pick(i);
}
function end(event: PointerEvent) {
  if (pointer === event.pointerId) pointer = undefined;
}
function click(event: MouseEvent) {
  if (moved) {
    moved = false;
    return;
  }
  const i = position(event);
  pick(i === focus.value ? -1 : i);
}
function move(delta: number) {
  const next = focus.value < 0 ? (delta > 0 ? 0 : props.days.length - 1) : focus.value + delta;
  pick(Math.max(0, Math.min(props.days.length - 1, next)));
}
</script>

<template>
  <section class="si-card si-trend" aria-label="数据趋势">
    <div class="si-top">
      <h3 class="si-heading">{{ detail ? '本站趋势' : flow ? '流量趋势' : '数据趋势' }}</h3>
      <div class="si-trend-segment" role="group" aria-label="图表类型">
        <button type="button" :aria-pressed="bars" @click="mode = 'bar'">日柱</button>
        <button type="button" :aria-pressed="!bars" @click="mode = 'line'">折线</button>
      </div>
    </div>
    <div class="si-values" aria-live="polite">
      <div v-for="row in rows" :key="row.key" class="si-value">
        <span :style="{ color: row.color }"
          ><i class="si-dot" />{{ focus >= 0 ? '当日' : flow ? '合计' : '期末'
          }}{{ labels[row.key] }}</span
        >
        <strong>{{
          fmt(focus >= 0 ? row.samples[focus] : row.total, row.key, row.key === 'net')
        }}</strong>
      </div>
    </div>
    <div class="si-top si-date">
      <span>{{ range }}</span>
      <button v-if="focus >= 0" type="button" class="si-clear" @click="pick(-1)">清除选择</button>
    </div>
    <div class="si-plot-wrap">
      <div
        class="si-plot"
        role="slider"
        tabindex="0"
        aria-label="选择日期，按 Esc 清除"
        :aria-valuemin="0"
        :aria-valuemax="days.length"
        :aria-valuenow="focus + 1"
        :aria-valuetext="range"
        @pointerdown="begin"
        @pointermove="drag"
        @pointerup="end"
        @pointercancel="end"
        @lostpointercapture="end"
        @click="click"
        @keydown.left.prevent="move(-1)"
        @keydown.right.prevent="move(1)"
        @keydown.home.prevent="pick(0)"
        @keydown.end.prevent="pick(days.length - 1)"
        @keydown.esc.prevent.stop="pick(-1)"
      >
        <svg class="si-canvas" width="100%" height="100%" aria-hidden="true">
          <line
            v-for="y in [4, 27, 50, 73, 96]"
            :key="y"
            x1="0"
            x2="100%"
            :y1="`${y}%`"
            :y2="`${y}%`"
            stroke="var(--sep)"
            stroke-dasharray="3 3"
          />
          <line
            v-if="graph.min < 0 && graph.max >= 0"
            x1="0"
            x2="100%"
            :y1="`${graph.zero}%`"
            :y2="`${graph.zero}%`"
            stroke="var(--muted)"
          />
          <rect
            v-if="focus >= 0"
            :x="`${focus * step}%`"
            :width="`${step}%`"
            height="100%"
            fill="var(--tint)"
          />
          <line
            v-if="focus >= 0"
            :x1="`${(focus + 0.5) * step}%`"
            :x2="`${(focus + 0.5) * step}%`"
            y2="100%"
            stroke="var(--muted)"
          />
          <g v-for="(line, j) in graph.lines" :key="j" :fill="rows[j].color">
            <template v-if="bars">
              <rect
                v-for="p in line.points"
                :key="p.i"
                :x="`${p.x + (j - rows.length / 2) * barWidth}%`"
                :y="`${Math.min(p.y, graph.zero)}%`"
                :width="`${barWidth * 0.94}%`"
                :height="`${Math.max(0.9, Math.abs(p.y - graph.zero))}%`"
                rx="3"
                :fill="p.n < 0 ? 'var(--red)' : rows[j].color"
                :opacity="focus < 0 || focus === p.i ? 1 : 0.4"
              />
            </template>
            <template v-else>
              <svg width="100%" height="100%" viewBox="0 0 100 100" preserveAspectRatio="none">
                <path
                  :d="line.path"
                  fill="none"
                  :stroke="rows[j].color"
                  stroke-width="2.5"
                  stroke-linejoin="round"
                  vector-effect="non-scaling-stroke"
                />
              </svg>
              <template v-for="p in line.points" :key="p.i">
                <circle
                  v-if="p.marker || p.i === focus"
                  :cx="`${p.x}%`"
                  :cy="`${p.y}%`"
                  :r="p.i === focus ? 5 : 3"
                  stroke="var(--card)"
                />
              </template>
            </template>
          </g>
        </svg>
        <span v-if="graph.empty" class="si-trend-empty">所选时段暂无记录</span>
      </div>
      <div v-if="!graph.empty" class="si-axis" :class="{ 'si-flat': graph.min === graph.max }">
        <span>{{ fmt(graph.max, active) }}</span>
        <span v-if="graph.min !== graph.max">{{ fmt(graph.min, active) }}</span>
      </div>
    </div>
    <div class="si-ticks">
      <span v-for="day in dateTicks(days)" :key="day">{{ day.slice(5).replace('-', '/') }}</span>
    </div>
    <p v-if="status" class="si-note">{{ status }}</p>
    <details class="si-trend-details">
      <summary>指标切换与日均统计</summary>
      <div class="si-options" role="group" aria-label="趋势指标">
        <button
          v-for="key in options"
          :key="key"
          type="button"
          :aria-pressed="key === active"
          @click="emit('update:metric', key)"
        >
          {{ key === 'both' ? '双指标' : labels[key] }}
        </button>
      </div>
      <div v-for="row in rows" :key="row.key" class="si-summary">
        <div>
          <span>{{ rows.length > 1 ? labels[row.key] : '' }}日均</span
          ><b>{{ fmt(row.mean, row.key, row.key === 'net') }}</b>
        </div>
        <div>
          <span>单日峰值</span><b>{{ fmt(row.peak, row.key, row.key === 'net') }}</b>
        </div>
        <div>
          <span>有记录</span><b>{{ row.count }} / {{ days.length }} 天</b>
        </div>
      </div>
    </details>
  </section>
</template>

<style scoped>
.si-trend {
  min-width: 0;
  color: var(--text);
  font-variant-numeric: tabular-nums;
  container-type: inline-size;
}
.si-top,
.si-values,
.si-ticks {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 6px;
}
.si-trend-segment,
.si-options {
  display: flex;
  flex-wrap: wrap;
  gap: 3px;
}
.si-trend-segment {
  background: var(--track);
  border-radius: 10px;
  padding: 3px;
}
.si-trend-details summary {
  color: var(--muted);
  font-size: 12px;
  padding-block: 4px;
}
.si-options {
  margin: 14px 0 18px;
  gap: 6px;
}
.si-trend-segment button,
.si-options button,
.si-clear {
  border: 0;
  font: inherit;
  font-size: 13px;
  color: var(--muted);
  padding: 5px 11px;
  cursor: pointer;
  background: transparent;
  border-radius: 8px;
}
.si-trend-segment button[aria-pressed='true'] {
  background: var(--card);
  color: var(--text);
  box-shadow: 0 1px 4px #0002;
}
.si-options button {
  background: var(--track);
  border-radius: 18px;
  min-height: 33px;
}
.si-options button[aria-pressed='true'] {
  color: var(--blue);
  background: var(--tint);
  font-weight: 650;
}
.si-values {
  justify-content: flex-start;
  margin-top: 10px;
  column-gap: 20px;
}
.si-value {
  font-size: 14px;
  font-weight: 600;
  overflow-wrap: anywhere;
}
.si-dot {
  display: inline-block;
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: currentColor;
  margin-right: 6px;
}
.si-value strong {
  display: block;
  font-size: clamp(17px, 4.8cqi, 28px);
  font-weight: 700;
  line-height: 1.22;
  letter-spacing: -0.02em;
}
.si-date,
.si-ticks,
.si-note,
.si-summary span,
.si-axis,
.si-trend-empty {
  font-size: 12px;
  color: var(--muted);
}
.si-date {
  min-height: 31px;
}
.si-clear {
  color: var(--blue);
  padding-right: 0;
}
.si-plot-wrap {
  display: flex;
  gap: 8px;
  margin-top: 12px;
}
.si-plot {
  flex: 1;
  min-width: 0;
  position: relative;
  height: clamp(122px, 32cqi, 222px);
  touch-action: pan-y;
  cursor: crosshair;
  user-select: none;
}
.si-canvas,
.si-trend-empty {
  position: absolute;
  inset: 0;
  pointer-events: none;
  overflow: visible;
}
.si-trend-empty {
  display: grid;
  place-items: center;
}
.si-axis {
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  max-width: 26%;
  overflow-wrap: anywhere;
  font-size: 11px;
}
.si-flat {
  justify-content: center;
}
.si-ticks {
  margin: 3px 0 14px;
}
.si-ticks span:only-child {
  margin: auto;
}
.si-note {
  margin: 0 0 12px;
  color: var(--orange);
}
.si-summary {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
  border-top: 1px solid var(--sep);
  padding-top: 12px;
}
.si-summary + .si-summary {
  margin-top: 10px;
}
.si-summary b {
  display: block;
  font-size: 15px;
  overflow-wrap: anywhere;
}
@container (max-width: 380px) {
  .si-value:not(:only-child) strong {
    font-size: 17px;
  }
  .si-values {
    column-gap: 14px;
  }
  .si-options button {
    padding-inline: 9px;
  }
  .si-summary b {
    font-size: 13px;
  }
}
</style>
