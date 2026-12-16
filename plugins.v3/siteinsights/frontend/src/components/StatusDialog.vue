<script setup lang="ts">
import DialogShell from './DialogShell.vue';
import SiteStatus from './SiteStatus.vue';
import { type Host, type Site } from '../model';

const props = defineProps<
  Pick<Host, 'api' | 'pluginId'> & {
    sites: Site[];
    today: string;
    privacy?: boolean;
    busy?: boolean;
  }
>();
const emit = defineEmits<{ open: [id: string]; level: [id: string]; close: []; refresh: [] }>();
</script>
<template>
  <DialogShell
    title="站点状态"
    close-label="关闭站点状态"
    wide
    :scroll="false"
    @close="emit('close')"
  >
    <template #subtitle>
      全部 {{ props.sites.length }} 站 · 最近动向读取自站点个人中心；今日签到只读核验，不执行签到。
    </template>
    <SiteStatus
      mode="dialog"
      :api="props.api"
      :plugin-id="props.pluginId"
      :sites="props.sites"
      :today="props.today"
      :privacy="props.privacy"
      :busy="props.busy"
      @open="emit('open', $event)"
      @level="emit('level', $event)"
      @refresh="emit('refresh')"
    />
  </DialogShell>
</template>
