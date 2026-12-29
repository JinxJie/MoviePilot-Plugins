<script setup lang="ts">
import DialogShell from './DialogShell.vue';
import LimitRules from './LimitRules.vue';

defineProps<{
  api?: { get(path: string): Promise<unknown> };
  pluginId?: string;
  version?: string;
  sites?: { id?: string; name: string; icon?: string; url?: string }[];
}>();
const emit = defineEmits<{ close: [] }>();
</script>
<template>
  <DialogShell
    title="站点限速规则"
    :subtitle="`数据仅供参考，具体以站点规则为准 · 自动识别字段以站点原文为准`"
    close-label="关闭站点限速规则"
    wide
    @close="emit('close')"
  >
    <LimitRules embedded :api="api" :plugin-id="pluginId" :version="version" :sites="sites" />
  </DialogShell>
</template>
