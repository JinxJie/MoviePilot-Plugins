<script setup lang="ts">
import { computed } from 'vue';
import { fmt } from '../model';
import { colors } from './trend';

const props = defineProps<{
  rows: { label: string; count: number; size: number }[];
}>();
const totalCount = computed(() => props.rows.reduce((n, row) => n + row.count, 0));
const totalSize = computed(() => props.rows.reduce((n, row) => n + row.size, 0));
function percent(count: number) {
  return totalCount.value ? (count / totalCount.value) * 100 : 0;
}
</script>

<template>
  <section class="si-card">
    <div class="si-row si-scarcity-head">
      <h2 class="si-heading">做种稀缺度</h2>
      <span v-if="rows.length" class="si-muted">{{ totalCount }} 个 · {{ fmt(totalSize) }}</span>
    </div>
    <p v-if="!rows.length" class="si-muted">没有可用的做种人数明细</p>
    <template v-else>
      <div class="si-scarcity-stack" role="img" aria-label="做种稀缺度分布">
        <i
          v-for="(row, index) in rows"
          :key="row.label"
          :style="{
            width: `${percent(row.count)}%`,
            background: colors[index % colors.length],
          }"
        />
      </div>
      <div class="si-scarcity-groups">
        <span v-for="(row, index) in rows" :key="row.label">
          <i :style="{ background: colors[index % colors.length] }" />{{ row.label }} ·
          {{ row.count }} 个（{{ percent(row.count).toFixed(1) }}%）· {{ fmt(row.size) }}
        </span>
      </div>
    </template>
  </section>
</template>

<style scoped>
.si-scarcity-head {
  justify-content: space-between;
  align-items: baseline;
  gap: 8px;
}
.si-scarcity-stack {
  display: flex;
  overflow: hidden;
  height: 10px;
  border-radius: 7px;
  background: var(--track);
  margin-top: 8px;
}
.si-scarcity-stack i {
  display: block;
  height: 100%;
  min-width: 2px;
}
.si-scarcity-groups {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 14px;
  margin-top: 10px;
  color: var(--muted);
  font-size: 12px;
  overflow-wrap: anywhere;
}
.si-scarcity-groups i {
  display: inline-block;
  width: 8px;
  height: 8px;
  border-radius: 50%;
  margin-right: 5px;
}
</style>
