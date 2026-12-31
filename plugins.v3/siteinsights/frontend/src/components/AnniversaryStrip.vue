<script setup lang="ts">
import { computed } from 'vue';
import SiteIcon from './SiteIcon.vue';
import { anniversaryRows, anniversarySummary, type AnniversaryRow, type Site } from '../model';

const props = defineProps<{ sites: Site[]; today: string }>();
const emit = defineEmits<{ open: [id: string]; more: [] }>();
const rows = computed(() => anniversaryRows(props.sites, props.today));
const summary = computed(() => anniversarySummary(rows.value));
const visible = computed(() =>
  summary.value.monitored ? rows.value.filter((row) => row.days != null).slice(0, 12) : [],
);
const nextId = computed(() => visible.value[0]?.site.id ?? '');

function statusTone(status: AnniversaryRow['status']) {
  if (status === 'healthy') return 'is-ok';
  if (status === 'critical') return 'is-critical';
  if (status === 'unknown') return 'is-unknown';
  if (status === 'closed') return 'is-closed';
  return 'is-plain';
}
function daysMain(days: number) {
  return days === 0 ? '今天' : String(days);
}
function daysUnit(days: number) {
  if (days === 0) return '站庆';
  return days === 1 ? '天 · 明天' : '天后';
}
</script>
<template>
  <section v-if="visible.length" class="si-card si-anniv" aria-label="站庆时间与站点状态">
    <div class="si-row si-anniv-head">
      <div class="si-anniv-heading">
        <h2 class="si-heading">站庆时间</h2>
      </div>
      <div class="si-anniv-side">
        <span class="si-anniv-st is-ok"><i></i>运行中 {{ summary.healthy }}</span>
        <span v-if="summary.critical" class="si-anniv-st is-critical"
          ><i></i>故障中 {{ summary.critical }}</span
        >
        <span v-if="summary.unknown" class="si-anniv-st is-unknown"
          ><i></i>状态未知 {{ summary.unknown }}</span
        >
        <span v-if="summary.closed" class="si-anniv-st is-closed"
          ><i></i>已关站 {{ summary.closed }}</span
        >
        <span v-if="summary.unmatched" class="si-anniv-st is-plain"
          ><i></i>未收录 {{ summary.unmatched }}</span
        >
        <button type="button" class="si-anniv-more" @click="emit('more')">
          全部 {{ summary.total }} 站
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m9 6 6 6-6 6" /></svg>
        </button>
      </div>
    </div>
    <div class="si-anniv-track">
      <button
        v-for="row in visible"
        :key="row.site.id"
        type="button"
        class="si-anniv-chip"
        :class="{ 'is-next': row.site.id === nextId }"
        @click="emit('open', row.site.id)"
      >
        <span class="si-anniv-chip-top">
          <SiteIcon :site="row.site" />
          <b :title="row.site.name">{{ row.site.name }}</b>
          <span class="si-anniv-st" :class="statusTone(row.status)"
            ><i></i>{{ row.statusText }}</span
          >
        </span>
        <span class="si-anniv-chip-mid">
          <strong>{{ daysMain(row.days!) }}</strong
          ><span>{{ daysUnit(row.days!) }}</span>
        </span>
        <span class="si-anniv-chip-bot">
          <span>{{ row.date }}</span>
          <i></i>
          <span>第 {{ row.years }} 周年</span>
        </span>
      </button>
      <button type="button" class="si-anniv-chip si-anniv-end" @click="emit('more')">
        查看全部 {{ summary.withAnniversary }} 站 ›
      </button>
    </div>
  </section>
</template>
