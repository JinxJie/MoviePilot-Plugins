<script setup lang="ts">
import AppPage from './AppPage.vue';
import type { FederationProps } from '../types';

withDefaults(defineProps<FederationProps>(), {
  api: () => ({}),
  pluginId: '',
  sourcePluginId: '',
  initialConfig: () => ({}),
});

const emit = defineEmits<{ close: [] }>();
</script>

<template>
  <!-- 插件页与侧栏全页共用同一套工作台，避免两个入口出现不同交互。 -->
  <AppPage v-bind="$props" @close="emit('close')" />
</template>
