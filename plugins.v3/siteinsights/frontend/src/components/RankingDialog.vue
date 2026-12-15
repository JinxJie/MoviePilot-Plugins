<script setup lang="ts">
import DialogShell from './DialogShell.vue';
import SiteIcon from './SiteIcon.vue';
import SiteRow from './SiteRow.vue';
import { type Metric, type Site, fmt, tone } from '../model';

type Row = { site: Site; n: number; part: number };
const props = defineProps<{
  ranking: Row[];
  metric: Metric;
  metricLabel: string;
  range: string;
}>();
const emit = defineEmits<{ open: [id: string]; close: [] }>();
</script>
<template>
  <DialogShell
    title="全部站点排行"
    close-label="关闭站点排行"
    :scroll="false"
    @close="emit('close')"
  >
    <template #subtitle>
      {{ props.range }} · {{ props.metricLabel }} · {{ props.ranking.length }} 站有数据
    </template>
    <div class="si-rank-list">
      <SiteRow
        v-for="(r, i) in props.ranking"
        :key="r.site.id"
        :name="r.site.name"
        class="si-rank"
        @open="emit('open', r.site.id)"
      >
        <span class="si-place">{{ String(i + 1).padStart(2, '0') }}</span>
        <SiteIcon :site="r.site" />
        <span class="si-flex"
          ><span class="si-row"
            ><b>{{ r.site.name }}</b
            ><strong :class="props.metric === 'net' ? tone(r.n) : ''">{{
              fmt(r.n, props.metric, props.metric === 'net')
            }}</strong></span
          >
          <span v-if="!['ratio', 'net', 'bonus'].includes(props.metric)" class="si-row si-muted"
            ><span class="si-bar"><i :style="{ width: r.part + '%' }" /></span
            >{{ r.part.toFixed(1) }}%</span
          ></span
        >
      </SiteRow>
    </div>
    <p v-if="!props.ranking.length" class="si-muted">暂无可比较记录</p>
  </DialogShell>
</template>
<style scoped>
.si-rank-list {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  column-gap: 18px;
  min-height: 0;
  overflow: auto;
  scrollbar-width: thin;
}
.si-rank-list .si-rank {
  min-width: 0;
}
@container insights (max-width: 760px) {
  .si-rank-list {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
