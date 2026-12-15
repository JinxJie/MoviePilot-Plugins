<script setup lang="ts">
import SiteIcon from './SiteIcon.vue';
import SiteRow from './SiteRow.vue';
import { computed, onMounted, ref, watch } from 'vue';
import { type Site, type Metric, fmt, series } from '../model';
import {
  calendar,
  colors,
  daily,
  dateTicks,
  efficiency,
  isFlow,
  labels,
  metrics,
  plot,
  summarize,
} from './trend';
import SharePanel from './SharePanel.vue';

const props = defineProps<{ sites: Site[]; days: string[]; today: string }>();
const emit = defineEmits<{ selectDay: [date: string]; open: [id: string] }>();

const heatId = ref('');
const year = computed(() => calendar(props.today, props.days.length === 366 ? 366 : 365));
const heat = computed(() => {
  const sites = props.sites.filter((s) => !heatId.value || s.id === heatId.value);
  const row = daily(sites, year.value.days, 'up');
  const peak = Math.max(row.peak ?? 0, 1);
  const cells = row.samples.map((amount, i) => {
    const day = year.value.days[i];
    const level = amount === null ? -1 : amount === 0 ? 0 : Math.ceil(4 * Math.sqrt(amount / peak));
    const coverage =
      row.counts[i] < sites.length && amount !== null
        ? ` · ${row.counts[i]}/${sites.length} 站`
        : '';
    return { day, level, title: `${day} · ${amount === null ? '无记录' : fmt(amount)}${coverage}` };
  });
  return {
    cells,
    total: row.total,
    partial: row.partial,
    count: row.count,
    active: cells.filter((c) => c.level > 0).length,
  };
});
const heatScroll = ref<HTMLElement>();
function latest() {
  if (heatScroll.value) heatScroll.value.scrollLeft = heatScroll.value.scrollWidth;
}
onMounted(latest);
watch(() => props.today, latest, { flush: 'post' });

const compareMetric = ref<Metric>('up');
const compareOptions = metrics.filter((m) => m !== 'both' && m !== 'bonus');
const chosen = ref<string[]>([]);
let initialized = false;
watch(
  () => props.sites.map((s) => s.id),
  (ids) => {
    if (!ids.includes(heatId.value)) heatId.value = '';
    if (!initialized && ids.length) {
      chosen.value = [...new Set(ids)].slice(0, 2);
      initialized = true;
    } else {
      chosen.value = chosen.value.filter((id) => ids.includes(id));
    }
  },
  { immediate: true },
);
const comparison = computed(() =>
  chosen.value.flatMap((id, i) => {
    const site = props.sites.find((s) => s.id === id);
    if (!site) return [];
    const samples = series([site], props.days, compareMetric.value);
    return [{ site, color: colors[i], samples, ...summarize(samples, compareMetric.value) }];
  }),
);
const graph = computed(() => plot(comparison.value.map((row) => row.samples)));
const ranking = computed(() => {
  const days = new Set(props.days);
  return props.sites
    .map((site) => efficiency(site, days))
    .sort((a, b) => (b.perTiB ?? -1) - (a.perTiB ?? -1));
});
const scarce = computed(() =>
  props.sites
    .filter((s) => s.scarcity.length)
    .map((site) => {
      const count = site.scarcity.reduce((n, group) => n + group.count, 0);
      const size = site.scarcity.reduce((n, group) => n + group.size, 0);
      return { site, count, size };
    }),
);
</script>

<template>
  <div class="si-analysis">
    <SharePanel :sites="sites" :days="days" @open="emit('open', $event)" />

    <section class="si-card si-panel">
      <div class="si-head">
        <h3 class="si-heading">全年上传</h3>
        <select v-model="heatId" class="si-select" aria-label="上传日历站点">
          <option value="">全部站点</option>
          <option v-for="site in sites" :key="site.id" :value="site.id">{{ site.name }}</option>
        </select>
      </div>
      <div class="si-key">
        <strong>{{ fmt(heat.total) }}</strong
        ><span>近一年 · {{ heat.active }} 天有上传</span>
      </div>
      <div ref="heatScroll" class="si-heat-scroll">
        <div
          class="si-calendar"
          :style="{
            gridTemplateColumns: `repeat(${Math.ceil((year.offset + heat.cells.length) / 7)}, minmax(12px,1fr))`,
          }"
        >
          <template v-for="(cell, i) in heat.cells" :key="cell.day">
            <span
              v-if="cell.day.endsWith('-01') && i < heat.cells.length - 12"
              class="si-month"
              :style="{ gridColumn: Math.floor((i + year.offset) / 7) + 1 }"
              >{{ Number(cell.day.slice(5, 7)) }}月</span
            >
            <button
              type="button"
              class="si-cell"
              :class="`si-level-${cell.level}`"
              :title="cell.title"
              :aria-label="cell.title"
              :style="{
                gridColumn: Math.floor((i + year.offset) / 7) + 1,
                gridRow: ((i + year.offset) % 7) + 2,
              }"
              @click="emit('selectDay', cell.day)"
            />
          </template>
        </div>
      </div>
      <div class="si-foot">
        <span
          >{{ heat.count }}/{{ heat.cells.length }} 天有记录{{
            heat.partial ? ` · ${heat.partial} 天仅部分站点有数据` : ''
          }}</span
        >
        <span class="si-scale"
          ><i class="si-level--1" />无记录<i class="si-level-0" />零<span>少</span
          ><i v-for="j in 4" :key="j" :class="`si-level-${j}`" />多</span
        >
      </div>
      <p class="si-hint">点选日期，在总览查看当天数据。</p>
    </section>

    <section class="si-card si-panel">
      <div class="si-head">
        <h3 class="si-heading">站点对比</h3>
        <select v-model="compareMetric" class="si-select" aria-label="对比指标">
          <option v-for="m in compareOptions" :key="m" :value="m">{{ labels[m] }}</option>
        </select>
      </div>
      <p class="si-hint">选择 2 至 5 个站点 · 已选 {{ chosen.length }}</p>
      <div class="si-choices">
        <label
          v-for="site in sites"
          :key="site.id"
          class="si-choice"
          :class="{ 'si-chosen': chosen.includes(site.id) }"
        >
          <input
            v-model="chosen"
            type="checkbox"
            :value="site.id"
            :disabled="chosen.length >= 5 && !chosen.includes(site.id)"
          /><SiteIcon :site="site" small />{{ site.name }}
        </label>
      </div>
      <template v-if="comparison.length >= 2">
        <div v-if="!graph.empty" class="si-chart">
          <svg width="100%" height="100%" aria-hidden="true">
            <line
              v-for="y in [4, 27, 50, 73, 96]"
              :key="y"
              x2="100%"
              :y1="`${y}%`"
              :y2="`${y}%`"
              stroke="var(--sep)"
              stroke-dasharray="3 3"
            />
            <line
              v-if="graph.min < 0 && graph.max > 0"
              x2="100%"
              :y1="`${graph.zero}%`"
              :y2="`${graph.zero}%`"
              stroke="var(--muted)"
            />
            <g v-for="(line, j) in graph.lines" :key="j" :fill="comparison[j].color">
              <svg width="100%" height="100%" viewBox="0 0 100 100" preserveAspectRatio="none">
                <path
                  :d="line.path"
                  :stroke="comparison[j].color"
                  fill="none"
                  stroke-width="2.5"
                  vector-effect="non-scaling-stroke"
                  stroke-linejoin="round"
                />
              </svg>
              <template v-for="point in line.points" :key="point.i">
                <circle
                  v-if="point.marker"
                  :cx="`${point.x}%`"
                  :cy="`${point.y}%`"
                  r="3"
                  stroke="var(--card)"
                />
              </template>
            </g>
          </svg>
          <div class="si-scale-y" :class="{ 'si-constant': graph.max === graph.min }">
            <span>{{ fmt(graph.max, compareMetric) }}</span
            ><span v-if="graph.max !== graph.min">{{ fmt(graph.min, compareMetric) }}</span>
          </div>
        </div>
        <div v-if="!graph.empty" class="si-foot">
          <span v-for="day in dateTicks(days)" :key="day">{{
            day.slice(5).replace('-', '/')
          }}</span>
        </div>
        <p v-else class="si-hint">所选时段暂无记录</p>
        <div class="si-foot">
          <span>站点</span
          ><span
            >有记录天数 · {{ isFlow(compareMetric) ? '合计' : '期末'
            }}{{ labels[compareMetric] }}</span
          >
        </div>
        <SiteRow
          v-for="row in comparison"
          :key="row.site.id"
          :name="row.site.name"
          class="si-analysis-row"
          @open="emit('open', row.site.id)"
        >
          <i class="si-dot" :style="{ background: row.color }" /><SiteIcon
            :site="row.site"
            small
          /><span class="si-name">{{ row.site.name }}</span
          ><span class="si-dim">{{ row.count }}/{{ days.length }} 天</span
          ><b>{{ fmt(row.total, compareMetric, compareMetric === 'net') }}</b>
        </SiteRow>
      </template>
      <p v-else class="si-hint">至少选择两个站点后查看趋势。</p>
    </section>

    <section class="si-card si-panel">
      <h3 class="si-heading">做种效率</h3>
      <p class="si-hint">
        每 TiB 做种体积的日均上传量。仅计算同日有上传记录且做种体积大于零的样本。
      </p>
      <SiteRow
        v-for="row in ranking"
        :key="row.site.id"
        :name="row.site.name"
        class="si-analysis-row"
        @open="emit('open', row.site.id)"
      >
        <SiteIcon :site="row.site" small /><span class="si-name"
          >{{ row.site.name
          }}<span class="si-track"
            ><i
              :style="{
                width: `${((row.perTiB ?? 0) / (ranking[0].perTiB || 1)) * 100}%`,
              }" /></span
        ></span>
        <span class="si-dim">{{ row.count }}/{{ days.length }} 天</span><b>{{ fmt(row.perTiB) }}</b>
      </SiteRow>
      <p v-if="!ranking.length" class="si-hint">暂无做种数据</p>
    </section>

    <section class="si-card si-panel">
      <h3 class="si-heading">做种稀缺度</h3>
      <p class="si-hint">按站点最近提供的分组，展示种子数量占比与体积。</p>
      <p v-if="!scarce.length" class="si-hint">暂无稀缺度记录</p>
      <div v-for="row in scarce" :key="row.site.id" class="si-scarce">
        <SiteRow :name="row.site.name" class="si-analysis-row" @open="emit('open', row.site.id)">
          <SiteIcon :site="row.site" small /><b class="si-name">{{ row.site.name }}</b
          >{{ row.count }} 个 · {{ fmt(row.size) }}
        </SiteRow>
        <div class="si-stack">
          <i
            v-for="(group, i) in row.site.scarcity"
            :key="i"
            :style="{
              width: `${row.count ? (group.count / row.count) * 100 : 0}%`,
              background: colors[i % colors.length],
            }"
          />
        </div>
        <div class="si-groups">
          <span v-for="(group, i) in row.site.scarcity" :key="i"
            ><i class="si-dot" :style="{ background: colors[i % colors.length] }" />{{
              group.label
            }}
            · {{ group.count }} 个{{
              row.count ? ` (${((group.count / row.count) * 100).toFixed(1)}%)` : ''
            }}
            · {{ fmt(group.size) }}</span
          >
        </div>
      </div>
      <p v-if="scarce.length && scarce.length < sites.length" class="si-hint">
        另有 {{ sites.length - scarce.length }} 个站点未提供分组。
      </p>
    </section>
  </div>
</template>

<style scoped>
.si-analysis {
  display: grid;
  gap: 16px;
  min-width: 0;
  color: var(--text);
  font-variant-numeric: tabular-nums;
  grid-template-columns: minmax(0, 1fr);
}
.si-panel {
  min-width: 0;
  container-type: inline-size;
}
.si-head,
.si-foot,
.si-key,
.si-scale,
.si-choices,
.si-groups {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}
.si-head,
.si-foot {
  justify-content: space-between;
}
.si-head .si-select {
  max-width: 60%;
  text-overflow: ellipsis;
}
.si-hint,
.si-foot,
.si-dim,
.si-groups,
.si-scale-y,
.si-key span {
  color: var(--muted);
  font-size: 12px;
}
.si-hint,
.si-foot {
  margin: 9px 0 0;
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
.si-key {
  margin: 10px 0;
  align-items: baseline;
}
.si-key strong {
  font-size: 28px;
  letter-spacing: -0.03em;
}
.si-heat-scroll {
  overflow-x: auto;
  padding: 3px;
}
.si-calendar {
  display: grid;
  gap: 3px;
  grid-template-rows: 18px repeat(7, minmax(12px, 1fr));
  min-width: 790px;
}
.si-month {
  grid-row: 1;
  color: var(--muted);
  font-size: 11px;
  white-space: nowrap;
}
.si-cell,
.si-scale i {
  background: var(--green);
  border: 0;
  border-radius: 3px;
  padding: 0;
}
.si-cell {
  width: 100%;
  aspect-ratio: 1;
  cursor: pointer;
}
.si-cell:hover,
.si-cell:focus-visible {
  outline: 2px solid var(--text);
  outline-offset: 1px;
}
.si-scale {
  gap: 4px;
}
.si-scale i {
  width: 11px;
  height: 11px;
}
.si-scale .si-level--1,
.si-level--1 {
  background: transparent;
  border: 1px solid var(--sep);
}
.si-scale .si-level-0,
.si-level-0 {
  background: var(--track);
}
.si-scale .si-level-1,
.si-level-1 {
  background: color-mix(in srgb, var(--green) 23%, var(--card));
}
.si-scale .si-level-2,
.si-level-2 {
  background: color-mix(in srgb, var(--green) 46%, var(--card));
}
.si-scale .si-level-3,
.si-level-3 {
  background: color-mix(in srgb, var(--green) 72%, var(--card));
}
.si-choices {
  margin: 12px 0;
}
.si-choice {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  background: var(--track);
  padding: 7px 11px;
  border-radius: 18px;
  overflow-wrap: anywhere;
  cursor: pointer;
}
.si-choice input {
  accent-color: var(--blue);
  appearance: auto;
  width: 14px;
  height: 14px;
  flex: none;
}
.si-chosen {
  color: var(--blue);
  background: var(--tint);
}
.si-chart {
  height: clamp(154px, 28cqi, 220px);
  display: flex;
  gap: 8px;
}
.si-chart svg {
  min-width: 0;
  overflow: visible;
}
.si-scale-y {
  display: flex;
  flex-flow: column;
  justify-content: space-between;
  flex: none;
  max-width: 26%;
  overflow-wrap: anywhere;
}
.si-constant {
  justify-content: center;
}
.si-track,
.si-stack {
  display: flex;
  overflow: hidden;
  height: 6px;
  border-radius: 7px;
  background: var(--track);
  margin-top: 6px;
}
.si-track i {
  background: var(--blue);
  border-radius: inherit;
}
.si-scarce .si-analysis-row {
  border: 0;
  padding-bottom: 4px;
}
.si-stack {
  height: 10px;
}
.si-groups {
  margin: 10px 0;
  overflow-wrap: anywhere;
}
.si-groups .si-dot {
  margin-right: 5px;
}
@container (max-width: 480px) {
  .si-analysis-row {
    font-size: 13px;
    gap: 7px;
  }
}
</style>
