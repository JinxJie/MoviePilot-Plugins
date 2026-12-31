<script setup lang="ts">
import { computed, ref } from 'vue';
import DialogShell from './DialogShell.vue';
import SiteIcon from './SiteIcon.vue';
import { anniversaryRows, anniversarySummary, type AnniversaryRow, type Site } from '../model';

const props = defineProps<{ sites: Site[]; today: string }>();
const emit = defineEmits<{ open: [id: string]; close: [] }>();
const query = ref('');
const rows = computed(() => anniversaryRows(props.sites, props.today));
const summary = computed(() => anniversarySummary(rows.value));
const nextId = computed(() => rows.value.find((row) => row.days != null)?.site.id ?? '');
const filtered = computed(() => {
  const keyword = query.value.trim().toLowerCase();
  if (!keyword) return rows.value;
  return rows.value.filter(
    (row) =>
      row.site.name.toLowerCase().includes(keyword) ||
      row.statusText.includes(keyword) ||
      row.siteType.includes(keyword) ||
      (row.date && row.date.includes(keyword)),
  );
});

function statusTone(status: AnniversaryRow['status']) {
  if (status === 'healthy') return 'is-ok';
  if (status === 'critical') return 'is-critical';
  if (status === 'unknown') return 'is-unknown';
  if (status === 'closed') return 'is-closed';
  return 'is-plain';
}
function open(id: string) {
  emit('open', id);
  emit('close');
}
</script>
<template>
  <DialogShell
    title="站庆与站点状态"
    :subtitle="`${summary.withAnniversary} 站有站庆 · 共 ${summary.total} 站`"
    close-label="关闭站庆与站点状态"
    @close="emit('close')"
  >
    <div class="si-anniv-dialog">
      <div class="si-row si-anniv-dialog-tools">
        <input
          v-model.trim="query"
          type="search"
          placeholder="搜索站点或状态"
          aria-label="搜索站庆站点"
        />
        <span class="si-muted">显示 {{ filtered.length }} / {{ rows.length }} 站</span>
      </div>
      <div class="si-anniv-table">
        <div class="si-anniv-row si-anniv-row--head" aria-hidden="true">
          <span>站点</span><span>站点状态</span><span>站庆日期</span><span>距站庆</span
          ><span>周年</span>
        </div>
        <button
          v-for="row in filtered"
          :key="row.site.id"
          type="button"
          class="si-anniv-row"
          :class="{ 'is-next': row.site.id === nextId, 'is-muted': row.days == null }"
          @click="open(row.site.id)"
        >
          <span class="si-anniv-site">
            <SiteIcon :site="row.site" />
            <b :title="row.site.name">{{ row.site.name }}</b>
            <span v-if="row.siteType" class="si-anniv-type">{{ row.siteType }}</span>
          </span>
          <span class="si-anniv-st" :class="statusTone(row.status)"
            ><i></i>{{ row.statusText }}</span
          >
          <span class="si-anniv-date">{{ row.date || '—' }}</span>
          <span class="si-anniv-days" :class="{ 'is-today': row.days === 0 }">
            <template v-if="row.days != null"
              ><b>{{ row.days === 0 ? '今天' : row.days }}</b
              ><small v-if="row.days !== 0">天</small></template
            ><b v-else>—</b>
          </span>
          <span class="si-anniv-years">{{ row.years ? `第 ${row.years} 周年` : '—' }}</span>
        </button>
        <p v-if="!filtered.length" class="si-muted si-anniv-empty">没有符合条件的站点</p>
      </div>
    </div>
  </DialogShell>
</template>
