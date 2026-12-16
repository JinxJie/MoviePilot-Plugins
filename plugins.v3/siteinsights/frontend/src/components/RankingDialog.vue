<script setup lang="ts">
import DialogShell from './DialogShell.vue';
import SiteIcon from './SiteIcon.vue';
import SiteRow from './SiteRow.vue';
import { computed, ref } from 'vue';
import { type Config, type Metric, type Site, fmt, tone } from '../model';
import { needsLogin } from './retention';

type Row = { site: Site; n: number; part: number };
const props = defineProps<{
  ranking: Row[];
  metric: Metric;
  metricLabel: string;
  range: string;
  config: Config;
}>();
const emit = defineEmits<{
  open: [id: string];
  close: [];
  'update:metric': [metric: Metric];
}>();
const GROUP_PREFIX = '分组：';
const metrics: { key: Metric; label: string }[] = [
  { key: 'up', label: '上传量' },
  { key: 'bonus', label: '魔力值' },
  { key: 'ratio', label: '分享率' },
  { key: 'down', label: '下载占比' },
  { key: 'net', label: '净上传' },
  { key: 'size', label: '做种体积' },
  { key: 'seeding', label: '做种数量' },
];
const query = ref('');
const filter = ref('全部');
const groups = computed(() =>
  props.config.privacy ? [] : [...new Set(Object.values(props.config.groups).filter(Boolean))],
);
const filters = computed(() => [
  '全部',
  '收藏',
  ...groups.value.map((g) => GROUP_PREFIX + g),
  '需关注',
  '正常',
  ...(props.config.retention ? ['保号需关注', '保号待确认'] : []),
  '数据过期',
  '低分享率',
  '未读',
]);
const rows = computed(() => {
  const keyword = query.value.trim().toLowerCase();
  return props.ranking
    .map((r, i) => ({ ...r, rank: i + 1 }))
    .filter(({ site: s }) => {
      const point = s.history.at(-1);
      const checks: Record<string, boolean> = {
        全部: true,
        收藏: props.config.favorites.includes(s.id),
        需关注: s.alerts.length > 0,
        正常: s.alerts.length === 0,
        保号需关注: needsLogin(s),
        保号待确认: s.retention?.state === 'pending',
        数据过期: s.alerts.some((a) => /过期|未更新/.test(a)),
        低分享率: s.alerts.some((a) => a.includes('分享率')),
        未读: !!point?.unread,
      };
      const matched = filter.value.startsWith(GROUP_PREFIX)
        ? props.config.groups[s.id] === filter.value.slice(GROUP_PREFIX.length)
        : (checks[filter.value] ?? true);
      if (!matched) return false;
      if (!keyword) return true;
      return [s.name, s.username, s.level].some((v) => v.toLowerCase().includes(keyword));
    });
});
const subtitle = computed(() =>
  rows.value.length === props.ranking.length
    ? `${props.range} · ${props.metricLabel} · ${props.ranking.length} 站有数据`
    : `${props.range} · ${props.metricLabel} · 筛出 ${rows.value.length}/${props.ranking.length} 站`,
);
function setMetric(event: Event) {
  emit('update:metric', (event.target as HTMLSelectElement).value as Metric);
}
</script>
<template>
  <DialogShell
    title="全部站点排行"
    close-label="关闭站点排行"
    :scroll="false"
    @close="emit('close')"
  >
    <template #subtitle>{{ subtitle }}</template>
    <div class="si-filters si-rank-filters">
      <input
        v-model="query"
        type="search"
        aria-label="搜索排行站点"
        placeholder="搜索站名、账号或等级"
      /><select v-model="filter" aria-label="筛选排行">
        <option v-for="k in filters" :key="k" :value="k">{{ k }}</option></select
      ><select :value="props.metric" aria-label="排行指标" @change="setMetric">
        <option v-for="m in metrics" :key="m.key" :value="m.key">{{ m.label }}</option>
      </select>
    </div>
    <div class="si-rank-list">
      <SiteRow
        v-for="r in rows"
        :key="r.site.id"
        :name="r.site.name"
        class="si-rank"
        @open="emit('open', r.site.id)"
      >
        <span class="si-place">{{ String(r.rank).padStart(2, '0') }}</span>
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
    <p v-else-if="!rows.length" class="si-empty">没有符合筛选的站点</p>
  </DialogShell>
</template>
<style scoped>
.si-rank-filters {
  flex: none;
  margin-bottom: 10px;
}
.si-rank-list {
  flex: 1 1 auto;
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
