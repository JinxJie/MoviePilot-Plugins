<script setup lang="ts">
import DialogShell from './DialogShell.vue';
import SharePanel from './SharePanel.vue';
import { type Site } from '../model';

const props = defineProps<{ sites: Site[]; days: string[] }>();
const emit = defineEmits<{ open: [id: string]; close: [] }>();
const range = () =>
  props.days.length > 1 ? `${props.days[0]} 至 ${props.days.at(-1)}` : (props.days[0] ?? '');
</script>
<template>
  <DialogShell title="流量占比" close-label="关闭流量占比" @close="emit('close')">
    <template #subtitle>{{ range() }} · 全部 {{ props.sites.length }} 站</template>
    <SharePanel
      :sites="props.sites"
      :days="props.days"
      full
      embedded
      @open="emit('open', $event)"
    />
  </DialogShell>
</template>
