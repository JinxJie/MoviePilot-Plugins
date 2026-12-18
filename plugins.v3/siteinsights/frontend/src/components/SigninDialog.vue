<script setup lang="ts">
import { ref } from 'vue';
import DialogShell from './DialogShell.vue';
import SigninMatrix from './SigninMatrix.vue';
import SigninRows from './SigninRows.vue';
import { type SigninHistory, type SigninRowView, type Site } from '../model';

const props = withDefaults(
  defineProps<{
    history: SigninHistory | null;
    rows: SigninRowView[];
    dates: { date: string; label: string }[];
    sites?: Site[];
    privacy?: boolean;
    initialTab?: 'today' | 'matrix';
  }>(),
  { sites: () => [], privacy: false, initialTab: 'today' },
);
const emit = defineEmits<{ close: [] }>();
const tab = ref<'today' | 'matrix'>(props.initialTab);
</script>
<template>
  <DialogShell
    :title="tab === 'today' ? '今日签到结果' : '近 7 天签到'"
    close-label="关闭签到记录"
    wide
    :scroll="false"
    @close="emit('close')"
  >
    <template #subtitle>
      {{
        tab === 'today'
          ? `共 ${rows.length} 站 · 状态以站点明确证据为准`
          : `共 ${history?.sites.length || 0} 站 · 最近 ${dates.length} 天`
      }}
    </template>
    <div class="si-signin-dialog-tabs" role="group" aria-label="签到记录分页">
      <button type="button" :aria-pressed="tab === 'today'" @click="tab = 'today'">今日结果</button>
      <button type="button" :aria-pressed="tab === 'matrix'" @click="tab = 'matrix'">
        近 7 天签到
      </button>
    </div>
    <div class="si-signin-dialog-body">
      <SigninRows v-if="tab === 'today'" :rows="rows" :sites="sites" :privacy="privacy" />
      <SigninMatrix v-else :history="history" :dates="dates" />
    </div>
  </DialogShell>
</template>
<style scoped>
.si-signin-dialog-tabs {
  display: flex;
  gap: 8px;
  flex: none;
}
.si-signin-dialog-tabs button {
  min-height: 32px;
  padding: 6px 12px;
  border-radius: 10px;
  background: var(--track);
  color: var(--muted);
  font-size: 13px;
  cursor: pointer;
}
.si-signin-dialog-tabs button[aria-pressed='true'] {
  background: var(--tint);
  color: var(--blue);
  font-weight: 600;
}
.si-signin-dialog-body {
  flex: 1 1 auto;
  min-height: 0;
  overflow: auto;
}
</style>
