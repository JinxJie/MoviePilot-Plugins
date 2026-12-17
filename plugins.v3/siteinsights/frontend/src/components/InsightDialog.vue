<script setup lang="ts">
import { computed, ref } from 'vue';
import DialogShell from './DialogShell.vue';
import SiteIcon from './SiteIcon.vue';
import SiteRow from './SiteRow.vue';
import type { Site } from '../model';

const props = defineProps<{ insight: string; issues: Site[] }>();
const emit = defineEmits<{ open: [id: string]; close: [] }>();
const query = ref('');
const SEVERE = /分享率|上传无增长|下降|失败|无有效快照/;
const filtered = computed(() => {
  const keyword = query.value.trim().toLowerCase();
  if (!keyword) return props.issues;
  return props.issues.filter((site) => site.name.toLowerCase().includes(keyword));
});
function alertTone(alert: string) {
  return SEVERE.test(alert) ? 'insight-chip-neg' : 'insight-chip-warn';
}
function open(id: string) {
  emit('open', id);
  emit('close');
}
</script>
<template>
  <DialogShell
    title="数据洞察"
    :subtitle="`${issues.length} 站异常与提示`"
    close-label="关闭数据洞察"
    @close="emit('close')"
  >
    <div class="insight-dialog">
      <div v-if="insight" class="insight-callout">
        <span class="insight-callout-icon" aria-hidden="true">
          <svg viewBox="0 0 24 24"><path d="m4 16 5-5 4 3 7-8M15 6h5v5" /></svg>
        </span>
        <p>{{ insight }}</p>
      </div>
      <div class="si-row insight-tools">
        <input
          v-model.trim="query"
          type="search"
          placeholder="搜索站点"
          aria-label="搜索洞察站点"
        />
        <span class="si-muted">显示 {{ filtered.length }} / {{ issues.length }} 站</span>
      </div>
      <div v-if="filtered.length" class="insight-dialog-list">
        <SiteRow
          v-for="s in filtered"
          :key="s.id"
          :name="s.name"
          class="insight-row"
          @open="open(s.id)"
        >
          <span class="insight-site"
            ><SiteIcon :site="s" small /><b>{{ s.name }}</b></span
          >
          <span class="insight-alerts">
            <span
              v-for="alert in s.alerts"
              :key="alert"
              class="insight-chip"
              :class="alertTone(alert)"
              >{{ alert }}</span
            >
          </span>
        </SiteRow>
      </div>
      <p v-else class="si-muted">没有符合条件的站点</p>
    </div>
  </DialogShell>
</template>
<style scoped>
.insight-dialog {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-height: 0;
  flex: 1 1 auto;
}
.insight-callout {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 11px 13px;
  border-radius: 14px;
  background: color-mix(in srgb, var(--blue) 9%, var(--track));
  border: 1px solid color-mix(in srgb, var(--blue) 16%, var(--sep));
}
.insight-callout-icon {
  flex: none;
  width: 18px;
  height: 18px;
  color: var(--blue);
  display: inline-flex;
  margin-top: 1px;
}
.insight-callout-icon svg {
  width: 100%;
  height: 100%;
  fill: none;
  stroke: currentColor;
  stroke-width: 1.8;
  stroke-linecap: round;
  stroke-linejoin: round;
}
.insight-callout p {
  margin: 0;
  color: var(--text);
  font-size: 13px;
  line-height: 1.6;
}
.insight-tools {
  align-items: center;
  gap: 10px;
  font-size: 12px;
}
.insight-tools input {
  flex: 1 1 180px;
  min-width: 0;
}
.insight-dialog-list {
  flex: 1 1 auto;
  min-height: 0;
  overflow: auto;
  scrollbar-width: thin;
  scrollbar-color: color-mix(in srgb, var(--muted) 45%, transparent) transparent;
  padding-right: 4px;
}
.insight-dialog-list::-webkit-scrollbar {
  width: 7px;
  height: 7px;
}
.insight-dialog-list::-webkit-scrollbar-thumb {
  border-radius: 999px;
  background: color-mix(in srgb, var(--muted) 42%, transparent);
}
.insight-row {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
  padding: 11px 2px;
  border-top: 1px solid var(--sep);
  min-height: 46px;
}
.insight-row:first-child {
  border-top: 0;
}
.insight-row:hover b {
  color: var(--blue);
}
.insight-site {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  flex: 0 1 auto;
  min-width: 0;
  padding-top: 2px;
}
.insight-site b {
  font-weight: 600;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.insight-alerts {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 5px;
  min-width: 0;
}
.insight-chip {
  display: inline-flex;
  align-items: center;
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 12px;
  line-height: 1.5;
  white-space: nowrap;
}
.insight-chip-neg {
  color: var(--red);
  background: color-mix(in srgb, var(--red) 10%, transparent);
}
.insight-chip-warn {
  color: var(--orange);
  background: color-mix(in srgb, var(--orange) 12%, transparent);
}
@container insights (max-width: 520px) {
  .insight-tools {
    flex-wrap: wrap;
  }
  .insight-tools input {
    flex-basis: 100%;
  }
  .insight-row {
    flex-direction: column;
    gap: 6px;
  }
  .insight-alerts {
    justify-content: flex-start;
    padding-left: 28px;
  }
}
</style>
