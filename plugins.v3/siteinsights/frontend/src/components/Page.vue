<script setup lang="ts">
import { getCurrentInstance } from 'vue';
import AppPage from './AppPage.vue';
import type { Host } from '../model';
const props = defineProps<Host>();
const emit = defineEmits<{ close: [] }>();
// 原生壳未提供关闭回调时，保留系统返回手势。
const canClose = typeof getCurrentInstance()?.vnode.props?.onClose === 'function';
</script>

<template>
  <AppPage v-bind="props" v-on="canClose ? { close: () => emit('close') } : {}" />
</template>
