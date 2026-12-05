<script setup lang="ts">
import { getCurrentInstance } from 'vue';
import AppPage from './AppPage.vue';
import type { FederationProps } from '../types';

defineProps<FederationProps>();
const emit = defineEmits<{ close: [] }>();
// 只有宿主真的传入 onClose 时才把关闭能力转给工作台；
// App 壳靠系统手势关弹窗、不传 onClose，此时不显示点了没反应的关闭按钮。
const instance = getCurrentInstance();
const closeEvents =
  typeof instance?.vnode.props?.onClose === 'function' ? { close: () => emit('close') } : {};
</script>

<template><AppPage v-bind="$props" v-on="closeEvents" /></template>
